"""Bounded native discovery shared by the console and the workspace projection.

The authorization provider first lists the events that the caller's principal can
act on, and fails closed unless that list is complete. SQL then narrows those
events by the exact parent and the credential ceiling, and live event admission
decides each candidate. Other tenants' events never enter the ordered candidate
set, so neither their count nor their schedule affects a page or a cursor.

The v1 offset contract admits the whole candidate set before paging. The v2
cursor contract admits one fixed window for each request in ``(event_start, id)``
order, and an encrypted cursor continues the scan.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Q, QuerySet

import workspaces.services as ws
from ctf.enums import EventStatus
from ctf.exceptions import CTFCommunicationError, CTFError, CTFPermissionError
from ctf.models import CTFEvent
from ctf.services.authorization import admit_event_actions, assert_event_action
from ctf.services.communication.admission import AdmissionActor, prepare_collection_actor
from shared.api.continuation import open_continuation, seal_continuation
from shared.api_tokens.scopes import CTF_COMMUNICATION_READ
from shared.authorization import (
    AuthorizationContractError,
    AuthorizationProviderBindingError,
    CredentialCeiling,
    PermittedObjectsRequest,
    configured_authorization_provider,
)
from shared.identity_scope import ResourceScope
from shared.principal_port import PrincipalResolutionError, resolve_principal

_ACTION = "event.manage_communications"
_CURSOR_PURPOSE = "ctf.communication.targets"
# The most events that one principal's discovery accepts. The v1 offset contract
# admits its whole candidate set before paging.
_MAX_CANDIDATES = 10000
# The v2 cursor contract admits at most this many candidates for each request.
_SCAN_BUDGET = 200

_Parents = dict[tuple[str, UUID], dict[str, Any]]


def _parent(scope: ResourceScope) -> tuple[str, UUID]:
    """Select the most specific live account ancestry for the communication scope."""
    if scope.workspace_uuid is not None:
        return "workspace", scope.workspace_uuid
    if scope.organization_uuid is not None:
        return "organization", scope.organization_uuid
    if scope.account_uuid is not None:
        return "account", scope.account_uuid
    raise ws.AccountScopeError("Scope unavailable")


def list_target_options(
    actor: AdmissionActor,
    *,
    parent_type: str | None = None,
    parent_uuid: UUID | None = None,
    limit: int,
    offset: int,
    workspace_only: bool = False,
) -> dict[str, Any]:
    """v1: authorize every candidate before pagination; parent labels follow event admission.

    A parent filter selects direct placement, never descendant events. Credential
    and evaluator failures propagate even when no eligible event is returned.
    """
    actor = _collection_actor(actor, limit, parent_type, parent_uuid)
    if not 0 <= offset <= 100000:
        raise CTFCommunicationError("Invalid target page", code="CTF_COMMUNICATION_TARGET_DENIED")
    queryset = _target_candidates(actor, parent_type, parent_uuid, workspace_only)
    candidates = list(queryset.order_by("event_start", "pk")[: _MAX_CANDIDATES + 1])
    if len(candidates) > _MAX_CANDIDATES:
        raise CTFCommunicationError("Target collection is too large", code="CTF_COMMUNICATION_COLLECTION_BOUNDED")
    rows, parents, _scanned = _admit(actor, candidates, limit=None)
    _recheck(actor)
    return {
        "parents": _sorted_parents(parents),
        "events": rows[offset : offset + limit],
        "next_offset": offset + limit if len(rows) > offset + limit else None,
    }


def scan_target_options(
    actor: AdmissionActor,
    *,
    parent_type: str | None = None,
    parent_uuid: UUID | None = None,
    limit: int,
    cursor: str | None = None,
    workspace_only: bool = False,
) -> dict[str, Any]:
    """v2: admit one bounded candidate window; parent labels cover this page only.

    One request admits at most ``_SCAN_BUDGET`` candidates, whatever the catalog
    size. A page can hold fewer than ``limit`` events while ``next_cursor``
    continues the scan. A parent filter selects direct placement, never descendant
    events. Credential and evaluator failures propagate even when no eligible event
    is returned.
    """
    actor = _collection_actor(actor, limit, parent_type, parent_uuid)
    after = _open_cursor(cursor)
    queryset = _target_candidates(actor, parent_type, parent_uuid, workspace_only)
    if after is not None:
        queryset = queryset.filter(Q(event_start__gt=after[0]) | Q(event_start=after[0], pk__gt=after[1]))
    candidates = list(queryset.order_by("event_start", "pk")[: _SCAN_BUDGET + 1])
    rows, parents, scanned = _admit(actor, candidates[:_SCAN_BUDGET], limit=limit)
    _recheck(actor)
    return {
        "parents": _sorted_parents(parents),
        "events": rows,
        "next_cursor": _seal_cursor(candidates[scanned - 1]) if scanned < len(candidates) else None,
    }


def list_targets(actor: AdmissionActor, *, workspace_uuid: UUID | None, limit: int, offset: int) -> dict[str, Any]:
    """v1: preserve the published workspace-only shape using the native discovery owner."""
    result = list_target_options(
        actor,
        parent_type="workspace" if workspace_uuid is not None else None,
        parent_uuid=workspace_uuid,
        limit=limit,
        offset=offset,
        workspace_only=True,
    )
    return {**_workspace_projection(result), "next_offset": result["next_offset"]}


def scan_targets(
    actor: AdmissionActor, *, workspace_uuid: UUID | None, limit: int, cursor: str | None = None
) -> dict[str, Any]:
    """v2: the workspace-only shape of one bounded discovery window."""
    result = scan_target_options(
        actor,
        parent_type="workspace" if workspace_uuid is not None else None,
        parent_uuid=workspace_uuid,
        limit=limit,
        cursor=cursor,
        workspace_only=True,
    )
    return {**_workspace_projection(result), "next_cursor": result["next_cursor"]}


def _workspace_projection(result: dict[str, Any]) -> dict[str, Any]:
    """Project native parents and events onto the workspace-only response shape."""
    return {
        "workspaces": [{"id": row["id"], "name": row["name"]} for row in result["parents"]],
        "events": [
            {**{key: value for key, value in row.items() if key != "parent"}, "workspace_id": row["parent"]["id"]}
            for row in result["events"]
        ],
    }


def _collection_actor(
    actor: AdmissionActor, limit: int, parent_type: str | None, parent_uuid: UUID | None
) -> AdmissionActor:
    """Prepare the live credential and reject malformed direct-service windows."""
    actor = prepare_collection_actor(actor, required_scope=CTF_COMMUNICATION_READ)
    if actor.credential is None or actor.system:
        raise CTFCommunicationError("Unavailable", code="CTF_COMMUNICATION_ACTOR_DENIED")
    if not 1 <= limit <= 100 or (parent_type is None) != (parent_uuid is None):
        raise CTFCommunicationError("Invalid target page", code="CTF_COMMUNICATION_TARGET_DENIED")
    return actor


def _ceiling(actor: AdmissionActor) -> CredentialCeiling:
    """Return the credential ceiling, or deny an actor without a credential."""
    if actor.credential is None:
        raise CTFCommunicationError("Unavailable", code="CTF_COMMUNICATION_ACTOR_DENIED")
    return actor.credential.ceiling


def _admit(
    actor: AdmissionActor, candidates: list[CTFEvent], *, limit: int | None
) -> tuple[list[dict[str, Any]], _Parents, int]:
    """Admit candidates in order until ``limit`` rows; return rows, parents, and the scanned count."""
    rows: list[dict[str, Any]] = []
    parents: _Parents = {}
    scanned = 0
    for event in candidates:
        scanned += 1
        row = _target_option(actor, event, parents)
        if row is not None:
            rows.append(row)
            if len(rows) == limit:
                break
    return rows, parents, scanned


def _recheck(actor: AdmissionActor) -> None:
    """A revoked or narrowed actor is not an ordinary target-level policy denial.

    Recheck outside SQL before disclosing any accumulated parents or page.
    """
    current_actor = prepare_collection_actor(actor, required_scope=CTF_COMMUNICATION_READ)
    if current_actor.credential != actor.credential:
        raise CTFCommunicationError("Communication credential changed", code="CTF_COMMUNICATION_ACTOR_DENIED")


def _sorted_parents(parents: _Parents) -> list[dict[str, Any]]:
    """Order parents by name, kind, and id."""
    return sorted(parents.values(), key=lambda row: (row["name"], row["kind"], str(row["id"])))


def _target_option(actor: AdmissionActor, event: CTFEvent, parents: _Parents) -> dict[str, Any] | None:
    """Recheck one live event before projecting its name and owning parent."""
    if actor.credential is None:
        raise CTFCommunicationError("Unavailable", code="CTF_COMMUNICATION_ACTOR_DENIED")
    try:
        admission = admit_event_actions(
            actor.compatibility_user_id if actor.compatibility_user_id is not None else actor.credential,
            event,
            _ACTION,
        )
        # Read fresh local fields after policy; never disclose a stale binding.
        with transaction.atomic():
            current = CTFEvent.objects.filter(pk=event.pk).exclude(status=EventStatus.CANCELLED.value).first()
            if current is None:
                return None
            assert_event_action(admission, current, _ACTION)
            scope = ws.resource_scope_from_ids(
                kind=current.scope_kind,
                account_id=current.account_id,
                organization_id=current.organization_id,
                workspace_id=current.workspace_id,
            )
            kind, identity = _parent(scope)
            if (kind, identity) not in parents:
                parents[kind, identity] = {
                    "kind": kind,
                    "id": identity,
                    "name": ws.resource_scope_parent_name(scope),
                }
    except (CTFPermissionError, ws.AccountScopeError):
        return None
    except CTFError:
        raise CTFCommunicationError(
            "Communication authority unavailable", code="CTF_COMMUNICATION_AUTHORITY_UNAVAILABLE"
        ) from None
    return {
        "id": current.pk,
        "name": current.name,
        "status": current.status,
        "event_timezone": current.event_timezone,
        "event_start": current.event_start,
        "event_end": current.event_end,
        "parent": {"kind": kind, "id": identity},
    }


def _target_candidates(
    actor: AdmissionActor, parent_type: str | None, parent_uuid: UUID | None, workspace_only: bool
) -> QuerySet[CTFEvent]:
    """Select permitted live events at the exact placement that the credential ceiling can permit."""
    ceiling = _ceiling(actor)
    queryset = CTFEvent.objects.exclude(status=EventStatus.CANCELLED.value)
    if workspace_only:
        queryset = queryset.filter(workspace_id__isnull=False)
    if parent_type is not None and parent_uuid is not None:
        try:
            scope = ws.event_placement_scope(parent_type, parent_uuid)
            binding = ws.resolve_resource_scope(scope)
        except ws.AccountScopeError:
            raise CTFCommunicationError("Unavailable", code="CTF_COMMUNICATION_WORKSPACE_DENIED") from None
        queryset = queryset.filter(
            scope_kind=scope.kind,
            account_id=binding.account_id,
            organization_id=binding.organization_id,
            workspace_id=binding.workspace_id,
        )
    target = ceiling.target
    # The ceiling is an exact intersection: a parent target permits no event action.
    if _ACTION not in ceiling.actions or (target is not None and target.type != "event"):
        return queryset.none()
    if target is None:
        return queryset.filter(pk__in=_permitted_events(actor))
    # One exact event: live admission alone decides it, and no order is disclosed.
    return queryset.filter(pk=target.uuid) if target.uuid is not None else queryset.none()


def _permitted_events(actor: AdmissionActor) -> frozenset[UUID]:
    """Return the complete provider list of events this principal can act on, or fail closed."""
    if actor.credential is None:
        raise CTFCommunicationError("Unavailable", code="CTF_COMMUNICATION_ACTOR_DENIED")
    try:
        request = PermittedObjectsRequest(resolve_principal(actor.credential.principal), _ACTION, _MAX_CANDIDATES)
        permitted = configured_authorization_provider().list_permitted_objects(request)
    except (PrincipalResolutionError, AuthorizationContractError):
        raise CTFCommunicationError("Unavailable", code="CTF_COMMUNICATION_ACTOR_DENIED") from None
    except AuthorizationProviderBindingError:
        raise CTFError("CTF authority unavailable", code="CTF_AUTHORITY_UNAVAILABLE") from None
    if not permitted.complete:
        raise CTFError("CTF authority unavailable", code="CTF_AUTHORITY_UNAVAILABLE")
    return permitted.uuids


def _seal_cursor(event: CTFEvent) -> str:
    """Encrypt the last scanned position; live admission can still deny that event."""
    return seal_continuation(_CURSOR_PURPOSE, {"start": event.event_start.isoformat(), "id": str(event.pk)})


def _open_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    """Return the scan position after which the next window starts."""
    if cursor is None:
        return None
    try:
        position = open_continuation(_CURSOR_PURPOSE, cursor)
        return datetime.fromisoformat(position["start"]), UUID(position["id"])
    except (KeyError, ValueError):
        raise CTFCommunicationError("Invalid target cursor", code="CTF_COMMUNICATION_CURSOR_INVALID") from None
