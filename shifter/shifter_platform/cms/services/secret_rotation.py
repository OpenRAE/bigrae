"""Service layer for operator-controlled portal secret rotation (#3032).

Applies deployment baseline defaults from ``settings.SECRET_ROTATION_POLICY``,
persists revisioned runtime overrides in ``SecretRotationPolicyState``, calls
the provider-neutral cloud adapter outside database transactions so failure
audit and operation state are never rolled back, and reconciles pending
rotations against verified version promotion.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from cms.models.secret_rotation import SecretRotationPolicyState
from cms.services.field_encryption_rotation import (
    count_values_needing_rotation,
    rotate_encrypted_model_fields,
)
from engine.services import (
    has_legacy_non_raes_aws_ranges,
    queue_ready_range_credential_rotations,
    range_credential_rotations_status,
)
from shared.audit import AuditAction, AuditEntityType, AuditEvent, audit_log
from shared.authorization import AuthorizationRequest, TargetRef, configured_authorization_provider
from shared.cloud import get_secret_rotation_adapter
from shared.cloud.exceptions import CloudProviderNotImplementedError
from shared.cloud.secret_rotation import (
    RotationOutcomeUncertainError,
    SecretRotationAdapter,
    SecretRotationAdapterError,
)
from shared.contracts.secret_rotation import (
    NEVER,
    SECRET_ROTATION_TARGETS,
    RotationInterval,
    SecretRotationPolicy,
    SecretRotationTarget,
    TargetCapability,
    min_rotation_days_for,
)
from shared.credentials import CredentialContext, resolve_current_credential
from shared.identity_scope import ResourceScope


class SecretRotationAdminError(RuntimeError):
    """Classified error raised by secret rotation administration operations."""

    class Kind(StrEnum):
        """Error classification mapped to HTTP status codes."""

        FORBIDDEN = "forbidden"
        UNKNOWN_TARGET = "unknown_target"
        INVALID_INTERVAL = "invalid_interval"
        REVISION_CONFLICT = "revision_conflict"
        ROTATION_PENDING = "rotation_pending"
        CONSUMER_ADOPTION_PENDING = "consumer_adoption_pending"
        UNSUPPORTED_BACKEND = "unsupported_backend"
        PROVIDER_ERROR = "provider_error"

    def __init__(self, kind: Kind, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True, slots=True)
class SecretRotationAuditContext:
    """Trusted request attribution passed into strict-audited commands."""

    actor_type: str
    actor_id: int | None
    request_id: str = ""
    source_ip: str | None = None
    user_agent: str = ""
    actor_principal_uuid: UUID | None = None


@dataclass(frozen=True)
class SecretRotationTargetStatus:
    """API-ready view of one secret target's baseline, override, and last status."""

    target: SecretRotationTarget
    baseline: RotationInterval
    override: RotationInterval | None
    effective: RotationInterval
    effective_source: str
    revision: int
    pending_operation: str
    pending_version_id: str
    last_rotated_at: str | None
    last_rotation_status: str
    last_rotation_error_code: str
    capability: str = "supported"
    capability_reason: str = ""


def _require_admin(actor: CredentialContext) -> CredentialContext:
    """Authorize through the live ADR-066 installation policy."""
    try:
        if not isinstance(actor, CredentialContext):
            raise ValueError("Rotation actor unavailable")
        current = resolve_current_credential(actor)
        if current.kind == "temporary":
            raise ValueError("Temporary principal")
        decision = configured_authorization_provider().check(
            AuthorizationRequest(
                current.principal,
                "installation.manage_secret_rotation",
                TargetRef("installation"),
                ResourceScope("installation"),
                current.ceiling,
            )
        )
        if not decision.allowed:
            raise ValueError("Secret rotation denied")
        return current
    except Exception as exc:
        raise SecretRotationAdminError(
            SecretRotationAdminError.Kind.FORBIDDEN,
            "Secret rotation administration denied.",
        ) from exc


_AUDIT_AUTO_RECONCILE = "secret_rotation.auto_reconcile"
_AUDIT_SCHEDULE_RECONCILE = "secret_rotation.schedule_reconcile"
_AUDIT_SCHEDULE_UPDATE = "secret_rotation.schedule_update"
_AUDIT_SCHEDULE_RESET = "secret_rotation.schedule_reset"
_MSG_CONCURRENT_CHANGE = "The rotation policy changed concurrently; refresh and try again."
_MSG_OPERATION_PENDING = "Another rotation operation is already in progress for this secret."


def _adapter_or_error(adapter: SecretRotationAdapter | None) -> SecretRotationAdapter:
    """Return the caller-supplied adapter or resolve the configured cloud adapter."""
    if adapter is not None:
        return adapter
    try:
        return get_secret_rotation_adapter()
    except CloudProviderNotImplementedError:
        raise SecretRotationAdminError(
            SecretRotationAdminError.Kind.UNSUPPORTED_BACKEND,
            "Portal secret rotation controls are not supported on this backend.",
        ) from None
    except SecretRotationAdapterError as exc:
        raise SecretRotationAdminError(SecretRotationAdminError.Kind.PROVIDER_ERROR, exc.message) from None


_CONSUMER_OVERLAP_TARGETS = frozenset({"cognito", "django"})
_CONSUMER_ADOPTION_WINDOW = timedelta(hours=24)
_UNCERTAIN_TIMEOUT = timedelta(minutes=15)


def _baseline_policy() -> SecretRotationPolicy:
    """Return the deployment baseline secret rotation policy from Django settings."""
    return getattr(settings, "SECRET_ROTATION_POLICY", SecretRotationPolicy())


def _validate_target(target: str) -> SecretRotationTarget:
    """Validate that ``target`` is one of the four closed portal secret targets."""
    if target not in SECRET_ROTATION_TARGETS:
        raise SecretRotationAdminError(
            SecretRotationAdminError.Kind.UNKNOWN_TARGET,
            "Unknown secret rotation target.",
        )
    return target


def _interval_from_row(row: SecretRotationPolicyState | None) -> RotationInterval | None:
    """Return the persisted runtime override interval, or ``None`` if absent."""
    if row is None or not row.has_override:
        return None
    if row.interval_days is None:
        return NEVER
    return int(row.interval_days)


