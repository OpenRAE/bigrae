"""Select the one range backend that realizes an operation, and define what it provides.

This module is the composition root of the native range lifecycle: it alone maps
a persisted ``range_backend`` slug to its implementation. Each factory imports its
provider package when it runs, so an operation loads only its own provider.
``shared.contracts.range_instantiation_policy.RANGE_BACKENDS`` remains the
registration and purpose policy (ADR-039-R7); this mapping is dispatch, not
authorization.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

from realization.range.contract import require_live_fire_binding

if TYPE_CHECKING:
    from shared.contracts.raes.operation_input import RaesOperationInput

    from db import RaesOperationRun
    from db.operation_input import ActivationRun
    from realization.plan import RaesPlan
    from runtime_plugin.execution import GuestPluginPlans

#: Prepare the effective plan and refuse native cloud work the backend cannot realize.
PrepareCloudPlan = Callable[..., "tuple[RaesPlan, Any]"]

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

    def activate(self, request_id: str, run: ActivationRun) -> ActivatedRange:
        """Activate a warm claim for its claimant."""


def refuse_worker_targets(operation_input: RaesOperationInput) -> None:
    """Refuse worker host observation on a backend that cannot observe its hosts."""
    if operation_input.management_targets:
        raise ValueError(_WORKER_OBSERVATION_UNSUPPORTED)


@dataclass
class UnsupportedRangeBackend:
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

    def activate(self, request_id: str, run: ActivationRun) -> ActivatedRange:
        """Refuse with the binding's own denial code."""
        refuse_unimplemented(run.input.raes_input)


def refuse_unimplemented(operation_input: RaesOperationInput) -> NoReturn:
    """Raise the binding denial for an operation that this backend does not implement."""
    require_live_fire_binding(operation_input, frozenset())
    raise AssertionError("an unimplemented range backend was admitted")


def _gce() -> RangeBackend:
    """Return a GCE range-cell backend."""
    from realization.gcp.range_backend import GceRangeBackend

    return GceRangeBackend()


def _ec2() -> RangeBackend:
    """Return a native EC2 backend that refuses GCP native cloud work during preparation."""
    from realization.ec2.range_backend import Ec2RangeBackend
    from realization.gcp.cloud_projects import prepare_cloud_plan

    return Ec2RangeBackend(prepare=prepare_cloud_plan)


def _unsupported() -> RangeBackend:
    """Return the refusal for a binding without an implementation."""
    from realization.gcp.cloud_projects import prepare_cloud_plan

    return UnsupportedRangeBackend(prepare=prepare_cloud_plan)


_BACKENDS: Mapping[str, Callable[[], RangeBackend]] = {"ec2": _ec2, "gce": _gce}


def select_range_backend(operation_input: RaesOperationInput) -> RangeBackend:
    """Return a new backend for one operation, selected from its immutable input."""
    return _BACKENDS.get(operation_input.range_backend or "", _unsupported)()
