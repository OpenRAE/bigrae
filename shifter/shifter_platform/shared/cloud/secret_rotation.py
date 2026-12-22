"""Provider-neutral portal secret rotation adapter and AWS implementation (#3032).

Keeps all cloud SDK calls inside this boundary. Callers pass only a logical
``SecretRotationTarget`` and validated interval (``1..365`` or ``"never"``);
deployment configuration supplies the resource ARNs and rotation Lambda ARNs.
No secret value is ever read, logged, or returned.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import boto3
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError

from shared.contracts.secret_rotation import NEVER, RotationInterval, SecretRotationTarget

_TARGET_ENV_BINDINGS: dict[SecretRotationTarget, tuple[str, str]] = {
    "database": ("DB_MASTER_SECRET_ARN", ""),
    "cognito": ("COGNITO_CLIENT_SECRET_ARN", "COGNITO_ROTATION_LAMBDA_ARN"),
    "django": ("DJANGO_SECRET_ARN", "PLATFORM_SECRET_ROTATION_LAMBDA_ARN"),
    "dc-domain-password": ("DC_DOMAIN_PASSWORD_SECRET_ARN", "DC_DOMAIN_PASSWORD_ROTATION_LAMBDA_ARN"),
}


class SecretRotationAdapterError(RuntimeError):
    """A classified, safe rotation adapter error without provider/secret detail."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_AMBIGUOUS_CLIENT_ERROR_CODES = frozenset(
    {
        "InternalServiceError",
        "RequestTimeout",
        "ServiceUnavailable",
        "Throttling",
        "ThrottlingException",
        "TooManyRequestsException",
    }
)


def _is_ambiguous_client_error(exc: ClientError) -> bool:
    """Return True when a provider error code leaves mutation outcome uncertain."""
    code = str((exc.response.get("Error") or {}).get("Code") or "")
    return code in _AMBIGUOUS_CLIENT_ERROR_CODES


class RotationOutcomeUncertainError(SecretRotationAdapterError):
    """The provider accepted a mutation, but post-mutation verification failed."""

    def __init__(
        self,
        message: str = "Provider accepted the request, but verification timed out.",
        *,
        requested_version_id: str = "",
    ) -> None:
        super().__init__("rotation_outcome_uncertain", message)
        self.requested_version_id = requested_version_id


@dataclass(frozen=True)
class RotationObservation:
    """Provider-neutral metadata describing a target's current rotation state."""

    target: SecretRotationTarget
    rotation_enabled: bool | None
    interval_days: int | None
    last_rotated_at: str | None
    current_version_id: str = ""
    pending_version_id: str = ""
    requested_version_id: str = ""