def _adapter_targets(client: SecretRotationAdapter) -> tuple[SecretRotationTarget, ...]:
    """Return the active backend's logical rotation targets."""
    targets = getattr(client, "targets", None)
    if callable(targets):
        resolved = targets()
        if isinstance(resolved, (tuple, list)):
            return tuple(resolved)
    return SECRET_ROTATION_TARGETS


def _capability_for(client: SecretRotationAdapter, target: SecretRotationTarget) -> TargetCapability:
    """Return the backend capability descriptor for ``target``."""
    lookup = getattr(client, "capability_for", None)
    if callable(lookup):
        cap = lookup(target)
        if isinstance(cap, TargetCapability):
            return cap
    return TargetCapability("supported")


def _require_supported(client: SecretRotationAdapter, target: SecretRotationTarget) -> None:
    """Fail closed when ``target`` is unsupported or not applicable on the active backend."""
    cap = _capability_for(client, target)
    if cap.status != "supported":
        raise SecretRotationAdminError(
            SecretRotationAdminError.Kind.UNSUPPORTED_BACKEND,
            cap.reason or "Secret rotation target is not supported on this backend.",
        )


def _adapter_provider(client: SecretRotationAdapter | None) -> str | None:
    """Return the provider identifier for ``client`` when declared."""
    raw = getattr(client, "provider", None)
    return raw if isinstance(raw, str) and raw else None


def _row_status_projection(
    row: SecretRotationPolicyState | None,
) -> tuple[int, str, str, str | None, str, str]:
    """Extract nullable policy-state row columns with API defaults."""
    if row is None:
        return 0, "", "", None, "idle", ""
    last_rotated_at = row.last_rotated_at.isoformat() if row.last_rotated_at else None
    return (
        row.revision,
        row.pending_operation,
        row.pending_version_id,
        last_rotated_at,
        row.last_rotation_status,
        row.last_rotation_error_code,
    )


def _build_status(
    target: SecretRotationTarget,
    row: SecretRotationPolicyState | None,
    *,
    capability: TargetCapability | None = None,
    provider: str | None = None,
) -> SecretRotationTargetStatus:
    """Build the API-ready status projection for one target."""
    baseline = _baseline_policy().interval_for(target, provider=provider)
    override = _interval_from_row(row)
    effective = override if override is not None else baseline
    cap = capability or TargetCapability("supported")
    revision, pending_op, pending_ver, last_rotated_at, last_status, last_error = _row_status_projection(row)
    return SecretRotationTargetStatus(
        target=target,
        baseline=baseline,
        override=override,
        effective=effective,
        effective_source="runtime" if override is not None else "deployment",
        revision=revision,
        pending_operation=pending_op,
        pending_version_id=pending_ver,
        last_rotated_at=last_rotated_at,
        last_rotation_status=last_status,
        last_rotation_error_code=last_error,
        capability=cap.status,
        capability_reason=cap.reason,
    )


def _parse_iso(raw: str | None) -> datetime | None:
    """Parse an ISO timestamp string into a timezone-aware datetime."""
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)


def _write_audit(
    *,
    entity_id: int,
    context: str,
    audit: SecretRotationAuditContext,
    previous: dict[str, object] | None,
    current: dict[str, object],
) -> None:
    """Record a strict audit event for a secret rotation operation."""
    audit_log(
        AuditEvent(
            entity_type=AuditEntityType.CONFIG,
            entity_id=entity_id,
            action=AuditAction.UPDATE,
            actor_type=audit.actor_type,
            actor_id=audit.actor_id,
            actor_principal_uuid=audit.actor_principal_uuid,
            previous_state=previous,
            new_state=current,
            context=context,
            source_ip=audit.source_ip,
            user_agent=audit.user_agent[:500],
            request_id=audit.request_id[:64],
        ),
        strict=True,
    )


def _complete_rotation(row: SecretRotationPolicyState, obs: object) -> None:
    """Finalize a promoted rotation, keeping it pending until 'never' and live consumers settle."""
    last_rotated_at = getattr(obs, "last_rotated_at", None)
    if last_rotated_at:
        row.last_rotated_at = _parse_iso(last_rotated_at)
    row.pending_version_id = ""
    row.previous_version_id = ""
    if row.pending_interval == NEVER and getattr(obs, "rotation_enabled", False):
        # Never report success while automatic rotation remains enabled (#3032).
        row.last_rotation_status = "pending"
        row.pending_operation = "schedule_update"
        row.last_rotation_error_code = "never_restore_pending"
    elif row.target == "dc-domain-password":
        adoption = range_credential_rotations_status(row.last_rotated_at or row.updated_at)
        if adoption == "pending":
            row.last_rotation_status = "pending"
            row.pending_operation = "range_adoption"
            row.last_rotation_error_code = "range_adoption_pending"
        elif adoption == "failed":
            row.last_rotation_status = "failed"
            row.pending_operation = ""
            row.pending_interval = ""
            row.last_rotation_error_code = "range_adoption_failed"
        else:
            row.last_rotation_status = "succeeded"
            row.last_rotation_error_code = ""
            row.pending_operation = ""
            row.pending_interval = ""
    else:
        row.last_rotation_status = "succeeded"
        row.last_rotation_error_code = ""
        row.pending_operation = ""
        row.pending_interval = ""
    row.save(
        update_fields=[
            "last_rotation_status",
            "last_rotation_error_code",
            "pending_operation",
            "pending_interval",
            "pending_version_id",
            "previous_version_id",
            "last_rotated_at",
            "updated_at",
        ]
    )


def _interval_matches(intended: RotationInterval | str, obs: object) -> bool:
    """Return True if the observed provider schedule matches ``intended``."""
    enabled = getattr(obs, "rotation_enabled", None)
    days = getattr(obs, "interval_days", None)
    if intended == NEVER:
        return enabled is False
    if isinstance(intended, int):
        return enabled is True and days == int(intended)
    return intended.isdigit() and enabled is True and days == int(intended)


