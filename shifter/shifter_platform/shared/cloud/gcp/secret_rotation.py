"""GCP Secret Manager implementation of :class:`SecretRotationAdapter` (#3066).

Reads rotation metadata (``get_secret`` / ``list_secret_versions``), updates
schedules via ``update_secret`` with an explicit ``update_mask``, executes
target-specific secret rotations via ``GcpSecretRotationExecutor``, retires
superseded authentication keys after adoption, and pulls validated
``SECRET_ROTATE`` notifications from the deployment Pub/Sub subscription.
Never returns secret payloads and never leaks raw Google error text.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from google.api_core import exceptions as api_exceptions
from google.cloud import pubsub_v1, secretmanager

from shared.cloud.secret_rotation import (
    RotationObservation,
    RotationOutcomeUncertainError,
    SecretRotationAdapterError,
)
from shared.cloud.secret_rotation_executor import (
    RotationExecutorError,
    parse_rotation_notification,
    retire_django_fallbacks,
    retire_field_encryption_fallbacks,
    retire_openfga_previous_keys,
    rotate_django_payload,
    rotate_field_encryption_payload,
    rotate_hex_key,
    rotate_openfga_preshared_keys,
    rotate_sql_password,
)
from shared.contracts.secret_rotation import (
    GCP_ROTATION_TARGETS,
    GCP_TARGET_CAPABILITIES,
    NEVER,
    RotationInterval,
    SecretRotationTarget,
    TargetCapability,
)

# Each supported target binds to its own physical Secret Manager resource so
# independent schedules and version histories never collide (core-F5 / security-F4).
_TARGET_ENV_BINDINGS: dict[SecretRotationTarget, str] = {
    "django": "APP_SECRET_ID",
    "field-encryption": "FIELD_ENCRYPTION_SECRET_ID",
    "guacamole-json-auth": "GUACAMOLE_SECRET_ID",
    "guacamole-db": "GUACAMOLE_DB_SECRET_ID",
    "openfga-preshared": "OPENFGA_RUNTIME_SECRET_ID",
    "redis": "REDIS_SECRET_ID",
    "dc-domain-password": "DC_DOMAIN_PASSWORD_SECRET_ID",
}

_MIN_SCHEDULE_LEAD_TIME = timedelta(minutes=5)
_UNSUPPORTED_GCP_TARGET_MSG = "Rotation target is not supported on GCP."


def _gcp_uncertain_exceptions() -> tuple[type[Exception], ...]:
    """Return retryable/ambiguous Google API exception classes."""
    names = ("DeadlineExceeded", "ServiceUnavailable", "InternalServerError", "ResourceExhausted", "Aborted")
    return tuple(getattr(api_exceptions, name) for name in names if hasattr(api_exceptions, name))


class _SecretPayload(Protocol):
    """Minimal Secret Manager payload surface carrying raw secret bytes."""

    data: bytes


class _AccessSecretResponse(Protocol):
    """Minimal Secret Manager ``access_secret_version`` response surface."""

    payload: _SecretPayload


class _SecretManagerClient(Protocol):
    """Minimal Secret Manager client surface used by ``GcpSecretRotationAdapter``."""

    def get_secret(self, *, request: dict[str, object]) -> object: ...
    def list_secret_versions(self, *, request: dict[str, object]) -> Iterable[object]: ...
    def update_secret(self, *, request: dict[str, object]) -> object: ...
    def access_secret_version(self, *, request: dict[str, object]) -> _AccessSecretResponse: ...
    def add_secret_version(self, *, request: dict[str, object]) -> object: ...


class _PubSubSubscriberClient(Protocol):
    """Minimal Pub/Sub subscriber client surface used for rotation notifications."""

    def pull(self, *, request: dict[str, object]) -> object: ...
    def acknowledge(self, *, request: dict[str, object]) -> object: ...


def _iso_from_timestamp(value: object) -> str | None:
    """Convert protobuf/datetime timestamps into ISO-8601 UTC strings."""
    result: str | None = None
    if value is not None:
        if hasattr(value, "ToDatetime"):
            result = value.ToDatetime(tzinfo=UTC).isoformat()
        elif isinstance(value, datetime):
            result = (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
        elif hasattr(value, "seconds") and value.seconds:
            result = datetime.fromtimestamp(int(value.seconds), tz=UTC).isoformat()
    return result


def _period_to_seconds(period: object) -> int | None:
    """Convert a Secret Manager ``rotation_period`` value to positive whole seconds."""
    result: int | None = None
    if isinstance(period, timedelta):
        raw = period.total_seconds()
        result = int(raw) if raw > 0 and raw.is_integer() else None
    elif isinstance(period, str) and period.endswith("s"):
        try:
            raw_int = int(period[:-1])
        except ValueError:
            raw_int = 0
        result = raw_int if raw_int > 0 else None
    elif period is not None:
        seconds = getattr(period, "seconds", None)
        result = seconds if isinstance(seconds, int) and seconds > 0 else None
    return result


def _interval_days_from_period(rotation: object) -> int | None:
    """Extract whole days from a Secret Manager ``rotation.rotation_period``.

    Handles the real Google Secret Manager SDK ``datetime.timedelta`` (where
    30 days has ``days=30, seconds=0``), protobuf ``Duration`` objects, and
    ``"<N>s"`` strings, enforcing whole-day precision.
    """
    total_seconds = _period_to_seconds(getattr(rotation, "rotation_period", None))
    if total_seconds is None or total_seconds < 86400 or total_seconds % 86400 != 0:
        return None
    return total_seconds // 86400


def _binding_for(target: SecretRotationTarget) -> str:
    """Resolve the deployment-owned Secret Manager resource ID for ``target``."""
    env_name = _TARGET_ENV_BINDINGS.get(target, "")
    if not env_name:
        raise SecretRotationAdapterError(
            "rotation_target_unsupported",
            _UNSUPPORTED_GCP_TARGET_MSG,
        )
    secret_id = os.environ.get(env_name, "").strip()
    if not secret_id:
        raise SecretRotationAdapterError(
            "rotation_binding_missing",
            "Rotation target is not bound in this deployment.",
        )
    return secret_id


def _version_id_from_name(name: str) -> str:
    """Return the trailing version number from a Secret Manager version name."""
    return name.rsplit("/versions/", 1)[-1] if "/versions/" in name else name


def _allowed_target_by_secret_id() -> dict[str, SecretRotationTarget]:
    """Return a reverse map of configured deployment secret IDs to supported targets."""
    mapping: dict[str, SecretRotationTarget] = {}
    for target in GCP_ROTATION_TARGETS:
        if GCP_TARGET_CAPABILITIES.get(target, TargetCapability("unsupported")).status != "supported":
            continue
        env_name = _TARGET_ENV_BINDINGS.get(target, "")
        secret_id = os.environ.get(env_name, "").strip() if env_name else ""
        if secret_id:
            mapping[secret_id] = target
    return mapping


class GcpSecretRotationAdapter:
    """GCP Secret Manager implementation of :class:`SecretRotationAdapter`."""

    provider = "gcp"

    def __init__(
        self,
        client: _SecretManagerClient | None = None,
        *,
        executor: Callable[[SecretRotationTarget, str], str] | None = None,
        subscriber_client: _PubSubSubscriberClient | None = None,
        sql_password_updater: Callable[[str, str], None] | None = None,
        consumer_refresher: Callable[[SecretRotationTarget, str], None] | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = client
        self._executor = executor
        self._subscriber_client = subscriber_client
        self._sql_password_updater = sql_password_updater
        self._consumer_refresher = consumer_refresher
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

    @staticmethod
    def targets() -> tuple[SecretRotationTarget, ...]:
        """Return the ordered logical targets reported for GCP deployments."""
        return GCP_ROTATION_TARGETS

    @staticmethod
    def capability_for(target: SecretRotationTarget) -> TargetCapability:
        """Return capability status and reason for one target on GCP."""
        return GCP_TARGET_CAPABILITIES.get(
            target,
            TargetCapability("not_applicable", "This secret target does not apply to GCP deployments."),
        )

    def _sm(self) -> _SecretManagerClient:
        if self._client is None:
            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def _subscriber(self) -> _PubSubSubscriberClient:
        if self._subscriber_client is None:
            self._subscriber_client = pubsub_v1.SubscriberClient()
        return self._subscriber_client

    def _supported_binding_for(self, target: SecretRotationTarget) -> str:
        capability = self.capability_for(target)
        if capability.status != "supported":
            raise SecretRotationAdapterError(
                "rotation_target_unsupported",
                capability.reason or _UNSUPPORTED_GCP_TARGET_MSG,
            )
        return _binding_for(target)

    def _read_latest_payload(self, secret_id: str) -> str:
        response = self._sm().access_secret_version(request={"name": f"{secret_id}/versions/latest"})
        return response.payload.data.decode("utf-8")

    def _publish_version(self, secret_id: str, payload: str) -> str:
        version = self._sm().add_secret_version(
            request={"parent": secret_id, "payload": {"data": payload.encode("utf-8")}}
        )
        return _version_id_from_name(str(getattr(version, "name", "")))

    def _rotate_openfga_bundle(self, secret_id: str) -> str:
        """Rotate native ``server-preshared-keys`` and ``api-token`` preserving TLS fields (core-F7, security-F3)."""
        bundle = json.loads(self._read_latest_payload(secret_id))
        if not isinstance(bundle, dict):
            raise RotationExecutorError("OpenFGA secret bundle must be a JSON object.")
        raw_server_keys = str(bundle.get("server-preshared-keys", "")).strip()
        if not raw_server_keys or not bundle.get("api-token"):
            raise RotationExecutorError("OpenFGA secret bundle is missing native server-preshared-keys or api-token.")
        existing_keys = [part.strip() for part in raw_server_keys.split(",") if part.strip()]
        keys = rotate_openfga_preshared_keys(existing_keys)
        bundle["server-preshared-keys"] = ",".join(keys)
        bundle["api-token"] = keys[0]
        return self._publish_version(secret_id, json.dumps(bundle))

    def _default_execute(self, target: SecretRotationTarget, secret_id: str) -> str:
        """Production GCP rotation executor for every supported target."""
        if target == "django":
            new_payload = rotate_django_payload(self._read_latest_payload(secret_id))
            version_id = self._publish_version(secret_id, new_payload)
        elif target == "field-encryption":
            new_payload = rotate_field_encryption_payload(self._read_latest_payload(secret_id))
            version_id = self._publish_version(secret_id, new_payload)
        elif target == "guacamole-json-auth":
            version_id = self._publish_version(secret_id, rotate_hex_key())
        elif target == "guacamole-db":
            if self._sql_password_updater is None:
                raise SecretRotationAdapterError(
                    "rotation_authority_unavailable",
                    "Guacamole database rotation requires a Cloud SQL password updater to stay in sync.",
                )
            bundle = json.loads(self._read_latest_payload(secret_id))
            if not isinstance(bundle, dict) or not bundle.get("username"):
                raise RotationExecutorError("Guacamole DB secret bundle must contain a username.")
            new_password = rotate_sql_password()
            self._sql_password_updater(str(bundle["username"]), new_password)
            bundle["password"] = new_password
            version_id = self._publish_version(secret_id, json.dumps(bundle))
        elif target == "openfga-preshared":
            version_id = self._rotate_openfga_bundle(secret_id)
            admin_secret_id = os.environ.get("OPENFGA_ADMIN_SECRET_ID", "").strip()
            if admin_secret_id and admin_secret_id != secret_id:
                self._rotate_openfga_bundle(admin_secret_id)
        else:
            raise SecretRotationAdapterError(
                "rotation_target_unsupported",
                _UNSUPPORTED_GCP_TARGET_MSG,
            )
        if self._consumer_refresher is not None:
            self._consumer_refresher(target, version_id)
        return version_id

    def _retire_openfga_bundles(self, secret_id: str) -> str | None:
        published: str | None = None
        for sid in (secret_id, os.environ.get("OPENFGA_ADMIN_SECRET_ID", "").strip()):
            if not sid:
                continue
            bundle = json.loads(self._read_latest_payload(sid))
            if not isinstance(bundle, dict):
                continue
            raw_keys = [p.strip() for p in str(bundle.get("server-preshared-keys", "")).split(",") if p.strip()]
            if len(raw_keys) <= 1:
                continue
            keys = retire_openfga_previous_keys(raw_keys)
            bundle["server-preshared-keys"] = keys[0]
            bundle["api-token"] = keys[0]
            published = self._publish_version(sid, json.dumps(bundle))
        return published

    def retire_superseded_keys(self, target: SecretRotationTarget) -> str | None:
        """Idempotently publish a clean bundle removing superseded overlap keys after adoption (core-F9)."""
        secret_id = self._supported_binding_for(target)
        result: str | None = None
        if target == "django":
            raw = self._read_latest_payload(secret_id)
            bundle = json.loads(raw)
            if isinstance(bundle, dict) and bundle.get("django_secret_key_fallbacks"):
                result = self._publish_version(secret_id, retire_django_fallbacks(raw))
        elif target == "field-encryption":
            raw = self._read_latest_payload(secret_id)
            bundle = json.loads(raw)
            if isinstance(bundle, dict) and bundle.get("field_encryption_key_fallbacks"):
                result = self._publish_version(secret_id, retire_field_encryption_fallbacks(raw))
        elif target == "openfga-preshared":
            result = self._retire_openfga_bundles(secret_id)
        return result

    @staticmethod
    def _parse_received_notification(
        received: object,
        *,
        project_id: str,
        target_by_secret: dict[str, SecretRotationTarget],
    ) -> tuple[str, str, SecretRotationTarget | None]:
        """Validate one raw Pub/Sub received message into ``(ack_id, message_id, target)``."""
        ack_id = str(getattr(received, "ack_id", ""))
        msg = getattr(received, "message", None)
        message_id = str(getattr(msg, "message_id", "") or ack_id)
        attrs = dict(getattr(msg, "attributes", {}) or {})
        try:
            note = parse_rotation_notification(
                attrs,
                expected_project=project_id,
                allowed_secret_ids=frozenset(target_by_secret),
            )
        except RotationExecutorError:
            return ack_id, message_id, None
        return ack_id, message_id, (target_by_secret[note.secret_id] if note is not None else None)

    def pull_rotation_notifications(
        self,
        *,
        max_messages: int = 10,
    ) -> list[tuple[str, str, SecretRotationTarget | None]]:
        """Pull and validate pending ``SECRET_ROTATE`` Pub/Sub messages.

        Returns ``(ack_id, message_id, target_or_none)`` tuples so callers can
        deduplicate redeliveries and acknowledge non-rotation events safely.
        """
        subscription_id = os.environ.get("SECRET_ROTATION_SUBSCRIPTION_ID", "").strip()
        project_id = (os.environ.get("GCP_PROJECT_ID") or os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip()
        target_by_secret = _allowed_target_by_secret_id()
        if not subscription_id or not project_id or not target_by_secret:
            return []
        response = self._subscriber().pull(
            request={"subscription": subscription_id, "max_messages": max_messages},
        )
        return [
            self._parse_received_notification(received, project_id=project_id, target_by_secret=target_by_secret)
            for received in (getattr(response, "received_messages", ()) or ())
        ]

    def acknowledge_notifications(self, ack_ids: list[str]) -> None:
        """Acknowledge handled Pub/Sub rotation notifications."""
        subscription_id = os.environ.get("SECRET_ROTATION_SUBSCRIPTION_ID", "").strip()
        if not subscription_id or not ack_ids:
            return
        self._subscriber().acknowledge(request={"subscription": subscription_id, "ack_ids": ack_ids})

    def _observe(
        self,
        target: SecretRotationTarget,
        secret_id: str,
        *,
        requested_version_id: str = "",
    ) -> RotationObservation:
        sm = self._sm()
        meta = sm.get_secret(request={"name": secret_id})
        rotation = getattr(meta, "rotation", None)
        interval_days = _interval_days_from_period(rotation) if rotation is not None else None
        enabled = interval_days is not None
        current_version = ""
        last_rotated_at: str | None = None
        for version in sm.list_secret_versions(request={"parent": secret_id}):
            state = getattr(version, "state", None)
            state_name = getattr(state, "name", str(state))
            if state_name in {"ENABLED", "1"}:
                current_version = _version_id_from_name(str(getattr(version, "name", "")))
                last_rotated_at = _iso_from_timestamp(getattr(version, "create_time", None))
                break
        return RotationObservation(
            target=target,
            rotation_enabled=enabled,
            interval_days=interval_days,
            last_rotated_at=last_rotated_at,
            current_version_id=current_version,
            pending_version_id=(
                requested_version_id if requested_version_id and requested_version_id != current_version else ""
            ),
            requested_version_id=requested_version_id,
        )

    def observe(self, target: SecretRotationTarget) -> RotationObservation:
        """Read current Secret Manager rotation metadata without accessing payloads."""
        secret_id = self._supported_binding_for(target)
        try:
            return self._observe(target, secret_id)
        except SecretRotationAdapterError:
            raise
        except Exception:  # noqa: BLE001  # never leak raw Google paths or diagnostics
            raise SecretRotationAdapterError(
                "rotation_provider_error",
                "Could not read the GCP secret rotation state.",
            ) from None

    def _build_rotation_payload(
        self, secret_id: str, interval: RotationInterval
    ) -> tuple[dict[str, object], list[str]]:
        if interval == NEVER:
            return {"name": secret_id}, ["rotation"]
        days = int(interval)
        if days < 1:
            raise SecretRotationAdapterError(
                "invalid_interval",
                "GCP Secret Manager rotation period must be at least 1 day (3600s minimum).",
            )
        next_rotation = self._now_fn() + max(_MIN_SCHEDULE_LEAD_TIME, timedelta(days=days))
        secret_payload: dict[str, object] = {
            "name": secret_id,
            "rotation": {
                "rotation_period": {"seconds": days * 86400},
                "next_rotation_time": next_rotation,
            },
        }
        return secret_payload, ["rotation"]

    def update_schedule(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Set or clear the Secret Manager rotation schedule and verify readback."""
        secret_id = self._supported_binding_for(target)
        secret_payload, paths = self._build_rotation_payload(secret_id, interval)
        sm = self._sm()
        uncertain_types = _gcp_uncertain_exceptions()
        try:
            sm.update_secret(request={"secret": secret_payload, "update_mask": {"paths": paths}})
        except uncertain_types:
            raise RotationOutcomeUncertainError(
                "GCP schedule update outcome is uncertain; verify provider state before retrying."
            ) from None
        except Exception:  # noqa: BLE001  # suppress raw provider text
            raise SecretRotationAdapterError(
                "rotation_provider_error",
                "Could not update the GCP secret rotation schedule.",
            ) from None
        try:
            obs = self._observe(target, secret_id)
        except Exception:  # noqa: BLE001  # mutation succeeded; observation failed
            raise RotationOutcomeUncertainError(
                "Schedule change was submitted, but observing the updated GCP secret failed."
            ) from None
        if interval == NEVER and obs.rotation_enabled:
            raise SecretRotationAdapterError(
                "schedule_not_preserved",
                "Automatic rotation remained enabled after setting 'never'.",
            )
        if interval != NEVER and (not obs.rotation_enabled or obs.interval_days != int(interval)):
            raise SecretRotationAdapterError(
                "schedule_not_preserved",
                "The observed GCP rotation schedule did not match the requested interval.",
            )
        return obs

    def rotate_now(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Execute an immediate GCP secret rotation while preserving ``interval``."""
        secret_id = self._supported_binding_for(target)
        runner = self._executor if self._executor is not None else self._default_execute
        try:
            requested_version = runner(target, secret_id)
        except SecretRotationAdapterError:
            raise
        except RotationExecutorError as exc:
            raise SecretRotationAdapterError("rotation_executor_error", str(exc)) from None
        except _gcp_uncertain_exceptions():
            raise RotationOutcomeUncertainError(
                "Immediate GCP rotation outcome is uncertain; verify provider state before retrying."
            ) from None
        except Exception:  # noqa: BLE001  # suppress raw provider text
            raise SecretRotationAdapterError(
                "rotation_provider_error",
                "Could not start an immediate GCP secret rotation.",
            ) from None
        try:
            obs = self._observe(target, secret_id, requested_version_id=requested_version)
        except Exception:  # noqa: BLE001  # mutation succeeded; observation failed
            raise RotationOutcomeUncertainError(
                "Immediate rotation was submitted, but observing the GCP secret state failed.",
                requested_version_id=requested_version,
            ) from None
        if interval == NEVER and obs.rotation_enabled:
            raise SecretRotationAdapterError(
                "schedule_not_preserved",
                "Immediate rotation unexpectedly enabled an automatic GCP schedule.",
            )
        return obs