class SecretRotationAdapter(Protocol):
    """Provider-neutral interface for controlling portal secret rotation."""

    def observe(self, target: SecretRotationTarget) -> RotationObservation:
        """Read current rotation state and version promotion status for one target."""

    def update_schedule(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Apply the requested rotation interval (days or ``"never"``)."""

    def rotate_now(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Start an immediate rotation while preserving the configured schedule."""


def _binding_for(target: SecretRotationTarget) -> tuple[str, str]:
    """Resolve deployment-owned secret and Lambda bindings for one target."""
    secret_env, lambda_env = _TARGET_ENV_BINDINGS[target]
    secret_arn = os.environ.get(secret_env, "").strip()
    if not secret_arn:
        raise SecretRotationAdapterError(
            "rotation_binding_missing",
            "Rotation target is not bound in this deployment.",
        )
    lambda_arn = os.environ.get(lambda_env, "").strip() if lambda_env else ""
    return secret_arn, lambda_arn


class AwsSecretRotationAdapter:
    """AWS Secrets Manager implementation of :class:`SecretRotationAdapter`."""

    def __init__(self, client: BaseClient | None = None, rds_client: BaseClient | None = None) -> None:
        self._client = client
        self._rds_client = rds_client

    def _sm(self) -> BaseClient:
        if self._client is None:
            region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
            self._client = (
                boto3.client("secretsmanager", region_name=region) if region else boto3.client("secretsmanager")
            )
        return self._client

    def _rds(self) -> BaseClient:
        if self._rds_client is None:
            region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
            self._rds_client = boto3.client("rds", region_name=region) if region else boto3.client("rds")
        return self._rds_client

    def _check_rds_pending_modifications(self) -> None:
        """Refuse immediate RDS rotation if unrelated database modifications are pending."""
        db_id = os.environ.get("DB_INSTANCE_IDENTIFIER", "").strip()
        if not db_id:
            return
        response = self._rds().describe_db_instances(DBInstanceIdentifier=db_id)
        instances = response.get("DBInstances") or []
        if instances and instances[0].get("PendingModifiedValues"):
            raise SecretRotationAdapterError(
                "rds_pending_modifications",
                "Database has pending modifications; resolve them before forcing immediate rotation.",
            )

    def _observe(
        self,
        target: SecretRotationTarget,
        secret_arn: str,
        *,
        requested_version_id: str = "",
    ) -> RotationObservation:
        meta = self._sm().describe_secret(SecretId=secret_arn)
        rules = meta.get("RotationRules") or {}
        last_rotated = meta.get("LastRotatedDate")
        versions: dict[str, list[str]] = meta.get("VersionIdsToStages") or {}
        current_version = next((vid for vid, stages in versions.items() if "AWSCURRENT" in stages), "")
        pending_version = requested_version_id or next(
            (vid for vid, stages in versions.items() if "AWSPENDING" in stages),
            "",
        )
        if pending_version and pending_version == current_version:
            pending_version = ""
        return RotationObservation(
            target=target,
            rotation_enabled=bool(meta.get("RotationEnabled", False)),
            interval_days=rules.get("AutomaticallyAfterDays"),
            last_rotated_at=last_rotated.isoformat() if hasattr(last_rotated, "isoformat") else None,
            current_version_id=current_version,
            pending_version_id=pending_version,
            requested_version_id=requested_version_id,
        )

    def observe(self, target: SecretRotationTarget) -> RotationObservation:
        """Read current AWS rotation state and version stages for one target."""
        secret_arn, _ = _binding_for(target)
        try:
            return self._observe(target, secret_arn)
        except (ClientError, BotoCoreError):
            raise SecretRotationAdapterError(
                "rotation_provider_error",
                "Could not read the secret rotation state.",
            ) from None

    def update_schedule(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Apply and verify the requested rotation interval in Secrets Manager."""
        secret_arn, lambda_arn = _binding_for(target)
        sm = self._sm()
        try:
            if interval == NEVER:
                sm.cancel_rotate_secret(SecretId=secret_arn)
            else:
                request: dict[str, object] = {
                    "SecretId": secret_arn,
                    "RotateImmediately": False,
                    "RotationRules": {"AutomaticallyAfterDays": int(interval)},
                }
                if lambda_arn:
                    request["RotationLambdaARN"] = lambda_arn
                sm.rotate_secret(**request)
        except BotoCoreError:
            raise RotationOutcomeUncertainError(
                "Schedule change request timed out; verify provider state before retrying."
            ) from None
        except ClientError as exc:
            if _is_ambiguous_client_error(exc):
                raise RotationOutcomeUncertainError(
                    "Schedule change outcome is uncertain; verify provider state before retrying."
                ) from None
            raise SecretRotationAdapterError(
                "rotation_provider_error",
                "Could not update the secret rotation schedule.",
            ) from None
        try:
            obs = self._observe(target, secret_arn)
        except (ClientError, BotoCoreError):
            raise RotationOutcomeUncertainError(
                "Schedule change was submitted, but observing the updated schedule failed."
            ) from None
        if interval == NEVER and obs.rotation_enabled:
            raise SecretRotationAdapterError(
                "schedule_not_preserved",
                "Automatic rotation remained enabled after setting 'never'.",
            )
        if interval != NEVER and (not obs.rotation_enabled or obs.interval_days != int(interval)):
            raise SecretRotationAdapterError(
                "schedule_not_preserved",
                "The observed rotation schedule did not match the requested interval.",
            )
        return obs

    @staticmethod
    def _build_rotate_request(secret_arn: str, lambda_arn: str, interval: RotationInterval) -> dict[str, object]:
        request: dict[str, object] = {
            "SecretId": secret_arn,
            "RotateImmediately": True,
        }
        if lambda_arn:
            request["RotationLambdaARN"] = lambda_arn
        if interval != NEVER:
            request["RotationRules"] = {"AutomaticallyAfterDays": int(interval)}
        return request

    def _restore_never_after_rotate(
        self, sm: BaseClient, target: SecretRotationTarget, secret_arn: str, obs: RotationObservation
    ) -> RotationObservation:
        if obs.pending_version_id:
            return obs
        try:
            sm.cancel_rotate_secret(SecretId=secret_arn)
            obs = self._observe(target, secret_arn, requested_version_id=obs.requested_version_id)
        except (ClientError, BotoCoreError):
            raise SecretRotationAdapterError(
                "schedule_not_preserved",
                "Immediate rotation re-enabled automatic rotation and restoring 'never' failed.",
            ) from None
        if obs.rotation_enabled:
            raise SecretRotationAdapterError(
                "schedule_not_preserved",
                "Immediate rotation re-enabled automatic rotation unexpectedly.",
            )
        return obs

    @staticmethod
    def _detect_fast_rds_promotion(
        target: SecretRotationTarget, before_current_version: str, obs: RotationObservation
    ) -> RotationObservation:
        if (
            target == "database"
            and not obs.requested_version_id
            and obs.current_version_id
            and obs.current_version_id != before_current_version
        ):
            return RotationObservation(
                target=obs.target,
                rotation_enabled=obs.rotation_enabled,
                interval_days=obs.interval_days,
                last_rotated_at=obs.last_rotated_at,
                current_version_id=obs.current_version_id,
                pending_version_id=obs.pending_version_id,
                requested_version_id=obs.current_version_id,
            )
        return obs

    def rotate_now(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Start an immediate rotation while preserving the configured schedule."""
        secret_arn, lambda_arn = _binding_for(target)
        sm = self._sm()
        try:
            before_current_version = ""
            if target == "database":
                self._check_rds_pending_modifications()
                before_current_version = self._observe(target, secret_arn).current_version_id
            result = sm.rotate_secret(**self._build_rotate_request(secret_arn, lambda_arn, interval)) or {}
        except SecretRotationAdapterError:
            raise
        except BotoCoreError:
            raise RotationOutcomeUncertainError(
                "Immediate rotation request timed out; verify provider state before retrying."
            ) from None
        except ClientError as exc:
            if _is_ambiguous_client_error(exc):
                raise RotationOutcomeUncertainError(
                    "Immediate rotation outcome is uncertain; verify provider state before retrying."
                ) from None
            raise SecretRotationAdapterError(
                "rotation_provider_error",
                "Could not start an immediate secret rotation.",
            ) from None
        requested_version = str(result.get("VersionId") or "")
        try:
            obs = self._observe(target, secret_arn, requested_version_id=requested_version)
        except (ClientError, BotoCoreError):
            raise RotationOutcomeUncertainError(
                "Immediate rotation was submitted, but observing the secret state failed.",
                requested_version_id=requested_version,
            ) from None
        obs = self._detect_fast_rds_promotion(target, before_current_version, obs)
        if interval == NEVER and obs.rotation_enabled:
            return self._restore_never_after_rotate(sm, target, secret_arn, obs)
        return obs