def _expire_uncertain(row: SecretRotationPolicyState, *, clear_versions: bool = False) -> None:
    """Mark an unapplied uncertain operation expired so the target unlocks."""
    row.last_rotation_status = "failed"
    row.last_rotation_error_code = "rotation_outcome_expired"
    row.pending_operation = ""
    row.pending_interval = ""
    fields = [
        "last_rotation_status",
        "last_rotation_error_code",
        "pending_operation",
        "pending_interval",
        "updated_at",
    ]
    if clear_versions:
        row.pending_version_id = ""
        row.previous_version_id = ""
        fields.extend(["pending_version_id", "previous_version_id"])
    row.save(update_fields=fields)


def _reconcile_schedule_pending(row: SecretRotationPolicyState, obs: object) -> None:
    """Advance a pending schedule change or expire it if unapplied past timeout."""
    intended = row.pending_interval
    if _interval_matches(intended, obs):
        if row.pending_operation == "schedule_update":
            row.has_override = True
            row.interval_days = None if intended == NEVER else int(intended)
        else:
            row.has_override = False
            row.interval_days = None
        row.last_rotation_status = "succeeded"
        row.last_rotation_error_code = ""
        row.pending_operation = ""
        row.pending_interval = ""
        last_rotated = getattr(obs, "last_rotated_at", None)
        if last_rotated:
            row.last_rotated_at = _parse_iso(last_rotated)
        row.save(
            update_fields=[
                "has_override",
                "interval_days",
                "last_rotation_status",
                "last_rotation_error_code",
                "pending_operation",
                "pending_interval",
                "last_rotated_at",
                "updated_at",
            ]
        )
    elif (
        row.last_rotation_error_code == "rotation_outcome_uncertain"
        and timezone.now() - row.updated_at >= _UNCERTAIN_TIMEOUT
    ):
        _expire_uncertain(row)


def _reconcile_rotation_pending(row: SecretRotationPolicyState, obs: object) -> None:
    """Advance a pending immediate rotation or expire it if unapplied past timeout."""
    current_v = getattr(obs, "current_version_id", "")
    pending_v = getattr(obs, "pending_version_id", "")
    promoted_expected = bool(row.pending_version_id and current_v == row.pending_version_id)
    promoted_since_start = bool(
        row.previous_version_id and current_v and current_v != row.previous_version_id and not pending_v
    )
    if promoted_expected or promoted_since_start:
        _complete_rotation(row, obs)
    elif not row.pending_version_id and pending_v:
        row.pending_version_id = pending_v
        row.save(update_fields=["pending_version_id", "updated_at"])
    elif (
        row.last_rotation_error_code == "rotation_outcome_uncertain"
        and not pending_v
        and timezone.now() - row.updated_at >= _UNCERTAIN_TIMEOUT
    ):
        _expire_uncertain(row, clear_versions=True)


def _reconcile_pending(row: SecretRotationPolicyState, adapter: SecretRotationAdapter) -> None:
    """Reconcile a pending schedule or rotation operation from observed provider state."""
    if row.last_rotation_status != "pending":
        return
    try:
        obs = adapter.observe(row.target)  # type: ignore[arg-type]
    except SecretRotationAdapterError:
        return
    if row.pending_operation == "range_adoption":
        _complete_rotation(row, obs)
    elif row.pending_operation in {"schedule_update", "schedule_reset", "schedule_reconcile"}:
        _reconcile_schedule_pending(row, obs)
    else:
        _reconcile_rotation_pending(row, obs)


def _is_never_restore_pending(row: SecretRotationPolicyState) -> bool:
    """Return True when a promoted rotation is waiting to restore the 'never' schedule."""
    return (
        row.last_rotation_status == "pending"
        and row.pending_operation == "schedule_update"
        and row.pending_interval == NEVER
        and row.last_rotation_error_code == "never_restore_pending"
    )


logger = logging.getLogger(__name__)
_SYSTEM_AUDIT = SecretRotationAuditContext(actor_type="system", actor_id=None, request_id="secret-rotation-reconcile")


def _retry_dc_adoption(client: SecretRotationAdapter, since: datetime | None) -> int:
    """Idempotently retry DC range rotation dispatch and update completion state."""
    try:
        queue_ready_range_credential_rotations(limit=None, since=since)
        dc_obs = client.observe("dc-domain-password")
    except Exception:  # noqa: BLE001  # keep persisted range_adoption phase for retry
        logger.warning("secret_rotation: dc range adoption retry deferred")
        return 0
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(target="dc-domain-password")
        if row.pending_operation == "range_adoption":
            _complete_rotation(row, dc_obs)
            return 1
    return 0


def _restore_never_automatically(
    client: SecretRotationAdapter,
    target: SecretRotationTarget,
    row_id: int,
    reserved_revision: int,
) -> int:
    """Apply 'never' restoration outside DB transactions with strict system audit."""
    try:
        obs = client.update_schedule(target, NEVER)
    except SecretRotationAdapterError as exc:
        _write_audit(
            entity_id=row_id,
            context=_AUDIT_AUTO_RECONCILE,
            audit=_SYSTEM_AUDIT,
            previous={"target": target, "state": "never_restore_pending"},
            current={"target": target, "interval": NEVER, "outcome": "failed", "error_code": exc.code},
        )
        return 0
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(pk=row_id)
        if row.revision == reserved_revision:
            row.has_override = True
            row.interval_days = None
            row.pending_interval = ""
            _complete_rotation(row, obs)
            outcome = (
                "range_adoption_pending" if row.pending_operation == "range_adoption" else row.last_rotation_status
            )
            _write_audit(
                entity_id=row_id,
                context=_AUDIT_AUTO_RECONCILE,
                audit=_SYSTEM_AUDIT,
                previous={"target": target, "state": "never_restore_pending"},
                current={"target": target, "interval": NEVER, "outcome": outcome},
            )
    return 1


