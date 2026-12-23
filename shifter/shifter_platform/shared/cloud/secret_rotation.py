"""Provider-neutral portal secret rotation adapter protocol and errors (#3032, #3066).

Concrete provider adapters live symmetrically in
:mod:`shared.cloud.aws.secret_rotation` and
:mod:`shared.cloud.gcp.secret_rotation` (ADR-005-R1). ``AwsSecretRotationAdapter``
is re-exported lazily here for compatibility without loading ``boto3``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from shared.contracts.secret_rotation import RotationInterval, SecretRotationTarget, TargetCapability

if TYPE_CHECKING:
    from shared.cloud.aws.secret_rotation import AwsSecretRotationAdapter as AwsSecretRotationAdapter

__all__ = [
    "AwsSecretRotationAdapter",
    "RotationObservation",
    "RotationOutcomeUncertainError",
    "SecretRotationAdapter",
    "SecretRotationAdapterError",
]


class SecretRotationAdapterError(RuntimeError):
    """A classified, safe rotation adapter error without provider/secret detail."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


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

    def targets(self) -> tuple[SecretRotationTarget, ...]:
        """Return the ordered logical targets managed by this backend."""

    def capability_for(self, target: SecretRotationTarget) -> TargetCapability:
        """Return whether ``target`` is supported, unsupported, or not applicable."""

    def observe(self, target: SecretRotationTarget) -> RotationObservation:
        """Read current rotation state and version promotion status for one target."""

    def update_schedule(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Apply the requested rotation interval (days or ``"never"``)."""

    def rotate_now(self, target: SecretRotationTarget, interval: RotationInterval) -> RotationObservation:
        """Start an immediate rotation while preserving the configured schedule."""


def __getattr__(name: str) -> type[AwsSecretRotationAdapter]:
    if name == "AwsSecretRotationAdapter":
        from shared.cloud.aws.secret_rotation import AwsSecretRotationAdapter  # noqa: PLC0415

        return AwsSecretRotationAdapter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
