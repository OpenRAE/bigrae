"""Bind the shared RAES guest verification sequence to a GCE range cell."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from gcp.range_cell import RangeCellPlan, ResourceDict
from realization.gcp.apply_types import RaesGceApplyRuntime
from realization.guest import GuestVerificationOps, verify_realized_guests
from realization.plan import RaesPlan


def guest_verification_ops(
    plan: RangeCellPlan,
    runtime: RaesGceApplyRuntime,
    *,
    content_delivery_realizer: Callable[..., None] | None = None,
) -> GuestVerificationOps:
    """Return the GCE bindings; substrate readback observes this range cell's instances."""
    return GuestVerificationOps(
        directory_realizer=runtime.directory_realizer,
        directory_secret_ops=runtime.directory_secret_ops,
        content_delivery_realizer=content_delivery_realizer or runtime.content_delivery_realizer,
        composition_verifier=runtime.composition_verifier,
        operating_system_observer=runtime.operating_system_observer,
        host_readiness_verifier=runtime.host_readiness_verifier,
        observe_substrates=lambda: runtime.substrate_observer(plan, runtime.clients),
        runtime_plugin=runtime.runtime_plugin,
    )


def _verify_raes_apply(
    plan: RangeCellPlan,
    raes_plan: RaesPlan,
    instance_outputs: list[ResourceDict],
    delivery_bindings: list[dict[str, Any]] | None,
    runtime: RaesGceApplyRuntime,
) -> ResourceDict:
    """Complete guest realization and return verified range observations."""
    return verify_realized_guests(
        plan["range_id"], raes_plan, instance_outputs, delivery_bindings, guest_verification_ops(plan, runtime)
    )