def _reconcile_one_target(client: SecretRotationAdapter, target: SecretRotationTarget) -> int:
    """Reconcile a single target's persisted pending state."""
    restore_never = False
    reserved_revision = 0
    row_id = 0
    retry_dc_adoption = False
    dc_adoption_since: datetime | None = None
    actions = 0
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().filter(target=target).first()
        if row is not None and row.last_rotation_status == "pending":
            before_status = row.last_rotation_status
            before_op = row.pending_operation
            if target == "dc-domain-password" and row.pending_operation == "range_adoption":
                retry_dc_adoption = True
                dc_adoption_since = row.last_rotated_at
            else:
                _reconcile_pending(row, client)
            if row.last_rotation_error_code == "rotation_outcome_expired":
                _write_audit(
                    entity_id=row.pk,
                    context=_AUDIT_AUTO_RECONCILE,
                    audit=_SYSTEM_AUDIT,
                    previous={"target": target, "state": "rotation_outcome_uncertain"},
                    current={"target": target, "outcome": "expired"},
                )
            if row.last_rotation_status != before_status or row.pending_operation != before_op:
                actions += 1
            if _is_never_restore_pending(row):
                restore_never = True
                reserved_revision = row.revision + 1
                row.revision = reserved_revision
                row.save(update_fields=["revision", "updated_at"])
                row_id = row.pk
                _write_audit(
                    entity_id=row_id,
                    context=_AUDIT_AUTO_RECONCILE,
                    audit=_SYSTEM_AUDIT,
                    previous={"target": target, "state": "never_restore_pending"},
                    current={"target": target, "interval": NEVER, "outcome": "accepted"},
                )
    if retry_dc_adoption:
        actions += _retry_dc_adoption(client, dc_adoption_since)
    elif restore_never:
        actions += _restore_never_automatically(client, target, row_id, reserved_revision)
    return actions


def _detect_dc_scheduled_rotation(client: SecretRotationAdapter) -> int:
    """Detect scheduled dc-domain-password rotations and queue live range updates."""
    try:
        dc_obs = client.observe("dc-domain-password")
    except SecretRotationAdapterError:
        return 0
    observed_last = _parse_iso(dc_obs.last_rotated_at)
    actions = 0
    if observed_last is not None:
        should_queue = False
        with transaction.atomic():
            row, _ = SecretRotationPolicyState.objects.select_for_update().get_or_create(target="dc-domain-password")
            if row.last_rotation_status != "pending" and (
                row.last_rotated_at is None or observed_last > row.last_rotated_at
            ):
                row.last_rotated_at = observed_last
                row.last_rotation_status = "pending"
                row.pending_operation = "range_adoption"
                row.last_rotation_error_code = "range_adoption_pending"
                row.save(
                    update_fields=[
                        "last_rotated_at",
                        "last_rotation_status",
                        "pending_operation",
                        "last_rotation_error_code",
                        "updated_at",
                    ]
                )
                should_queue = True
        if should_queue:
            queue_ready_range_credential_rotations(limit=None)
            with transaction.atomic():
                row = SecretRotationPolicyState.objects.select_for_update().get(target="dc-domain-password")
                _complete_rotation(row, dc_obs)
            actions = 1
    return actions


def _reserve_scheduled_target(
    target: SecretRotationTarget,
    message_id: str,
    current_version_id: str,
    provider: str | None,
) -> tuple[int, RotationInterval | None, bool]:
    """Reserve a target row for a scheduled notification.

    Returns ``(row_id, effective_interval, should_ack_skip)``.
    """
    with transaction.atomic():
        row, _ = SecretRotationPolicyState.objects.select_for_update().get_or_create(target=target)
        if row.last_rotation_status == "pending":
            return 0, None, False
        override = _interval_from_row(row)
        effective = override if override is not None else _baseline_policy().interval_for(target, provider=provider)
        if effective == NEVER:
            return 0, None, True
        row.revision += 1
        row.last_rotation_status = "pending"
        row.pending_operation = f"sched:{message_id[:24]}"
        row.pending_interval = str(int(effective))
        row.previous_version_id = current_version_id
        row.pending_version_id = ""
        row.last_rotation_error_code = ""
        row.save(
            update_fields=[
                "revision",
                "last_rotation_status",
                "pending_operation",
                "pending_interval",
                "previous_version_id",
                "pending_version_id",
                "last_rotation_error_code",
                "updated_at",
            ]
        )
        return row.pk, effective, False


def _as_rotation_target(value: object) -> SecretRotationTarget | None:
    """Narrow an untrusted notification target value to a known ``SecretRotationTarget``."""
    for candidate in SECRET_ROTATION_TARGETS:
        if value == candidate:
            return candidate
    return None


def _handle_one_scheduled_notification(
    client: SecretRotationAdapter,
    raw_item: tuple[object, ...],
    provider: str | None,
) -> tuple[str | None, int]:
    """Process one pulled notification, returning ``(ack_id_or_none, action_count)``."""
    ack_id, message_id, raw_target = raw_item if len(raw_item) == 3 else (raw_item[0], raw_item[0], raw_item[1])
    ack_str = str(ack_id)
    target = _as_rotation_target(raw_target)
    if target is None or _capability_for(client, target).status != "supported":
        return ack_str, 0
    try:
        current_obs = client.observe(target)
    except SecretRotationAdapterError:
        return None, 0
    row_id, effective, skip_ack = _reserve_scheduled_target(
        target, str(message_id), current_obs.current_version_id, provider
    )
    result: tuple[str | None, int] = (ack_str if skip_ack else None, 0)
    if not skip_ack and effective is not None:
        try:
            obs = client.rotate_now(target, effective)
            _finalize_immediate_rotation(client, row_id, target, effective, obs)
            result = (ack_str, 1)
        except SecretRotationAdapterError as exc:
            with contextlib.suppress(SecretRotationAdminError):
                _record_immediate_rotation_error(row_id, target, effective, exc, _SYSTEM_AUDIT)
    return result


def _process_scheduled_notifications(client: SecretRotationAdapter) -> int:
    """Consume authenticated GCP Pub/Sub ``SECRET_ROTATE`` notifications (#3066)."""
    pull = getattr(client, "pull_rotation_notifications", None)
    ack = getattr(client, "acknowledge_notifications", None)
    if not callable(pull) or not callable(ack):
        return 0
    try:
        items = pull()
    except Exception:  # noqa: BLE001  # keep subscription messages for next worker pass
        logger.warning("secret_rotation: scheduled notification pull deferred")
        return 0
    provider = _adapter_provider(client)
    ack_ids: list[str] = []
    actions = 0
    for raw_item in items or ():
        ack_id, count = _handle_one_scheduled_notification(client, raw_item, provider)
        if ack_id is not None:
            ack_ids.append(ack_id)
        actions += count
    if ack_ids:
        ack(ack_ids)
    return actions


