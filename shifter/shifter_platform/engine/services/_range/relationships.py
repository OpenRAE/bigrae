"""Publish the SQL-owned parent of a retained native range."""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from shared.authorization import AuthorizationProvider, HierarchyRelationshipChange, RangeParentMove
from shared.authorization.port import configured_authorization_provider

from .authority import RangeAuthorityProjection, project_range_authority, range_scope_ids

if TYPE_CHECKING:
    from engine.models import Range, RangeParentPublication

_UNAVAILABLE = "Range authority publication unavailable"


def assert_no_pending_range_parent(range_id: int) -> None:
    """Keep the next move from superseding an unpublished parent replacement."""
    from engine.models import RangeParentPublication

    if RangeParentPublication.objects.filter(receipt__range_id=range_id, confirmed_at__isnull=True).exists():
        raise ValueError(_UNAVAILABLE)


def has_range_parent_publication(request_id: UUID) -> bool:
    """Identify a recorded native move that can be retried without another move."""
    from django.db.models import F

    from engine.models import RangeParentPublication

    return RangeParentPublication.objects.filter(
        receipt__request_uuid=request_id,
        receipt__resource_generation=F("receipt__range__resource_generation"),
    ).exists()


def _publish_move(
    publication: RangeParentPublication, snapshot: RangeAuthorityProjection, provider: AuthorizationProvider
) -> None:
    """Validate the move receipt and confirm its parent against unchanged SQL authority."""
    receipt = publication.receipt
    if (
        receipt.operation != "scope"
        or receipt.resource_generation != snapshot.resource_generation
        or receipt.authority_resource_uuid != snapshot.public_uuid
        or receipt.authority_parent_type != snapshot.parent.type
        or receipt.authority_parent_uuid != snapshot.parent.uuid
    ):
        raise ValueError(_UNAVAILABLE)
    target = f"range:{snapshot.public_uuid}"
    move = RangeParentMove(
        receipt.pk,
        HierarchyRelationshipChange(
            f"{publication.previous_parent_type}:{publication.previous_parent_uuid}",
            publication.previous_parent_type,
            target,
        ),
        HierarchyRelationshipChange(f"{snapshot.parent.type}:{snapshot.parent.uuid}", snapshot.parent.type, target),
    )
    with suppress(Exception):
        provider.write_range_parent_move(move)
    if (
        not provider.range_parent_move_confirmed(move)
        or project_range_authority(snapshot.request_uuid, allow_archived=True) != snapshot
    ):
        raise ValueError(_UNAVAILABLE)
    type(publication).objects.filter(pk=publication.pk, confirmed_at__isnull=True).update(confirmed_at=timezone.now())


def publish_range_relationships(
    request_id: UUID, *, provider: AuthorizationProvider | None = None, moves_only: bool = False
) -> None:
    """Confirm the latest recorded parent outside the range mutation transaction."""
    from engine.models import Range, RangeParentPublication

    if transaction.get_connection().in_atomic_block:
        raise ValueError(_UNAVAILABLE)
    try:
        runtime = Range.objects.select_related("request").get(request__request_id=request_id)
        if runtime.scope_kind == "installation":
            return
        if runtime.resource_generation is None:
            raise ValueError(_UNAVAILABLE)
        publication = (
            RangeParentPublication.objects.select_related("receipt")
            .filter(
                receipt__range=runtime,
                receipt__request_uuid=request_id,
                receipt__resource_generation=runtime.resource_generation,
            )
            .order_by("-pk")
            .first()
        )
        if publication is not None:
            if runtime.request is None or range_scope_ids(runtime.request) != range_scope_ids(runtime):
                raise ValueError(_UNAVAILABLE)
            _publish_move(
                publication,
                project_range_authority(request_id, allow_archived=True),
                provider if provider is not None else configured_authorization_provider(),
            )
        elif not moves_only:
            _publish_creation(runtime, request_id, provider)
    except Exception:  # noqa: BLE001  # provider errors can contain credentials; expose only a bounded failure
        raise ValueError(_UNAVAILABLE) from None


def _publish_creation(runtime: Range, request_id: UUID, provider: AuthorizationProvider | None) -> None:
    """Validate the creation receipt and confirm its recorded parent relationship."""
    from engine.models import RangeAuthorityChange

    from .._launch.authority import range_runtime_binding_digest

    snapshot = project_range_authority(request_id)
    if not isinstance(snapshot.resource_generation, UUID):
        raise ValueError(_UNAVAILABLE)
    receipt = RangeAuthorityChange.objects.get(
        range=runtime,
        operation="create",
        request_uuid=request_id,
        resource_generation=snapshot.resource_generation,
        authority_resource_uuid=snapshot.public_uuid,
        authority_owner_uuid=snapshot.owner_principal_uuid,
        authority_parent_type=snapshot.parent.type,
        authority_parent_uuid=snapshot.parent.uuid,
        authority_binding_digest=range_runtime_binding_digest(runtime),
    )
    if receipt.authority_scope_kind != snapshot.scope.kind or (
        receipt.authority_account_uuid,
        receipt.authority_organization_uuid,
        receipt.authority_workspace_uuid,
    ) != (snapshot.scope.account_uuid, snapshot.scope.organization_uuid, snapshot.scope.workspace_uuid):
        raise ValueError(_UNAVAILABLE)
    change = HierarchyRelationshipChange(
        f"{snapshot.parent.type}:{snapshot.parent.uuid}", snapshot.parent.type, f"range:{snapshot.public_uuid}"
    )
    active_provider = provider if provider is not None else configured_authorization_provider()
    with suppress(Exception):
        active_provider.write_relationships(change)
    if not active_provider.read_relationships(change).grant_present or project_range_authority(request_id) != snapshot:
        raise ValueError(_UNAVAILABLE)
