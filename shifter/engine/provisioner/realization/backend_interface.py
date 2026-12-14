"""The range backend interface and the live-fire binding checks that every backend applies.

Backends import this module; the composition root in ``realization.range.backend``
selects among them. It names no provider.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from shared.contracts.raes.operation_input import RaesOperationInput
from shared.contracts.range_instantiation_policy import (
    POLICY_DENIAL_CODE,
    PREREQUISITE_DENIAL_CODE,
    InstantiationPurpose,
    evaluate_range_backend_admission,
)

from cloud.exceptions import CloudError
from realization.plan import RaesPlan

if TYPE_CHECKING:
    from db import RaesOperationRun
    from db.operation_input import ActivationRun
    from runtime_plugin.execution import GuestPluginPlans

_NOT_IMPLEMENTED = "RAES range backend does not implement this operation"


def _binding_error(message: str, code: str) -> CloudError:
    """Return an authored lifecycle failure with a stable classification."""
    error = CloudError(message)
    error.code = code
    return error


def require_live_fire_binding(operation_input: RaesOperationInput, implemented: frozenset[str]) -> str:
    """Validate the projected ownership/purpose pair against the backends that implement the operation.

    The binding, then the purpose, then the registered admission, then the
    implementation set: each failure keeps its closed denial code.
    """
    backend = _admitted_live_fire_backend(operation_input)
    if backend not in implemented:
        raise _binding_error(_NOT_IMPLEMENTED, PREREQUISITE_DENIAL_CODE)
    return backend


def refuse_unimplemented(operation_input: RaesOperationInput) -> NoReturn:
    """Raise the binding denial for an operation that the selected backend does not implement."""
    _admitted_live_fire_backend(operation_input)
    raise _binding_error(_NOT_IMPLEMENTED, PREREQUISITE_DENIAL_CODE)


def _admitted_live_fire_backend(operation_input: RaesOperationInput) -> str:
    """Return the registered backend of a live-fire binding, or raise its closed denial."""
    raw_backend = operation_input.range_backend
    if not raw_backend:
        raise _binding_error("RAES range ownership binding is missing", PREREQUISITE_DENIAL_CODE)
    try:
        purpose = InstantiationPurpose(operation_input.instantiation_purpose)
    except (TypeError, ValueError):
        raise _binding_error(
            "RAES range instantiation purpose is missing or invalid",
            PREREQUISITE_DENIAL_CODE,
        ) from None
    if purpose is not InstantiationPurpose.LIVE_FIRE:
        raise _binding_error("Normal RAES ranges require the live_fire instantiation purpose", POLICY_DENIAL_CODE)
    admission = evaluate_range_backend_admission(raw_backend, purpose)
    if not admission.admitted:
        raise _binding_error(admission.reason, admission.code)
    return admission.backend


#: Prepare the effective plan and refuse native cloud work the backend cannot realize.
PrepareCloudPlan = Callable[..., tuple[RaesPlan, Any]]

_WORKER_OBSERVATION_UNSUPPORTED = "Worker host observation backend is unsupported"


@dataclass(frozen=True)
class ProvisionedRange:
    """A backend's verified apply result and the provider evidence for its completion."""

    result: dict[str, Any]
    worker_observations: dict[str, object] = field(default_factory=dict)
    #: Reads registered cloud projects back for completion; ``None`` when the range has none.
    cloud_completion: Callable[[object], list[dict[str, Any]] | None] | None = None


class ActivatedRange(Protocol):
    """The realized outcome of a warm activation."""

    members: list[dict[str, Any]]
    completion: dict[str, Any]
    vpn_access: dict[str, Any] | None


class RangeBackend(Protocol):
    """One backend's lifecycle effects for a single operation generation."""

    def admit_provision(self, operation_input: RaesOperationInput) -> None:
        """Refuse a provision input this backend cannot realize, before any effect."""

    def provision(
        self, run: RaesOperationRun, effective_run: RaesOperationRun, plugin_plans: GuestPluginPlans | None
    ) -> ProvisionedRange:
        """Realize and verify the effective plan."""

    def compensate_failed_provision(self, run: RaesOperationRun, *, prepared: bool) -> None:
        """Release what a failed provision holds, only where absence is proven."""

    def destroy(self, run: RaesOperationRun, effective_run: RaesOperationRun) -> dict[str, Any]:
        """Remove every owned resource and return the independent cleanup inventory."""

    def activate(self, run: ActivationRun) -> ActivatedRange:
        """Activate a warm claim for its claimant."""


def refuse_worker_targets(operation_input: RaesOperationInput) -> None:
    """Refuse worker host observation on a backend that cannot observe its hosts."""
    if operation_input.management_targets:
        raise ValueError(_WORKER_OBSERVATION_UNSUPPORTED)


@dataclass
class UnsupportedRangeBackend(RangeBackend):
    """A missing or unregistered binding: prepare as before, then refuse before any effect."""

    prepare: PrepareCloudPlan

    def admit_provision(self, operation_input: RaesOperationInput) -> None:
        """Refuse worker targets, as for every backend without host observation."""
        refuse_worker_targets(operation_input)

    def provision(
        self, run: RaesOperationRun, effective_run: RaesOperationRun, plugin_plans: GuestPluginPlans | None
    ) -> ProvisionedRange:
        """Refuse after native cloud preparation, with the binding's own denial code."""
        self.prepare(run, effective_run)
        refuse_unimplemented(effective_run.input)

    def compensate_failed_provision(self, run: RaesOperationRun, *, prepared: bool) -> None:
        """A refused provision holds no allocation or profile to release."""

    def destroy(self, run: RaesOperationRun, effective_run: RaesOperationRun) -> dict[str, Any]:
        """Refuse after cleanup-compatible preparation, with the binding's own denial code."""
        self.prepare(run, effective_run, cleanup_only=True)
        refuse_unimplemented(effective_run.input)

    def activate(self, run: ActivationRun) -> ActivatedRange:
        """Refuse with the binding's own denial code."""
        refuse_unimplemented(run.input.raes_input)