def _row_ready_for_overlap_retirement(target: SecretRotationTarget) -> bool:
    """Return True when ``target`` has completed adoption and has no pending operation."""
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().filter(target=target).first()
        if row is None or row.last_rotation_status != "succeeded" or row.last_rotated_at is None:
            return False
        return not row.pending_operation and timezone.now() - row.last_rotated_at >= _CONSUMER_ADOPTION_WINDOW


def _retire_adopted_overlap_keys(client: SecretRotationAdapter, target: SecretRotationTarget) -> int:
    """Idempotently retire superseded overlap keys under a row lock after adoption (core-F9, security-F2)."""
    retire = getattr(client, "retire_superseded_keys", None)
    if not callable(retire) or target not in {"django", "field-encryption", "openfga-preshared"}:
        return 0
    ready = _row_ready_for_overlap_retirement(target)
    if ready and target == "field-encryption":
        rotate_encrypted_model_fields()
        ready = count_values_needing_rotation() == 0
    retired: object = None
    if ready:
        try:
            retired = retire(target)
        except SecretRotationAdapterError:
            retired = None
    return 1 if retired is not None else 0


def reconcile_pending_secret_rotations(*, adapter: SecretRotationAdapter | None = None) -> int:
    """Automatic background owner for pending rotations and 'never' restoration (#3032, #3066).

    Called by ``worker-reconciler`` every 60 seconds:
    - Advances pending schedule/rotation rows from provider state.
    - Restores ``"never"`` automatically once an asynchronous immediate rotation
      finishes promoting, using strict system audit records.
    - Consumes authenticated GCP Pub/Sub ``SECRET_ROTATE`` notifications through
      the same durable reservation path.
    - Retires superseded authentication overlap keys after consumer adoption.
    - Detects scheduled AWS ``dc-domain-password`` rotations and queues exhaustive
      live range credential rotations so running domain controllers stay in sync.
    """
    try:
        client = _adapter_or_error(adapter)
    except SecretRotationAdminError:
        return 0
    active_targets = _adapter_targets(client)
    supported_targets = [target for target in active_targets if _capability_for(client, target).status == "supported"]
    actions = sum(_reconcile_one_target(client, target) for target in supported_targets)
    actions += _process_scheduled_notifications(client)
    actions += sum(_retire_adopted_overlap_keys(client, target) for target in supported_targets)
    if "dc-domain-password" in supported_targets:
        return actions + _detect_dc_scheduled_rotation(client)
    return actions


@dataclass(frozen=True, slots=True)
class _ReconcileContext:
    """Reservation context shared across reconcile completion and error handlers."""

    row_id: int
    reserved_revision: int
    restore_never: bool
    target: SecretRotationTarget
    target_interval: RotationInterval
    previous_interval: RotationInterval | str
    audit: SecretRotationAuditContext


def _apply_reconcile_success(ctx: _ReconcileContext, obs: object) -> SecretRotationTargetStatus:
    """Commit a verified reconcile result and write its completion audit record."""
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(pk=ctx.row_id)
        if row.revision != ctx.reserved_revision:
            raise SecretRotationAdminError(
                SecretRotationAdminError.Kind.REVISION_CONFLICT,
                _MSG_CONCURRENT_CHANGE,
            )
        if ctx.restore_never:
            row.has_override = True
            row.interval_days = None
            row.pending_interval = ""
            _complete_rotation(row, obs)
        else:
            row.has_override = False
            row.interval_days = None
            row.last_rotation_status = "succeeded"
            row.last_rotation_error_code = ""
            row.pending_operation = ""
            row.pending_interval = ""
            last_rotated = getattr(obs, "last_rotated_at", None)
            if last_rotated:
                row.last_rotated_at = _parse_iso(last_rotated)
            row.save()
        _write_audit(
            entity_id=ctx.row_id,
            context=_AUDIT_SCHEDULE_RECONCILE,
            audit=ctx.audit,
            previous={"target": ctx.target, "interval": ctx.previous_interval},
            current={"target": ctx.target, "interval": ctx.target_interval, "outcome": "succeeded"},
        )
        return _build_status(ctx.target, row)


def _handle_reconcile_error(ctx: _ReconcileContext, exc: SecretRotationAdapterError) -> None:
    """Persist uncertain or definitive reconcile errors and audit the outcome."""
    uncertain = isinstance(exc, RotationOutcomeUncertainError)
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(pk=ctx.row_id)
        if row.revision == ctx.reserved_revision:
            if uncertain:
                row.last_rotation_error_code = exc.code
                row.save(update_fields=["last_rotation_error_code", "updated_at"])
            else:
                row.last_rotation_status = "pending" if ctx.restore_never else "failed"
                row.last_rotation_error_code = "never_restore_pending" if ctx.restore_never else exc.code
                if not ctx.restore_never:
                    row.pending_operation = ""
                    row.pending_interval = ""
                row.save(
                    update_fields=[
                        "last_rotation_status",
                        "last_rotation_error_code",
                        "pending_operation",
                        "pending_interval",
                        "updated_at",
                    ]
                )
    _write_audit(
        entity_id=ctx.row_id,
        context=_AUDIT_SCHEDULE_RECONCILE,
        audit=ctx.audit,
        previous={"target": ctx.target, "interval": ctx.previous_interval},
        current={
            "target": ctx.target,
            "interval": ctx.target_interval,
            "outcome": "uncertain" if uncertain else "failed",
            "error_code": exc.code,
        },
    )
    kind = SecretRotationAdminError.Kind.ROTATION_PENDING if uncertain else SecretRotationAdminError.Kind.PROVIDER_ERROR
    raise SecretRotationAdminError(kind, exc.message) from None


