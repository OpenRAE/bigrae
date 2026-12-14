"""The GCE range-cell backend of the native RAES range lifecycle (ADR-031, ADR-043).

Placement, subnet allocation, registered projects, OpenVPN, apply, destroy,
inventory, activation, and worker observation for one operation generation.
Lifecycle reporting stays with ``realization.range.ops``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from uuid import UUID

from shared.contracts.gcp_range_projects import GcpProjectState

from components.network.subnet_allocation import _release_subnet_allocations_best_effort
from config import GCERangeCellConfig, load_gce_range_cell_config
from gcp.range_cell import resolve_range_cell_placement
from realization.backend_interface import ProvisionedRange, RangeBackend, require_live_fire_binding
from realization.gcp.activation.activate import activate_raes_range_cell
from realization.gcp.activation.gce_ops import default_activation_ops
from realization.gcp.apply import (
    RaesGceApplyOptions,
    RaesGceDestroyOptions,
    apply_raes_range_cell,
    destroy_raes_range_cell,
)
from realization.gcp.cloud_projects import (
    cloud_completion,
    prepare_cloud_plan,
    realize_cloud_projects,
    restore_cloud_projects,
)
from realization.gcp.image import registry_image_resolver
from realization.gcp.inventory import VERIFIED_ABSENT, inventory_raes_range_cell
from realization.gcp.network_allocation import (
    GceNetworkAllocation,
    allocated_networks_for_destroy,
    allocated_networks_for_provision,
)
from realization.gcp.openvpn import (
    cleanup_failed_provision_openvpn,
    cleanup_raes_openvpn,
    prepare_raes_openvpn,
    vpn_access_names,
)
from realization.gcp.worker_observation import worker_observations_fragment
from realization.plan import parse_plan

if TYPE_CHECKING:
    from shared.contracts.raes.operation_input import RaesOperationInput

    from db import RaesOperationRun
    from db.operation_input import ActivationRun
    from realization.gcp.activation.activate import ActivationResult
    from realization.plan import RaesPlan
    from runtime_plugin.execution import GuestPluginPlans

logger = logging.getLogger(__name__)

_GCE_BACKENDS = frozenset({"gce"})


def require_gce_live_fire_binding(operation_input: RaesOperationInput) -> str:
    """Validate that a normal live-fire RAES range is bound to the GCE backend."""
    return require_live_fire_binding(operation_input, _GCE_BACKENDS)


def _config_for_range_placement(request_id: str, config: GCERangeCellConfig) -> GCERangeCellConfig:
    """Bind ``config`` to this range's realized zone before any plan/cloud work.

    The RAES lifecycle boundary is the symmetric counterpart of the legacy
    ``gcp.range_cell.backend`` binding: it reads the zone chosen at range creation and
    stored on the row, so provision and destroy target the exact same zone and
    teardown never recomputes against a pool that may have changed. An empty stored
    zone returns the config unchanged, preserving single-region behaviour.
    """
    return resolve_range_cell_placement(request_id, config)


def _placed_config(request_id: str, operation_input: RaesOperationInput) -> GCERangeCellConfig:
    """Load the bound backend's configuration at the range's stored placement."""
    backend = require_gce_live_fire_binding(operation_input)
    return _config_for_range_placement(request_id, load_gce_range_cell_config(backend=backend))


def _apply_guest_callbacks(options: RaesGceApplyOptions, plugins: GuestPluginPlans | None) -> RaesGceApplyOptions:
    """Bind only the admitted adapter callback to the existing guest driver."""
    return replace(options, runtime_plugin=plugins.execute if plugins is not None else None)


def _destroy_options(
    config: GCERangeCellConfig, network_allocation: GceNetworkAllocation, operation_input: RaesOperationInput
) -> RaesGceDestroyOptions:
    """Return the reconstructive destroy options shared by teardown and its inventory."""
    return RaesGceDestroyOptions(
        config=config,
        allocated_network_cidrs=network_allocation.network_cidrs or None,
        reconstruct_without_allocation=network_allocation.required and not network_allocation.network_cidrs,
        remote_access=vpn_access_names(operation_input.remote_access),
    )


def _raes_cleanup_inventory(
    request_id: str, range_id: int, raes_plan: RaesPlan, options: RaesGceDestroyOptions
) -> dict[str, Any]:
    """Inventory owned resources after a successful destroy; never fail the terminal report.

    A failed inventory yields ``INCOMPLETE`` (unknown, never an empty success), so
    the destroy still terminalizes but no consumer treats it as verified cleanup.
    """
    try:
        return inventory_raes_range_cell(request_id, range_id, raes_plan, options)
    except Exception:
        logger.exception("RAES cleanup inventory failed for request_id=%s", request_id)
        return {"outcome": "INCOMPLETE", "residual_categories": [], "scope": {}}


@dataclass
class GceRangeBackend(RangeBackend):
    """GCE effects for one operation; provision state stays here for its compensation."""

    _network_allocation: GceNetworkAllocation | None = None
    _raes_plan: RaesPlan | None = None
    _config: GCERangeCellConfig | None = None
    _pre_mutation_release_attempted: bool = False

    def admit_provision(self, operation_input: RaesOperationInput) -> None:
        """GCE observes admitted worker hosts; nothing to refuse before effects."""

    def provision(
        self, run: RaesOperationRun, effective_run: RaesOperationRun, plugin_plans: GuestPluginPlans | None
    ) -> ProvisionedRange:
        """Realize the effective plan into a GCE range cell, after projects and guest preflight."""
        request_id, generation, range_id = run.request_id, run.operation_id, run.input.legacy_range_id
        operation_input = effective_run.input
        raes_plan, cloud = prepare_cloud_plan(run, effective_run)
        self._raes_plan = raes_plan
        config = _placed_config(request_id, operation_input)
        self._config = config
        cloud_observed: dict[str, GcpProjectState] = {}

        def realize_cloud_before_guests() -> None:
            """Run admitted cloud work only after the guest driver's complete preflight."""
            cloud_observed.update(realize_cloud_projects(cloud, config))

        network_allocation = allocated_networks_for_provision(request_id, generation, raes_plan, config)
        self._network_allocation = network_allocation
        openvpn = prepare_raes_openvpn(run.request_id, range_id, raes_plan, operation_input.remote_access)

        def release_pre_mutation_allocation() -> None:
            """Release this generation's reservation before provider mutation."""
            self._pre_mutation_release_attempted = True
            _release_subnet_allocations_best_effort(request_id, operation_id=generation)

        apply_result = apply_raes_range_cell(
            request_id,
            range_id,
            raes_plan,
            registry_image_resolver(operation_input),
            options=_apply_guest_callbacks(
                RaesGceApplyOptions(
                    config=config,
                    cloud_service_accounts=cloud.attachments if cloud is not None else None,
                    before_provider_mutation=realize_cloud_before_guests if cloud is not None else None,
                    egress_mode=operation_input.egress_mode,
                    allocated_network_cidrs=network_allocation.require_available(),
                    on_pre_mutation_failure=(
                        release_pre_mutation_allocation if network_allocation.network_cidrs else None
                    ),
                    openvpn=openvpn,
                ),
                plugin_plans,
            ),
            delivery_bindings=operation_input.binding_transport(),
            access_bindings=operation_input.access_binding_transport(),
        )
        return ProvisionedRange(
            result=apply_result,
            worker_observations=worker_observations_fragment(apply_result, operation_input.management_targets),
            cloud_completion=(
                (lambda instances: cloud_completion(cloud, cloud_observed, config, instances))
                if cloud is not None
                else None
            ),
        )

    def compensate_failed_provision(self, run: RaesOperationRun, *, prepared: bool) -> None:
        """Release failed addressing only after absence is proven, then the generation's profile."""
        self._release_failed_provision_allocation(run)
        if prepared:
            cleanup_failed_provision_openvpn(run.request_id, run.input.legacy_range_id, run.input.remote_access)

    def _release_failed_provision_allocation(self, run: RaesOperationRun) -> None:
        """Release failed GCE addressing only after proving original resources absent."""
        network_allocation, raes_plan, config = self._network_allocation, self._raes_plan, self._config
        if (
            network_allocation is not None
            and network_allocation.network_cidrs
            and raes_plan is not None
            and config is not None
            and not self._pre_mutation_release_attempted
        ):
            cleanup_inventory = _raes_cleanup_inventory(
                run.request_id,
                run.input.legacy_range_id,
                raes_plan,
                _destroy_options(config, network_allocation, run.input),
            )
            if cleanup_inventory.get("outcome") == VERIFIED_ABSENT:
                _release_subnet_allocations_best_effort(run.request_id, operation_id=run.operation_id)

    def destroy(self, run: RaesOperationRun, effective_run: RaesOperationRun) -> dict[str, Any]:
        """Tear down every owned GCE resource, then prove absence before any release.

        Verified cleanup requires the independent inventory, not the delete loop
        completing (#2086, ADR-063-R4/R5). The reservation remains held until
        absence is proven, so another range cannot reuse an occupied CIDR.
        """
        request_id, generation = run.request_id, run.operation_id
        operation_input = effective_run.input
        range_id = run.input.legacy_range_id
        raes_plan, cloud = prepare_cloud_plan(run, effective_run, cleanup_only=True)
        config = _placed_config(request_id, operation_input)
        network_allocation = allocated_networks_for_destroy(request_id, generation, raes_plan, config)
        destroy_options = _destroy_options(config, network_allocation, operation_input)
        destroy_raes_range_cell(request_id, range_id, raes_plan, destroy_options)
        # The gateway is gone; delete the generation's OpenVPN credentials (#2030).
        cleanup_raes_openvpn(run.request_id, range_id, operation_input.remote_access)
        cleanup_inventory = _raes_cleanup_inventory(request_id, range_id, raes_plan, destroy_options)
        cleanup_inventory = restore_cloud_projects(cloud, cleanup_inventory)
        if network_allocation.network_cidrs and cleanup_inventory.get("outcome") == VERIFIED_ABSENT:
            _release_subnet_allocations_best_effort(request_id, operation_id=generation)
        return cleanup_inventory

    def activate(self, run: ActivationRun) -> ActivationResult:
        """Activate a warm claim only after old access is revoked and claimant access is verified."""
        request_id = run.request_id
        activation = run.input
        operation_input = activation.raes_input
        config = _placed_config(request_id, operation_input)
        raes_plan = parse_plan(operation_input.plan)
        network_allocation = allocated_networks_for_destroy(request_id, run.operation_id, raes_plan, config)
        # The claimant's OpenVPN credentials, keyed on the range's request id like
        # a cold provision; the warm-prepare generation never held any (#2030).
        openvpn = prepare_raes_openvpn(request_id, activation.legacy_range_id, raes_plan, operation_input.remote_access)
        return activate_raes_range_cell(
            activation=activation,
            prepared_generation=UUID(activation.prepared_generation_fence),
            activate_generation=UUID(run.operation_id),
            ops=default_activation_ops(
                config=config,
                allocated_network_cidrs=network_allocation.require_available(),
                openvpn=openvpn,
            ),
        )
