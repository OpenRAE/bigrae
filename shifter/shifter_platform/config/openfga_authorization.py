"""Official OpenFGA SDK binding for Shifter authorization contracts."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse
from uuid import UUID

from django.conf import settings as django_settings
from django.core.exceptions import ImproperlyConfigured
from openfga_sdk import ReadRequestTupleKey
from openfga_sdk.client import ClientConfiguration
from openfga_sdk.client.models import (
    ClientBatchCheckItem,
    ClientBatchCheckRequest,
    ClientCheckRequest,
    ClientListObjectsRequest,
    ClientReadChangesRequest,
    ClientTuple,
    ClientWriteRequest,
)
from openfga_sdk.client.models.write_conflict_opts import (
    ClientWriteRequestOnDuplicateWrites,
    ClientWriteRequestOnMissingDeletes,
    ConflictOptions,
)
from openfga_sdk.configuration import RetryParams
from openfga_sdk.credentials import CredentialConfiguration, Credentials
from openfga_sdk.sync import OpenFgaClient

from shared.authorization import (
    AuthorizationContractError,
    AuthorizationDecision,
    AuthorizationProviderError,
    AuthorizationRelationshipChange,
    AuthorizationRequest,
    CutoverRelationshipChange,
    DecisionKind,
    HierarchyRelationshipChange,
    PermittedObjects,
    PermittedObjectsRequest,
    PolicyEffect,
    RangeParentMove,
    RelationshipChangePage,
    RelationshipObjectType,
    RelationshipState,
    RelationshipTuple,
    VersionedRelationshipChange,
)
from shared.authorization.model import decision_relation_for_action, grant_relation_for_action
from shared.identity_scope import ResourceScope

logger = logging.getLogger(__name__)

_INSTALLATION_ROOT = "installation:root"

_CONSISTENCY_OPTIONS = {"consistency": "HIGHER_CONSISTENCY"}
_MAX_SECRET_BYTES = 16_384
_RANGE_PARENT_RELATIONS = ("account", "organization", "workspace", "event")
type _SdkOptions = dict[str, int | str | dict[str, int | str]]


class _ObjectLister(Protocol):
    """The one SDK call that lists the objects a user can act on."""

    def list_objects(self, body: ClientListObjectsRequest, options: _SdkOptions | None = None) -> object: ...


@dataclass(frozen=True, slots=True)
class OpenFgaRuntimeSettings:
    """Validated private runtime binding; store/model administration is absent."""

    api_url: str
    store_id: str
    model_id: str
    api_token: str = field(repr=False)
    ca_cert_path: str
    timeout_ms: int = 1500
    list_objects_deadline_ms: int = 3000

    def __post_init__(self) -> None:
        _validate_api_url(self.api_url)
        if not self.api_token:
            raise ValueError("OpenFGA runtime API token is required")
        if not re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", self.store_id):
            raise ValueError("OpenFGA store id is required")
        if not re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", self.model_id):
            raise ValueError("OpenFGA model id is required")
        if not self.ca_cert_path:
            raise ValueError("OpenFGA CA certificate path is required")
        if not 100 <= self.timeout_ms <= 10_000:
            raise ValueError("OpenFGA timeout must be between 100 and 10000 milliseconds")
        # The SDK reads a timeout of 100 or less as seconds, so the floor stays well above it.
        if not 1000 <= self.list_objects_deadline_ms <= 10_000:
            raise ValueError("OpenFGA ListObjects deadline must be between 1000 and 10000 milliseconds")


def _validate_api_url(api_url: str) -> None:
    """Accept only a private TLS endpoint without embedded credentials or query data."""
    parsed = urlparse(api_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or any((parsed.username, parsed.password, parsed.query, parsed.fragment))
    ):
        raise ValueError("OpenFGA api_url must use https")


def _sdk_client(settings: OpenFgaRuntimeSettings, timeout_ms: int) -> OpenFgaClient:
    """Construct the pinned SDK client with one request timeout and without automatic retries."""
    credentials = Credentials(
        method="api_token",
        configuration=CredentialConfiguration(api_token=settings.api_token),
    )
    configuration = ClientConfiguration(
        api_url=settings.api_url,
        store_id=settings.store_id,
        authorization_model_id=settings.model_id,
        credentials=credentials,
        ssl_ca_cert=settings.ca_cert_path,
        timeout_millisec=timeout_ms,
        # The durable operation layer owns write retry and reconciliation.
        retry_params=RetryParams(max_retry=0),
    )
    return OpenFgaClient(configuration)


def _read_secret_file(path_value: str) -> str:
    """Load a bounded mounted runtime token, exposing only sanitized configuration errors."""
    if not path_value:
        raise ImproperlyConfigured("OPENFGA_API_TOKEN_FILE is required")
    path = Path(path_value)
    try:
        size = path.stat().st_size
        if size <= 0 or size > _MAX_SECRET_BYTES:
            raise ImproperlyConfigured("OpenFGA API token file has an invalid size")
        value = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise ImproperlyConfigured("OpenFGA API token file is unavailable") from exc
    if not value:
        raise ImproperlyConfigured("OpenFGA API token file is empty")
    return value


def runtime_settings_from_django() -> OpenFgaRuntimeSettings:
    """Build a validated runtime binding from non-secret settings and a secret file."""
    try:
        return OpenFgaRuntimeSettings(
            api_url=django_settings.OPENFGA_API_URL,
            store_id=django_settings.OPENFGA_STORE_ID,
            model_id=django_settings.OPENFGA_MODEL_ID,
            api_token=_read_secret_file(django_settings.OPENFGA_API_TOKEN_FILE),
            ca_cert_path=django_settings.OPENFGA_CA_CERT_PATH,
            timeout_ms=django_settings.OPENFGA_TIMEOUT_MS,
            list_objects_deadline_ms=django_settings.OPENFGA_LIST_OBJECTS_DEADLINE_MS,
        )
    except ValueError as exc:
        raise ImproperlyConfigured("OpenFGA runtime settings are invalid") from exc


def configured_authorization_provider() -> OpenFgaAuthorizationProvider:
    """Build the mandatory composition-root authorization provider."""
    return OpenFgaAuthorizationProvider(runtime_settings_from_django())


def _provider_object(request: AuthorizationRequest) -> str:
    """Encode the validated application target as an OpenFGA object."""
    if request.target.type == "installation":
        return _INSTALLATION_ROOT
    return f"{request.target.type}:{request.target.uuid}"


def _check_body(request: AuthorizationRequest) -> ClientCheckRequest:
    """Translate a closed authorization request into the SDK check contract."""
    return ClientCheckRequest(
        user=f"principal:{request.principal.uuid}",
        relation=decision_relation_for_action(request.action),
        object=_provider_object(request),
        contextual_tuples=_temporary_participation_tuples(request),
    )


def _temporary_participation_tuples(request: AuthorizationRequest) -> list[ClientTuple] | None:
    """Carry only the event owner's already-verified temporary participation."""
    if not request.temporary_participation:
        return None
    return [
        ClientTuple(
            user=f"principal:{request.principal.uuid}",
            relation=grant_relation_for_action("event.participate"),
            object=_provider_object(request),
        )
    ]