def _observed_interval_label(obs: object) -> RotationInterval | str:
    """Return the observed schedule as days, 'never', or 'unknown'."""
    if getattr(obs, "rotation_enabled", None) is False:
        return NEVER
    days = getattr(obs, "interval_days", None)
    return days if days is not None else "unknown"


def _reserve_reconcile(
    client: SecretRotationAdapter,
    target: SecretRotationTarget,
    baseline: RotationInterval,
    audit: SecretRotationAuditContext,
) -> tuple[SecretRotationTargetStatus | None, int, int, bool, RotationInterval, RotationInterval | str]:
    """Reserve a target row for baseline reconciliation or pending 'never' restoration."""
    with transaction.atomic():
        row, _ = SecretRotationPolicyState.objects.select_for_update().get_or_create(target=target)
        _reconcile_pending(row, client)
        restore_never = _is_never_restore_pending(row)
        target_interval: RotationInterval = NEVER if restore_never else baseline
        if row.has_override and not restore_never:
            return _build_status(target, row), 0, 0, False, target_interval, baseline
        if row.last_rotation_status == "pending" and not restore_never:
            raise SecretRotationAdminError(
                SecretRotationAdminError.Kind.ROTATION_PENDING,
                _MSG_OPERATION_PENDING,
            )
        try:
            obs = client.observe(target)
        except SecretRotationAdapterError as exc:
            raise SecretRotationAdminError(SecretRotationAdminError.Kind.PROVIDER_ERROR, exc.message) from None
        if _interval_matches(target_interval, obs):
            if restore_never:
                row.pending_interval = ""
                _complete_rotation(row, obs)
            return _build_status(target, row), 0, 0, False, target_interval, baseline
        previous_interval = _observed_interval_label(obs)
        reserved_revision = row.revision + 1
        row.revision = reserved_revision
        row.last_rotation_status = "pending"
        row.last_rotation_error_code = ""
        row.pending_operation = "schedule_update" if restore_never else "schedule_reconcile"
        row.pending_interval = NEVER if target_interval == NEVER else str(int(target_interval))
        row.save(
            update_fields=[
                "revision",
                "last_rotation_status",
                "last_rotation_error_code",
                "pending_operation",
                "pending_interval",
                "updated_at",
            ]
        )
        row_id = row.pk
        _write_audit(
            entity_id=row_id,
            context=_AUDIT_SCHEDULE_RECONCILE,
            audit=audit,
            previous={"target": target, "interval": previous_interval},
            current={"target": target, "interval": target_interval, "outcome": "accepted"},
        )
        return None, row_id, reserved_revision, restore_never, target_interval, previous_interval


def reconcile_secret_rotation_baseline(
    actor: CredentialContext,
    raw_target: str,
    *,
    audit: SecretRotationAuditContext,
    adapter: SecretRotationAdapter | None = None,
) -> SecretRotationTargetStatus:
    """Apply the deployment baseline to the provider when no UI override exists.

    Explicitly CSRF-protected, authorized, and strictly audited so changed
    deployment baselines (including ``"never"``) have a real runtime owner
    without mutating AWS from read endpoints.
    """
    _require_admin(actor)
    target = _validate_target(raw_target)
    baseline = _baseline_policy().interval_for(target)
    client = _adapter_or_error(adapter)
    _require_supported(client, target)
    shortcut, row_id, reserved_revision, restore_never, target_interval, previous_interval = _reserve_reconcile(
        client, target, baseline, audit
    )
    if shortcut is not None:
        return shortcut
    ctx = _ReconcileContext(
        row_id=row_id,
        reserved_revision=reserved_revision,
        restore_never=restore_never,
        target=target,
        target_interval=target_interval,
        previous_interval=previous_interval,
        audit=audit,
    )
    try:
        obs = client.update_schedule(target, target_interval)
    except SecretRotationAdapterError as exc:
        _handle_reconcile_error(ctx, exc)
    return _apply_reconcile_success(ctx, obs)


def get_secret_rotation_settings(
    actor: CredentialContext,
    *,
    adapter: SecretRotationAdapter | None = None,
) -> list[SecretRotationTargetStatus]:
    """Return all configured portal secret rotation targets and their effective state.

    Read-only with respect to provider schedules: never writes to AWS from a GET
    request (preserving CSRF and strict-audit boundaries).
    """
    _require_admin(actor)
    rows = {row.target: row for row in SecretRotationPolicyState.objects.all()}
    client = _adapter_or_error(adapter)
    active_targets = _adapter_targets(client)
    capabilities = {target: _capability_for(client, target) for target in active_targets}
    for target in active_targets:
        if capabilities[target].status != "supported":
            continue
        with transaction.atomic():
            row = SecretRotationPolicyState.objects.select_for_update().filter(target=target).first()
            if row is not None:
                _reconcile_pending(row, client)
                rows[target] = row
    provider = _adapter_provider(client)
    return [
        _build_status(target, rows.get(target), capability=capabilities[target], provider=provider)
        for target in active_targets
    ]


def _validate_schedule_update(target: SecretRotationTarget, interval: RotationInterval) -> None:
    """Enforce per-target minimum intervals and block legacy DC rotation."""
    if isinstance(interval, int) and interval < min_rotation_days_for(target):
        minimum = min_rotation_days_for(target)
        raise SecretRotationAdminError(
            SecretRotationAdminError.Kind.INVALID_INTERVAL,
            f"{target} requires at least {minimum} days between scheduled rotations "
            "to allow the daily credential refresh cycle to adopt each version.",
        )
    if target == "dc-domain-password" and interval != NEVER and has_legacy_non_raes_aws_ranges():
        raise SecretRotationAdminError(
            SecretRotationAdminError.Kind.PROVIDER_ERROR,
            "Cannot enable automatic dc-domain-password rotation while legacy non-RAES AWS ranges are active.",
        )


