"""Warm GCE activation realization and fresh completion observations."""

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import Any

from config import GCERangeImageProfile
from gcp.range_cell import GceEgressPolicy, ResourceDict
from realization.gcp.apply import (
    RaesGceApplyOptions,
    _access_by_node,
    _accounts_by_node,
    _apply_runtime,
    _assert_content_delivery_bindings_complete,
    _bootstrap_by_node,
    _preflight_existing_hosts,
    _provision_raes_resources,
)
from realization.gcp.plan import RaesGcePlanOptions, build_raes_range_cell_plan
from realization.gcp.verification import guest_verification_ops
from realization.gcp.vpn_apply import publish_vpn_access, vpn_access_plan
from realization.guest import (
    RaesContentDeliveryOps,
    assert_composition_is_verifiable,
    assert_management_login_separate,
    realize_raes_content_delivery,
    verify_realized_guests,
)
from realization.plan import RaesPlan, RaesPlanNode, join_participant_access


def realize_existing_cell(
    request_uuid: str,
    range_id: int,
    raes_plan: RaesPlan,
    resolve_image: Callable[[RaesPlanNode], GCERangeImageProfile],
    options: RaesGceApplyOptions | None,
    access_bindings: list[dict[str, Any]] | None,
    delivery_bindings: list[dict[str, Any]] | None,
) -> ResourceDict:
    """Reconcile warm access and return fresh completion observations."""
    resolved_options = options or RaesGceApplyOptions()
    runtime = _apply_runtime(resolved_options)
    realized_access = join_participant_access(access_bindings or (), raes_plan)
    _assert_content_delivery_bindings_complete(raes_plan, delivery_bindings)
    assert_composition_is_verifiable(raes_plan)
    plan = build_raes_range_cell_plan(
        request_uuid,
        range_id,
        raes_plan,
        resolve_image,
        RaesGcePlanOptions(
            config=runtime.config,
            access_bindings=realized_access,
            egress_policy=GceEgressPolicy(mode=resolved_options.egress_mode),
            allocated_network_cidrs=runtime.allocated_network_cidrs,
            remote_access=vpn_access_plan(resolved_options),
        ),
    )
    for instance in plan["instances"]:
        assert_management_login_separate(raes_plan, instance["uuid"].rsplit("#", 1)[0], instance["host_ssh_username"])
    _preflight_existing_hosts(plan, runtime.clients)
    outputs = _provision_raes_resources(
        plan,
        runtime,
        _bootstrap_by_node(raes_plan),
        _accounts_by_node(raes_plan),
        _access_by_node(realized_access),
    )
    # Warm content is already present: delivery only verifies it, and no plugin runs.
    verification = replace(
        guest_verification_ops(
            plan,
            runtime,
            content_delivery_realizer=partial(
                realize_raes_content_delivery, ops=RaesContentDeliveryOps(verify_only=True)
            ),
        ),
        runtime_plugin=None,
    )
    observations = verify_realized_guests(plan["range_id"], raes_plan, outputs, delivery_bindings, verification)
    return {"instances": outputs, **observations, **publish_vpn_access(runtime)}


def realize_access_on_existing_cell(
    request_uuid: str,
    range_id: int,
    raes_plan: RaesPlan,
    resolve_image: Callable[[RaesPlanNode], GCERangeImageProfile],
    options: RaesGceApplyOptions | None = None,
    access_bindings: list[dict[str, Any]] | None = None,
    delivery_bindings: list[dict[str, Any]] | None = None,
) -> ResourceDict:
    """Rotate credentials and return fresh observations for an existing cell."""
    return realize_existing_cell(
        request_uuid, range_id, raes_plan, resolve_image, options, access_bindings, delivery_bindings
    )
