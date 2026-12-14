"""The one ordered guest verification sequence that every range backend runs after apply."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from executors.factory import GuestExecutionContext, build_guest_execution_context
from realization.guest.active_directory import RaesDirectorySecretOps
from realization.guest.operating_system import validate_operating_systems
from realization.guest.participant_host_keys import observe_participant_host_keys
from realization.plan import RaesPlan, snapshot_resources


@dataclass(frozen=True)
class GuestVerificationOps:
    """Guest realizers and observers, plus the provider's substrate observation."""

    directory_realizer: Callable[..., None]
    directory_secret_ops: RaesDirectorySecretOps
    content_delivery_realizer: Callable[..., None]
    composition_verifier: Callable[..., frozenset[str]]
    operating_system_observer: Callable[..., list[dict[str, str]]]
    host_readiness_verifier: Callable[..., None]
    observe_substrates: Callable[[], list[dict[str, str]]]
    runtime_plugin: Callable[..., None] | None = None
    execution_builder: Callable[..., GuestExecutionContext] = build_guest_execution_context


def verify_realized_guests(
    range_id: int,
    plan: RaesPlan,
    outputs: list[dict[str, Any]],
    delivery_bindings: list[dict[str, Any]] | None,
    ops: GuestVerificationOps,
) -> dict[str, Any]:
    """Complete guest realization in a fixed order and return the verified observations.

    Directory, content, and plugin realization precede readiness, host-key,
    composition, operating-system, and substrate readback. The snapshot check
    runs last, so a missing proof never reaches a published result.
    """
    verified: set[str] = set()
    if plan.domains:
        ops.directory_realizer(
            range_id=range_id, raes_plan=plan, instance_outputs=outputs, secret_ops=ops.directory_secret_ops
        )
        verified.update(
            account.address
            for account in plan.accounts
            if account.domain_ref is not None or account.domain_id is not None
        )
    if any(item.source_name for item in plan.content) or plan.features:
        ops.content_delivery_realizer(raes_plan=plan, instance_outputs=outputs, delivery_bindings=delivery_bindings)
        verified.update(item.address for item in plan.content if item.source_name)
        verified.update(feature.address for feature in plan.features)
    if ops.runtime_plugin is not None:
        ops.runtime_plugin(plan, outputs)
    # Preconfigured hosts become ready only once the runtime plugin has brought
    # the participant container up; the canary then gates participant access.
    ops.host_readiness_verifier(outputs, execution_builder=ops.execution_builder)
    observe_participant_host_keys(outputs, execution_builder=ops.execution_builder)
    verified.update(ops.composition_verifier(plan, outputs))
    operating_systems = ops.operating_system_observer(plan, outputs)
    validate_operating_systems(plan, operating_systems)
    compute_substrates = ops.observe_substrates()
    snapshot_resources(plan, verified)
    return {
        "composition_verified_addresses": sorted(verified),
        "operating_systems": operating_systems,
        "compute_substrates": compute_substrates,
    }