def _apply_schedule_mutation(
    client: SecretRotationAdapter,
    target: SecretRotationTarget,
    new_interval: RotationInterval,
    *,
    expected_revision: int,
    pending_operation: str,
    audit: SecretRotationAuditContext,
) -> SecretRotationTargetStatus:
    """Reserve, execute, audit, and finalize a schedule update or reset under CAS."""
    is_override = pending_operation == "schedule_update"
    audit_context = _AUDIT_SCHEDULE_UPDATE if is_override else _AUDIT_SCHEDULE_RESET
    with transaction.atomic():
        row, _ = SecretRotationPolicyState.objects.select_for_update().get_or_create(target=target)
        if row.revision != expected_revision:
            raise SecretRotationAdminError(
                SecretRotationAdminError.Kind.REVISION_CONFLICT,
                "The rotation policy changed; refresh and try again.",
            )
        if row.last_rotation_status == "pending":
            raise SecretRotationAdminError(
                SecretRotationAdminError.Kind.ROTATION_PENDING,
                _MSG_OPERATION_PENDING,
            )
        previous_interval = _interval_from_row(row) or _baseline_policy().interval_for(target)
        reserved_revision = row.revision + 1
        row.revision = reserved_revision
        row.last_rotation_status = "pending"
        row.last_rotation_error_code = ""
        row.pending_operation = pending_operation
        row.pending_interval = NEVER if new_interval == NEVER else str(int(new_interval))
        row.save(
            update_fields=[
                "revision",
                "last_rotation_status",
                "last_rotation_error_code",
                "pending_operation",
                "pending_interval",
                "updated_at",
            ]
        )
        row_id = row.pk
        _write_audit(
            entity_id=row_id,
            context=audit_context,
            audit=audit,
            previous={"target": target, "interval": previous_interval},
            current={"target": target, "interval": new_interval, "outcome": "accepted"},
        )
    ctx = _ReconcileContext(
        row_id=row_id,
        reserved_revision=reserved_revision,
        restore_never=False,
        target=target,
        target_interval=new_interval,
        previous_interval=previous_interval,
        audit=audit,
    )
    try:
        obs = client.update_schedule(target, new_interval)
    except SecretRotationAdapterError as exc:
        _record_schedule_mutation_error(ctx, audit_context, exc)
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(pk=row_id)
        if row.revision != reserved_revision:
            raise SecretRotationAdminError(
                SecretRotationAdminError.Kind.REVISION_CONFLICT,
                _MSG_CONCURRENT_CHANGE,
            )
        row.has_override = is_override
        row.interval_days = None if (not is_override or new_interval == NEVER) else int(new_interval)
        row.last_rotation_status = "succeeded"
        row.last_rotation_error_code = ""
        row.pending_operation = ""
        row.pending_interval = ""
        if obs.last_rotated_at:
            row.last_rotated_at = _parse_iso(obs.last_rotated_at)
        row.save()
        _write_audit(
            entity_id=row_id,
            context=audit_context,
            audit=audit,
            previous={"target": target, "interval": previous_interval},
            current={"target": target, "interval": new_interval, "outcome": "succeeded"},
        )
        return _build_status(target, row)


def _record_schedule_mutation_error(
    ctx: _ReconcileContext,
    audit_context: str,
    exc: SecretRotationAdapterError,
) -> None:
    """Persist uncertain or definitive schedule mutation errors and raise."""
    uncertain = isinstance(exc, RotationOutcomeUncertainError)
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(pk=ctx.row_id)
        if row.revision == ctx.reserved_revision:
            row.last_rotation_error_code = exc.code
            if uncertain:
                row.save(update_fields=["last_rotation_error_code", "updated_at"])
            else:
                row.last_rotation_status = "failed"
                row.pending_operation = ""
                row.pending_interval = ""
                row.save(
                    update_fields=[
                        "last_rotation_status",
                        "last_rotation_error_code",
                        "pending_operation",
                        "pending_interval",
                        "updated_at",
                    ]
                )
    _write_audit(
        entity_id=ctx.row_id,
        context=audit_context,
        audit=ctx.audit,
        previous={"target": ctx.target, "interval": ctx.previous_interval},
        current={
            "target": ctx.target,
            "interval": ctx.target_interval,
            "outcome": "uncertain" if uncertain else "failed",
            "error_code": exc.code,
        },
    )
    kind = SecretRotationAdminError.Kind.ROTATION_PENDING if uncertain else SecretRotationAdminError.Kind.PROVIDER_ERROR
    raise SecretRotationAdminError(kind, exc.message) from None


def update_secret_rotation_interval(
    actor: CredentialContext,
    raw_target: str,
    interval: RotationInterval,
    *,
    expected_revision: int,
    audit: SecretRotationAuditContext,
    adapter: SecretRotationAdapter | None = None,
) -> SecretRotationTargetStatus:
    """Replace one target's rotation interval (1..365 or ``"never"``) under revision CAS."""
    _require_admin(actor)
    target = _validate_target(raw_target)
    _validate_schedule_update(target, interval)
    client = _adapter_or_error(adapter)
    _require_supported(client, target)
    return _apply_schedule_mutation(
        client,
        target,
        interval,
        expected_revision=expected_revision,
        pending_operation="schedule_update",
        audit=audit,
    )


def reset_secret_rotation_interval(
    actor: CredentialContext,
    raw_target: str,
    *,
    expected_revision: int,
    audit: SecretRotationAuditContext,
    adapter: SecretRotationAdapter | None = None,
) -> SecretRotationTargetStatus:
    """Remove a target's runtime override so the deployment baseline applies again."""
    _require_admin(actor)
    target = _validate_target(raw_target)
    baseline = _baseline_policy().interval_for(target)
    client = _adapter_or_error(adapter)
    _require_supported(client, target)
    return _apply_schedule_mutation(
        client,
        target,
        baseline,
        expected_revision=expected_revision,
        pending_operation="schedule_reset",
        audit=audit,
    )


