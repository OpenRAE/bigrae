"""The native EC2 backend of the RAES range lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from realization.errors import RaesRealizationError
from realization.range.backend import PrepareCloudPlan, ProvisionedRange, RangeBackend, refuse_worker_targets
from realization.range.contract import refuse_unimplemented

if TYPE_CHECKING:
    from shared.contracts.raes.operation_input import RaesOperationInput

    from db import RaesOperationRun
    from db.operation_input import ActivationRun
    from realization.range.backend import ActivatedRange
    from runtime_plugin.execution import GuestPluginPlans


@dataclass(frozen=True)
class Ec2RangeBackend(RangeBackend):
    """EC2 effects for one operation; ``prepare`` refuses native cloud work before them."""

    prepare: PrepareCloudPlan

    def admit_provision(self, operation_input: RaesOperationInput) -> None:
        """EC2 has no worker host observation; refuse worker targets before effects."""
        refuse_worker_targets(operation_input)

    def provision(
        self, run: RaesOperationRun, effective_run: RaesOperationRun, plugin_plans: GuestPluginPlans | None
    ) -> ProvisionedRange:
        """Provision the native EC2 range; its runtime releases its own failed reservation."""
        from realization.ec2.runtime import provision_ec2_run

        self.prepare(run, effective_run)
        if effective_run.input.remote_access is not None:
            # The EC2 shared pool is #2481; never launch without it silently.
            raise RaesRealizationError("OpenVPN access is not realized by the EC2 range backend")
        return ProvisionedRange(result=provision_ec2_run(effective_run, plugin_plans))

    def compensate_failed_provision(self, run: RaesOperationRun, *, prepared: bool) -> None:
        """``provision_ec2_run`` already released any reservation it could prove absent."""

    def destroy(self, run: RaesOperationRun, effective_run: RaesOperationRun) -> dict[str, Any]:
        """Remove the original generation's EC2 resources and return their inventory."""
        from realization.ec2.runtime import destroy_ec2_run

        self.prepare(run, effective_run, cleanup_only=True)
        return destroy_ec2_run(effective_run)

    def activate(self, run: ActivationRun) -> ActivatedRange:
        """EC2 has no warm activation; refuse with the binding's denial code."""
        refuse_unimplemented(run.input.raes_input)