def _decision(allowed: bool) -> AuthorizationDecision:
    """Convert an explicit provider boolean into a bounded application decision."""
    if allowed:
        return AuthorizationDecision(DecisionKind.ALLOWED, "policy_allowed")
    return AuthorizationDecision(DecisionKind.DENIED, "policy_denied")


def _batch_decisions(results: object, count: int) -> tuple[AuthorizationDecision, ...]:
    """Reject incomplete, duplicate, unexpected, or errored batch correlations atomically."""
    failed = AuthorizationDecision(DecisionKind.EVALUATOR_ERROR, "incomplete_batch")
    if isinstance(results, Mapping):
        by_correlation = dict(results)
    elif isinstance(results, list):
        by_correlation = {getattr(item, "correlation_id", None): item for item in results}
    else:
        return (failed,) * count
    expected = {str(index) for index in range(count)}
    if (
        len(by_correlation) != len(results)
        or set(by_correlation) != expected
        or any(getattr(item, "error", None) is not None for item in by_correlation.values())
    ):
        return (failed,) * count
    return tuple(_decision(getattr(by_correlation[str(index)], "allowed", False) is True) for index in range(count))


def _event_customer_parent(scope: ResourceScope) -> tuple[str, str]:
    """Select the deepest SQL-validated customer parent for an event."""
    if scope.workspace_uuid is not None:
        return "workspace", f"workspace:{scope.workspace_uuid}"
    if scope.organization_uuid is not None:
        return "organization", f"organization:{scope.organization_uuid}"
    return "account", f"account:{scope.account_uuid}"


def _scope_parents(request: AuthorizationRequest) -> tuple[tuple[str, str, str], ...]:
    """Expected provider edges derived only from the trusted SQL scope."""
    scope = request.scope
    if scope.kind == "installation":
        return ()
    edges = [(f"account:{scope.account_uuid}", "installation", _INSTALLATION_ROOT)]
    if scope.organization_uuid is not None:
        edges.append((f"organization:{scope.organization_uuid}", "account", f"account:{scope.account_uuid}"))
    if scope.workspace_uuid is not None:
        edges.append((f"workspace:{scope.workspace_uuid}", "organization", f"organization:{scope.organization_uuid}"))
    return tuple(edges)