def _reserve_immediate_rotation(
    client: SecretRotationAdapter,
    target: SecretRotationTarget,
    audit: SecretRotationAuditContext,
) -> tuple[int, RotationInterval]:
    """Reserve a target row for immediate rotation and enforce overlap guards."""
    with transaction.atomic():
        row, _ = SecretRotationPolicyState.objects.select_for_update().get_or_create(target=target)
        _reconcile_pending(row, client)
        if row.last_rotation_status == "pending":
            raise SecretRotationAdminError(
                SecretRotationAdminError.Kind.ROTATION_PENDING,
                "A rotation is already in progress for this secret.",
            )
        try:
            pre_obs = client.observe(target)
        except SecretRotationAdapterError as exc:
            raise SecretRotationAdminError(
                SecretRotationAdminError.Kind.PROVIDER_ERROR,
                exc.message,
            ) from None
        if target in _CONSUMER_OVERLAP_TARGETS:
            observed_last = _parse_iso(pre_obs.last_rotated_at)
            candidates = [ts for ts in (row.last_rotated_at, observed_last) if ts is not None]
            if any(timezone.now() - ts < _CONSUMER_ADOPTION_WINDOW for ts in candidates):
                raise SecretRotationAdminError(
                    SecretRotationAdminError.Kind.CONSUMER_ADOPTION_PENDING,
                    "Wait for the daily credential refresh cycle before rotating this secret again.",
                )
        effective = _interval_from_row(row) or _baseline_policy().interval_for(target)
        row.last_rotation_status = "pending"
        row.last_rotation_error_code = ""
        row.pending_operation = "rotate_now"
        row.pending_interval = NEVER if effective == NEVER else str(int(effective))
        row.pending_version_id = ""
        row.previous_version_id = pre_obs.current_version_id
        row.save(
            update_fields=[
                "last_rotation_status",
                "last_rotation_error_code",
                "pending_operation",
                "pending_interval",
                "pending_version_id",
                "previous_version_id",
                "updated_at",
            ]
        )
        _write_audit(
            entity_id=row.pk,
            context="secret_rotation.rotate_now",
            audit=audit,
            previous={"target": target, "interval": effective},
            current={"target": target, "interval": effective, "outcome": "accepted"},
        )
        return row.pk, effective


def _record_immediate_rotation_error(
    row_id: int,
    target: SecretRotationTarget,
    effective: RotationInterval,
    exc: SecretRotationAdapterError,
    audit: SecretRotationAuditContext,
) -> None:
    """Persist uncertain or definitive immediate rotation errors and raise."""
    uncertain = isinstance(exc, RotationOutcomeUncertainError)
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(pk=row_id)
        row.last_rotation_error_code = exc.code
        if isinstance(exc, RotationOutcomeUncertainError):
            if exc.requested_version_id:
                row.pending_version_id = exc.requested_version_id
            row.save(update_fields=["last_rotation_error_code", "pending_version_id", "updated_at"])
        else:
            row.last_rotation_status = "failed"
            row.pending_operation = ""
            row.pending_interval = ""
            row.pending_version_id = ""
            row.previous_version_id = ""
            row.save(
                update_fields=[
                    "last_rotation_status",
                    "last_rotation_error_code",
                    "pending_operation",
                    "pending_interval",
                    "pending_version_id",
                    "previous_version_id",
                    "updated_at",
                ]
            )
    _write_audit(
        entity_id=row_id,
        context="secret_rotation.rotate_now",
        audit=audit,
        previous={"target": target, "interval": effective},
        current={
            "target": target,
            "interval": effective,
            "outcome": "uncertain" if uncertain else "failed",
            "error_code": exc.code,
        },
    )
    kind = SecretRotationAdminError.Kind.ROTATION_PENDING if uncertain else SecretRotationAdminError.Kind.PROVIDER_ERROR
    raise SecretRotationAdminError(kind, exc.message) from None


def _finalize_immediate_rotation(
    client: SecretRotationAdapter,
    row_id: int,
    target: SecretRotationTarget,
    effective: RotationInterval,
    obs: object,
) -> SecretRotationTargetStatus:
    """Track pending versions, restore 'never' if promoted, and queue DC rotations."""
    if target == "dc-domain-password":
        # Rotate live native EC2 RAES domain controller credentials exhaustively
        # over the pinned management channel (#3032).
        queue_ready_range_credential_rotations(limit=None)
    requested_v = getattr(obs, "requested_version_id", "")
    current_v = getattr(obs, "current_version_id", "")
    pending_v = getattr(obs, "pending_version_id", "")
    promoted_now = bool(requested_v and current_v == requested_v)
    if promoted_now and effective == NEVER and getattr(obs, "rotation_enabled", False):
        try:
            obs = client.update_schedule(target, NEVER)
        except SecretRotationAdapterError:
            with transaction.atomic():
                row = SecretRotationPolicyState.objects.select_for_update().get(pk=row_id)
                _complete_rotation(row, obs)
                return _build_status(target, row)
    with transaction.atomic():
        row = SecretRotationPolicyState.objects.select_for_update().get(pk=row_id)
        if promoted_now:
            _complete_rotation(row, obs)
            return _build_status(target, row)
        row.last_rotation_status = "pending"
        row.pending_version_id = pending_v or requested_v
        row.last_rotation_error_code = ""
        last_rotated = getattr(obs, "last_rotated_at", None)
        if last_rotated:
            row.last_rotated_at = _parse_iso(last_rotated)
        row.save(
            update_fields=[
                "last_rotation_status",
                "last_rotation_error_code",
                "pending_operation",
                "pending_interval",
                "pending_version_id",
                "last_rotated_at",
                "updated_at",
            ]
        )
        return _build_status(target, row)


def trigger_immediate_rotation(
    actor: CredentialContext,
    raw_target: str,
    *,
    audit: SecretRotationAuditContext,
    adapter: SecretRotationAdapter | None = None,
) -> SecretRotationTargetStatus:
    """Start an immediate rotation and keep it pending until AWS promotes the new version."""
    _require_admin(actor)
    target = _validate_target(raw_target)
    client = _adapter_or_error(adapter)
    _require_supported(client, target)
    if target == "dc-domain-password" and has_legacy_non_raes_aws_ranges():
        raise SecretRotationAdminError(
            SecretRotationAdminError.Kind.PROVIDER_ERROR,
            "Cannot rotate dc-domain-password while legacy non-RAES AWS ranges are active.",
        )
    row_id, effective = _reserve_immediate_rotation(client, target, audit)
    try:
        obs = client.rotate_now(target, effective)
    except SecretRotationAdapterError as exc:
        _record_immediate_rotation_error(row_id, target, effective, exc, audit)
    return _finalize_immediate_rotation(client, row_id, target, effective, obs)
