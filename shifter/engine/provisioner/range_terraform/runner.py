"""Runner for legacy-plan range infrastructure operations.

GCP routes to an explicit provider-native backend: the closed GCE VM range-cell
request or the retained GDC path. AWS ranges use the native ``ec2`` backend, so
this path refuses AWS. Neither provider uses a range Terraform module.
"""

from collections.abc import Callable
from typing import Any

from shared.contracts.range_cells import is_gcp_vm_range_cell_request
from shared.contracts.range_instantiation_policy import InstantiationPurpose, evaluate_gcp_backend_admission

from cloud.exceptions import CloudError, CloudProviderNotImplementedError
from config import get_gcp_range_backend, load_gce_range_cell_config, resolve_cloud_provider
from gcp.range_cell import backend as range_cell_backend
from gdc import networks as gdc_networks
from gdc import scenario_pods
from gdc.vm_runtime import assets as vm_runtime_assets


def _get_provider() -> str:
    """Return the resolved cloud provider identifier (e.g. ``aws`` or ``gcp``)."""
    return resolve_cloud_provider()


def _resolve_backend(backend: str | None) -> str:
    """Return the routing backend for a GCP operation (#1666).

    When ``backend`` is given (the per-operation ownership binding resolved at
    operation start from the persisted Range), route from it. ``None`` retains
    compatibility for direct helpers and non-GCP callers; normal GCP lifecycle
    operations always pass the binding and never reach the env read below.
    """
    return backend or get_gcp_range_backend()


def _uses_active_gdc_range_plane(backend: str | None = None) -> bool:
    """Return whether this operation uses the active GDC VM Runtime backend."""
    return _get_provider() == "gcp" and _resolve_backend(backend) == "gdc"


def _uses_gce_range_cells(backend: str | None = None) -> bool:
    """Return whether this operation uses the GCE range-cell backend."""
    return _get_provider() == "gcp" and _resolve_backend(backend) == "gce"


def _validate_range_cell_route(variables: dict[str, Any] | None, backend: str | None = None) -> None:
    """Prevent VM-cell requests from entering any legacy provider fallback."""
    is_cell_request = is_gcp_vm_range_cell_request(variables)
    if is_cell_request and not _uses_gce_range_cells(backend):
        raise RuntimeError("GCP VM range-cell requests require the active GCP/GCE VM range-cell backend")
    if _uses_gce_range_cells(backend) and variables is not None and not is_cell_request:
        raise RuntimeError("The GCP/GCE VM range-cell backend requires an admitted range-cell contract request")


def apply_range(
    request_uuid: str,
    variables: dict[str, Any],
    *,
    purpose: InstantiationPurpose = InstantiationPurpose.LIVE_FIRE,
    gce_apply_range_cell: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    backend: str | None = None,
) -> dict[str, Any]:
    """Realize a legacy-plan range on its GCP backend and return outputs.

    ``purpose`` defaults to live-fire, the only purpose any current caller uses.
    A live-fire provision reaching the GDC route is denied as defense in depth
    (issue #1348 / ADR-030) before any GDC apply call; the retained GDC substrate
    is reachable only under the explicit non-user validation purpose.
    """
    _validate_range_cell_route(variables, backend)
    if _uses_gce_range_cells(backend):
        if gce_apply_range_cell is not None:
            result = gce_apply_range_cell(request_uuid, variables)
        else:
            config = load_gce_range_cell_config(backend=_resolve_backend(backend))
            result = range_cell_backend.apply_range_cell(request_uuid, variables, config=config)
        return result

    if _uses_active_gdc_range_plane(backend):
        # Defense in depth (issue #1348): evaluate the closed policy for the active
        # GDC backend and deny before any GDC apply call, carrying the stable ADR-039
        # classification code on the raised error so the incumbent error/event
        # mapping can treat a policy denial as permanent rather than transient.
        admission = evaluate_gcp_backend_admission("gdc", None, purpose)
        if not admission.admitted:
            error = CloudError(admission.reason)
            error.code = admission.code
            raise error
        network_output = gdc_networks.apply_range_networks(request_uuid, variables)
        vm_output = vm_runtime_assets.apply_range_assets(
            request_uuid,
            variables,
            network_output.get("subnets", {}),
        )
        pod_output = scenario_pods.apply_range_assets(
            request_uuid,
            variables,
            network_output.get("subnets", {}),
        )
        return {
            "subnets": network_output.get("subnets", {}),
            "instances": [*vm_output, *pod_output],
        }

    raise CloudProviderNotImplementedError(_get_provider())


def destroy_range(
    request_uuid: str,
    variables: dict[str, Any] | None = None,
    *,
    gce_destroy_range_cell: Callable[[str, dict[str, Any] | None], None] | None = None,
    backend: str | None = None,
) -> None:
    """Tear down a legacy-plan range on its GCP backend.

    ``backend`` is the per-operation ownership binding resolved at operation start
    from the persisted Range (#1666). When supplied, teardown routes from it -- so
    a range provisioned on GDC is torn down through the GDC path even after the
    deploy-wide selector flips to GCE. ``None`` preserves compatibility for
    direct helpers and non-GCP callers.
    """
    _validate_range_cell_route(variables, backend)
    if _uses_gce_range_cells(backend):
        if gce_destroy_range_cell is not None:
            gce_destroy_range_cell(request_uuid, variables)
        else:
            range_cell_backend.destroy_range_cell(request_uuid, variables, backend=_resolve_backend(backend))
        return

    if _uses_active_gdc_range_plane(backend):
        scenario_pods.destroy_range_assets(request_uuid, variables)
        vm_runtime_assets.destroy_range_assets(request_uuid, variables)
        gdc_networks.destroy_range_networks(request_uuid, variables)
        return

    raise CloudProviderNotImplementedError(_get_provider())