class OpenFgaAuthorizationProvider:
    """Fail-closed primary-backed evaluator using only the supported SDK surface."""

    def __init__(self, settings: OpenFgaRuntimeSettings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client if client is not None else _sdk_client(settings, settings.timeout_ms)
        self._list_client: _ObjectLister | None = client

    @property
    def _lists(self) -> _ObjectLister:
        """Return the ListObjects client, whose request timeout is the server deadline.

        The check timeout is shorter than the ListObjects deadline. A reply at or
        after the deadline is rejected, so a longer wait cannot help.
        """
        if self._list_client is None:
            self._list_client = _sdk_client(self._settings, self._settings.list_objects_deadline_ms)
        return self._list_client

    @property
    def store_id(self) -> str:
        return self._settings.store_id

    @property
    def model_id(self) -> str:
        return self._settings.model_id

    @property
    def _options(self) -> _SdkOptions:
        return {"authorization_model_id": self._settings.model_id, **_CONSISTENCY_OPTIONS}

    def _parents(self, object_id: str, relation: str) -> tuple[str, ...]:
        response = self._client.read(
            ReadRequestTupleKey(object=object_id, relation=relation),
            {**self._options, "page_size": 2},
        )
        if getattr(response, "continuation_token", ""):
            raise AuthorizationProviderError("Ambiguous resource ancestry")
        return tuple(item.key.user for item in response.tuples)

    def _ancestry_matches(self, request: AuthorizationRequest) -> bool:
        for object_id, relation, parent in _scope_parents(request):
            if self._parents(object_id, relation) != (parent,):
                return False
        if request.target.type == "event":
            return self._event_parent_matches(_provider_object(request), request.scope)
        return request.target.type != "range" or self._range_ancestry_matches(request)

    def _event_parent_matches(self, event_object: str, scope: ResourceScope) -> bool:
        """Require one exact event parent and no conflicting inherited authority."""
        selected, expected = _event_customer_parent(scope)
        return all(
            self._parents(event_object, relation) == ((expected,) if relation == selected else ())
            for relation in ("account", "organization", "workspace")
        )

    def _range_ancestry_matches(self, request: AuthorizationRequest) -> bool:
        """Require direct or event-derived range parents to match SQL ancestry."""
        if request.parent is None:
            selected, expected = _event_customer_parent(request.scope)
        else:
            selected, expected = request.parent.type, f"{request.parent.type}:{request.parent.uuid}"
        if not self._exact_range_parent(_provider_object(request), selected, expected):
            return False
        return selected != "event" or self._event_parent_matches(expected, request.scope)

    def _exact_range_parent(self, object_id: str, selected: str, expected: str) -> bool:
        return all(
            self._parents(object_id, relation) == ((expected,) if relation == selected else ())
            for relation in _RANGE_PARENT_RELATIONS
        )

    def check(self, request: AuthorizationRequest) -> AuthorizationDecision:
        try:
            if not self._ancestry_matches(request):
                return AuthorizationDecision(DecisionKind.DENIED, "invalid_request")
            response = self._client.check(_check_body(request), self._options)
            return _decision(response.allowed is True)
        # fail closed; OpenFGA calls carry the API token, so log the type only
        except Exception as exc:  # noqa: BLE001
            logger.error("OpenFGA check failed closed: exc_type=%s", type(exc).__name__, exc_info=False)
            return AuthorizationDecision(DecisionKind.EVALUATOR_ERROR, "evaluator_unavailable")

    def batch_check(self, requests: Sequence[AuthorizationRequest]) -> tuple[AuthorizationDecision, ...]:
        if not requests:
            return ()
        checks = [
            ClientBatchCheckItem(
                user=f"principal:{request.principal.uuid}",
                relation=decision_relation_for_action(request.action),
                object=_provider_object(request),
                correlation_id=str(index),
                contextual_tuples=_temporary_participation_tuples(request),
            )
            for index, request in enumerate(requests)
        ]
        try:
            if self._batch_ancestry_matches(requests):
                response = self._client.batch_check(ClientBatchCheckRequest(checks=checks), self._options)
                decisions = _batch_decisions(response.result, len(requests))
            else:
                decisions = tuple(AuthorizationDecision(DecisionKind.DENIED, "invalid_request") for _ in requests)
        # fail closed; OpenFGA calls carry the API token, so log the type only
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "OpenFGA batch check failed closed: exc_type=%s count=%s",
                type(exc).__name__,
                len(requests),
                exc_info=False,
            )
            decisions = tuple(
                AuthorizationDecision(DecisionKind.EVALUATOR_ERROR, "evaluator_unavailable") for _ in requests
            )
        return decisions

    def list_permitted_objects(self, request: PermittedObjectsRequest) -> PermittedObjects:
        """Return a complete ListObjects result or fail closed.

        OpenFGA 1.20 returns a partial list without an error at its ListObjects
        deadline or result limit. The deployment sets no result limit, and the
        server deadline starts after the request arrives. So a response received
        before that deadline, with SDK retries off, is complete.
        """
        uuids = self._listed_uuids(request)
        try:
            return PermittedObjects(complete=uuids is not None, uuids=uuids or frozenset())
        except AuthorizationContractError:
            return PermittedObjects(complete=False)

    def _listed_uuids(self, request: PermittedObjectsRequest) -> frozenset[UUID] | None:
        """Return the listed object UUIDs, or None when the list can be partial."""
        body = ClientListObjectsRequest(
            user=f"principal:{request.principal.uuid}",
            relation=decision_relation_for_action(request.action),
            type=request.target_type,
        )
        started = time.monotonic()
        try:
            response = self._lists.list_objects(body, self._options)
        # fail closed; OpenFGA calls carry the API token, so log the type only
        except Exception as exc:  # noqa: BLE001
            logger.error("OpenFGA list objects failed closed: exc_type=%s", type(exc).__name__, exc_info=False)
            return None
        if (time.monotonic() - started) * 1000 >= self._settings.list_objects_deadline_ms:
            logger.error("OpenFGA list objects reached the server deadline; the list can be partial")
            return None
        return _object_uuids(getattr(response, "objects", None), request)

    def _batch_ancestry_matches(self, requests: Sequence[AuthorizationRequest]) -> bool:
        """Validate each distinct target and trusted scope before submitting any checks."""
        checked_targets = set()
        for request in requests:
            identity = (request.target, request.scope)
            if identity not in checked_targets:
                if not self._ancestry_matches(request):
                    return False
                checked_targets.add(identity)
        return True

    def write_relationships(
        self,
        change: AuthorizationRelationshipChange | VersionedRelationshipChange,
    ) -> None:
        if isinstance(change, HierarchyRelationshipChange) and change.object.startswith("range:"):
            self._write_range_creation(change)
            return
        self._write_tuples(change.writes, change.deletes, ignore_conflicts=True)

    def _write_tuples(
        self, writes: tuple[RelationshipTuple, ...], deletes: tuple[RelationshipTuple, ...], *, ignore_conflicts: bool
    ) -> None:
        body = ClientWriteRequest(
            writes=[ClientTuple(item.user, item.relation, item.object) for item in writes],
            deletes=[ClientTuple(item.user, item.relation, item.object) for item in deletes],
        )
        options: dict[str, Any] = {"authorization_model_id": self._settings.model_id}
        if ignore_conflicts:
            options["conflict"] = ConflictOptions(
                on_duplicate_writes=ClientWriteRequestOnDuplicateWrites.IGNORE,
                on_missing_deletes=ClientWriteRequestOnMissingDeletes.IGNORE,
            )
        try:
            self._client.write(body, options)
        except Exception as exc:
            raise AuthorizationProviderError("OpenFGA relationship write failed") from exc

    @staticmethod
    def _range_parent_marker(object_id: str, name: str) -> RelationshipTuple:
        """Use an unreferenced binding object as a permanent, non-granting write marker."""
        _, range_uuid = object_id.split(":", 1)
        return RelationshipTuple(f"principal:{range_uuid}", "candidate", f"authorization_binding:range-parent-{name}")

    def _write_range_creation(self, edge: HierarchyRelationshipChange) -> None:
        marker = self._range_parent_marker(edge.object, f"creation-{edge.object.removeprefix('range:')}")
        if not self._relationship_present(marker):
            writes = (marker,) if self._relationship_present(edge.grant_tuple) else (marker, edge.grant_tuple)
            self._write_tuples(writes, (), ignore_conflicts=False)

    def write_range_parent_move(self, move: RangeParentMove) -> None:
        """Atomically replace the parent. A duplicate receipt cannot replay a stale move."""
        source, destination = move.source, move.destination
        parents = tuple(
            (relation, parent)
            for relation in _RANGE_PARENT_RELATIONS
            for parent in self._parents(source.object, relation)
        )
        marker = self._range_parent_marker(source.object, f"move-{move.receipt_uuid}")
        creation_marker = self._range_parent_marker(source.object, f"creation-{source.object.removeprefix('range:')}")
        creation_published = self._relationship_present(creation_marker)
        if parents != ((source.relation, source.user),) and (parents or creation_published):
            raise AuthorizationProviderError("OpenFGA range parent does not match the recorded source")
        writes: tuple[RelationshipTuple, ...] = (marker, destination.grant_tuple)
        if not creation_published:
            # A move can publish before creation. Both writes use the same
            # strict marker, so a delayed creation cannot add the old parent.
            writes = (*writes, creation_marker)
        self._write_tuples(writes, source.writes if parents else (), ignore_conflicts=False)

    def range_parent_move_confirmed(self, move: RangeParentMove) -> bool:
        """Read the exact destination and its durable write marker from the primary."""
        edge = move.destination
        return self._relationship_present(self._range_parent_marker(edge.object, f"move-{move.receipt_uuid}")) and (
            self._exact_range_parent(edge.object, edge.relation, edge.user)
        )

    def _relationship_present(self, tuple_key: RelationshipTuple) -> bool:
        body = ReadRequestTupleKey(user=tuple_key.user, relation=tuple_key.relation, object=tuple_key.object)
        try:
            response = self._client.read(body, self._options)
        except Exception as exc:
            raise AuthorizationProviderError("OpenFGA relationship read failed") from exc
        return bool(response.tuples)

    def read_relationships(
        self,
        change: AuthorizationRelationshipChange | VersionedRelationshipChange,
    ) -> RelationshipState:
        if isinstance(change, CutoverRelationshipChange):
            return RelationshipState(grant_present=self._relationship_present(change.grant_tuple), deny_present=False)
        if isinstance(change, VersionedRelationshipChange):
            complete = all(self._relationship_present(item) for item in change.writes)
            return RelationshipState(
                grant_present=complete and change.effect == PolicyEffect.GRANT,
                deny_present=complete and change.effect == PolicyEffect.REVOKE,
            )
        grant = change.grant_tuple
        deny = change.deny_tuple
        return RelationshipState(
            grant_present=self._relationship_present(grant),
            deny_present=self._relationship_present(deny),
        )

    def read_changes(
        self,
        object_type: RelationshipObjectType,
        *,
        continuation_token: str = "",
        page_size: int = 100,
    ) -> RelationshipChangePage:
        if object_type not in {
            "principal",
            "group",
            "role",
            "installation",
            "account",
            "organization",
            "workspace",
            "event",
            "range",
        }:
            raise AuthorizationProviderError("Invalid OpenFGA diagnostic object type")
        if not 1 <= page_size <= 100:
            raise AuthorizationProviderError("Invalid OpenFGA diagnostic page size")
        options: _SdkOptions = {"page_size": page_size}
        if continuation_token:
            options["continuation_token"] = continuation_token
        try:
            response = self._client.read_changes(ClientReadChangesRequest(type=object_type), options)
        except Exception as exc:
            raise AuthorizationProviderError("OpenFGA change read failed") from exc
        return RelationshipChangePage(
            change_count=len(response.changes or ()),
            continuation_token=response.continuation_token or "",
        )

    def read_relationship_subjects(self, relation: str, object_value: str, *, limit: int = 2) -> tuple[str, ...]:
        """Read a bounded bootstrap relation without exposing a generic tuple query."""
        if relation != "direct_administrator" or object_value != _INSTALLATION_ROOT or not 1 <= limit <= 2:
            raise AuthorizationProviderError("Invalid OpenFGA bootstrap relationship query")
        body = ReadRequestTupleKey(relation=relation, object=object_value)
        try:
            response = self._client.read(body, {**self._options, "page_size": limit})
            subjects = tuple(str(item.key.user) for item in (response.tuples or ()))
        except Exception as exc:
            raise AuthorizationProviderError("OpenFGA relationship read failed") from exc
        if len(subjects) > limit or any(not re.fullmatch(r"principal:[0-9a-f-]{36}", item) for item in subjects):
            raise AuthorizationProviderError("OpenFGA bootstrap relationship query is invalid")
        return subjects


def _object_uuids(objects: object, request: PermittedObjectsRequest) -> frozenset[UUID] | None:
    """Parse a ListObjects result of distinct target-type objects within the request limit."""
    if not isinstance(objects, list) or len(objects) > request.limit:
        return None
    prefix = f"{request.target_type}:"
    try:
        uuids = frozenset(UUID(value.removeprefix(prefix)) for value in objects if value.startswith(prefix))
    except (AttributeError, TypeError, ValueError):
        return None
    return uuids if len(uuids) == len(objects) else None
