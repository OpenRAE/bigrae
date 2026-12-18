"""Terraform variable builders for Shifter range provisioning.

Maps a hydrated range spec into the inputs of the legacy-plan GCP range
backends: per-instance dicts, per-subnet nested config, NGFW attachment
resolution, and the top-level ``_build_range_terraform_variables``. AWS ranges
use the native ``ec2`` backend, so these builders refuse AWS.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from shared.contracts.range_cells import build_gcp_vm_range_cell_request

from cloud.exceptions import CloudProviderNotImplementedError
from config import (
    generate_presigned_url,
    get_range_availability_zone,
    is_gce_range_cell_backend,
    load_range_network_config,
    resolve_cloud_provider,
    resolve_ngfw_attachment_config,
)
from db import get_user_ngfw_data
from db.state import _get_cloud_provider
from executors.factory import get_sftp_root_directory

logger = logging.getLogger(__name__)


def _resolve_tf_os_type(role: str, os_type: str) -> str:
    """Map spec role + os_type to the terraform module's os_type enum."""
    if role == "dc" or os_type == "windows":
        resolved = "windows"
    elif role == "attacker" or os_type == "kali":
        resolved = "kali"
    else:
        resolved = "ubuntu"
    return resolved


def _resolve_instance_type(override: str | None) -> str:
    """Return the per-instance type override, or an empty string.

    GDC ranges size VMs from vCPU/memory/disk profiles (``GDC_*_VCPUS`` /
    ``MEMORY`` / ``DISK_SIZE_GIB``) through the VM Runtime asset builder, so no
    role or OS default applies on this path.
    """
    provider = resolve_cloud_provider()
    if provider != "gcp":
        raise CloudProviderNotImplementedError(provider)
    return override or ""


def _range_egress_mode() -> str:
    """Return the validated deployment egress mode from the task environment.

    The value is the deployment baseline (``settings.range_egress`` on the
    provisioner env). Only a range that pinned ``status-quo`` uses it. A range that
    pinned an explicit decision uses that decision (ADR-017-R5).
    """
    mode = os.environ.get("RANGE_EGRESS_MODE", "allowlist").strip().lower()
    if mode not in {"allowlist", "none"}:
        raise ValueError(f"RANGE_EGRESS_MODE must be 'allowlist' or 'none', got {mode!r}")
    return mode


def _resolve_range_egress_mode(pinned_mode: str) -> str:
    """Map the pinned range egress posture to the ``range_egress_mode`` variable.

    The pinned value is the ``installation.range_egress.RangeEgressMode`` posture
    set at create (PLAT-238):

    * ``none`` -> ``none``.
    * ``status-quo`` -> the deployment baseline from the provisioner env.
    * ``deny-all`` and ``allowlist`` -> ``allowlist``.

    An unknown posture raises ``ValueError``.
    """
    normalized = (pinned_mode or "status-quo").strip().lower()
    if normalized == "none":
        return "none"
    if normalized == "status-quo":
        return _range_egress_mode()
    if normalized in {"deny-all", "allowlist"}:
        return "allowlist"
    # Fail closed: an unknown posture must not resolve to an egress-capable mode.
    raise ValueError(f"Unknown pinned range egress mode: {pinned_mode!r}")


def _resolve_agent_presigned_url(inst: dict[str, Any], egress_mode: str | None = None) -> str:
    """Generate a presigned URL for the instance's XDR agent S3 object, if any.

    ``egress_mode`` is the *pinned* effective range posture (PLAT-238): a zero-egress
    (``none``) range gets no presigned agent URL, because its guests have no route
    to fetch it and the URL is a sensitive artifact that should never be minted for
    a no-egress range. When omitted, this falls back to the deployment env for
    non-range callers, preserving prior behavior.
    """
    mode = egress_mode if egress_mode is not None else _range_egress_mode()
    if mode == "none":
        return ""
    agent_data = inst.get("agent") or {}
    agent_s3_key = agent_data.get("s3_key")
    if not agent_s3_key:
        return ""
    if not agent_data.get("object_version") or not agent_data.get("sha256"):
        raise ValueError("Agent immutable identity unavailable")
    return generate_presigned_url(
        object_version=agent_data["object_version"],
        bucket=os.environ.get("AGENT_STORAGE_BUCKET") or os.environ.get("AGENT_S3_BUCKET", ""),
        key=agent_s3_key,
    )


def _resolve_instance_sftp_root(inst: dict[str, Any], os_type: str, role: str) -> str:
    """Return the operator-owned Guacamole SFTP root for this instance (#375).

    The root is image metadata, never scenario-author input: an instance
    specification is tenant-controlled and may not widen the guest SFTP root, so
    the ``sftp_root_directory`` key is deliberately not read from ``inst``.

    A per-instance ``ami_key`` selects a custom image with no operator-owned root.
    The function then returns an empty root, and the connection layer disables
    SFTP. Without an override, the instance uses the operator reference image for
    its OS and keeps the reference root.
    """
    if inst.get("ami_key"):
        return ""
    return get_sftp_root_directory(os_type, role)


def _build_tf_instance(inst: dict[str, Any], egress_mode: str | None = None) -> dict[str, Any]:
    """Map one spec instance into the dict shape the terraform module expects."""
    os_type = inst.get("os_type", "ubuntu")
    role = inst.get("role", "victim")
    tf_os_type = _resolve_tf_os_type(role, os_type)
    instance_type = _resolve_instance_type(inst.get("instance_type"))
    return {
        "uuid": inst.get("uuid", ""),
        "name": inst.get("name", ""),
        "asset_type": inst.get("asset_type", "vm_runtime_vm"),
        "role": role,
        "os_type": tf_os_type,
        "instance_type": instance_type,
        "agent_presigned_url": _resolve_agent_presigned_url(inst, egress_mode),
        "join_domain": inst.get("join_domain", False),
        "sftp_root_directory": _resolve_instance_sftp_root(inst, os_type, role),
    }


def _build_tf_subnets(spec_subnets: list[dict[str, Any]], egress_mode: str | None = None) -> list[dict[str, Any]]:
    """Translate spec subnets+instances into the terraform module's nested format."""
    return [
        {
            "name": subnet.get("name", ""),
            "uuid": subnet.get("uuid", ""),
            # Pre-allocated CIDR.
            "cidr": subnet.get("cidr", ""),
            "connected_to": subnet.get("connected_to", []),
            "instances": [_build_tf_instance(inst, egress_mode) for inst in subnet.get("instances", [])],
        }
        for subnet in spec_subnets
    ]


def _resolve_ngfw_for_range(user_id: int, range_id: int) -> tuple[str, dict[str, Any] | None]:
    """Resolve the user's NGFW attachment for an NGFW-enabled range.

    Returns ``(data_attachment_id, attachment_block)``. The attachment block is
    the NGFW attachment config. Raises ``ValueError`` if the user has no
    provisioned or attachable NGFW.
    """
    ngfw_data = get_user_ngfw_data(user_id)
    if not ngfw_data:
        raise ValueError(
            f"Range requires NGFW (ngfw: true in spec) but user {user_id} has no provisioned NGFW. "
            "User must provision an NGFW before creating NGFW-enabled ranges."
        )
    attachment = resolve_ngfw_attachment_config(ngfw_data)
    if not attachment.is_attachable:
        raise ValueError(
            f"Range requires NGFW but user {user_id}'s NGFW is missing attachable routing state. "
            f"NGFW request_id: {ngfw_data.get('ngfw_request_id')}"
        )
    attachment_block = {
        "cloud_provider": attachment.cloud_provider,
        "management_ip": attachment.management_ip,
        "ssh_key_secret_ref": attachment.ssh_key_secret_ref,
        "dataplane_ip": attachment.dataplane_ip,
        "route_next_hop_ip": attachment.route_next_hop_ip,
        "data_attachment_id": attachment.data_attachment_id,
        "attachment_mode": attachment.attachment_mode,
        "provider_metadata": attachment.provider_metadata,
    }
    logger.info(
        "Using NGFW attachment_mode=%s for range %s",
        attachment.attachment_mode or "unknown",
        range_id,
    )
    return attachment.data_attachment_id, attachment_block


def _build_range_terraform_variables(
    request_id: str,
    range_id: int,
    user_id: int,
    range_spec: dict[str, Any],
    pinned_egress_mode: str = "status-quo",
) -> dict[str, Any]:
    """Build Terraform variables dict from range spec and the pinned egress decision.

    ``pinned_egress_mode`` is the posture pinned on the range at create
    (PLAT-238). :func:`_resolve_range_egress_mode` maps it to the
    ``range_egress_mode`` variable. Only GCP is supported; other providers raise
    ``CloudProviderNotImplementedError``.
    """
    # Resolve the effective posture first so the per-instance agent-delivery
    # decision follows the pinned range mode, not the deployment env (PLAT-238).
    egress_mode = _resolve_range_egress_mode(pinned_egress_mode)
    tf_subnets = _build_tf_subnets(range_spec.get("subnets", []), egress_mode)

    ngfw_data_eni_id = ""
    ngfw_attachment: dict[str, Any] | None = None
    if range_spec.get("ngfw", False):
        ngfw_data_eni_id, ngfw_attachment = _resolve_ngfw_for_range(user_id, range_id)

    range_network = load_range_network_config()
    variables = {
        "range_id": range_id,
        "user_id": user_id,
        "request_uuid": request_id,
        "environment": os.environ.get("ENVIRONMENT", "dev"),
        "vpc_id": range_network.network_id,
        "vpc_cidr": range_network.network_cidr,
        "availability_zone": get_range_availability_zone(),
        "s3_endpoint_id": "" if egress_mode == "none" else os.environ.get("S3_ENDPOINT_ID", ""),
        "firewall_endpoint_id": os.environ.get("FIREWALL_ENDPOINT_ID", ""),
        "range_egress_mode": egress_mode,
        "portal_vpc_cidr": range_network.primary_portal_cidr,
        "portal_vpc_peering_id": os.environ.get("PORTAL_VPC_PEERING_ID", ""),
        "ngfw_data_eni_id": ngfw_data_eni_id,
        "subnets": tf_subnets,
    }

    provider = _get_cloud_provider()
    if provider == "gcp":
        if ngfw_attachment:
            variables["ngfw_attachment"] = ngfw_attachment
        return variables

    raise CloudProviderNotImplementedError(provider)


def _build_gce_range_cell_variables(
    request_id: str,
    range_id: int,
    range_spec: dict[str, Any],
    scenario_artifact: dict[str, Any] | None,
    egress_mode: str = "status-quo",
) -> dict[str, Any]:
    """Build the closed GCE VM-cell request around an opaque scenario artifact.

    ``egress_mode`` is the pinned effective posture (PLAT-238), carried in the cell
    request so the GCE cell plan realizes it (firewall + range-owned NAT).
    """
    if scenario_artifact is None:
        raise RuntimeError("GCP/GCE range cells require a digest-bound scenario artifact")
    bindings = [
        {
            "subnet_ref": subnet.get("uuid", ""),
            "cidr": subnet.get("cidr", ""),
        }
        for subnet in range_spec.get("subnets", [])
        if subnet.get("cidr")
    ]
    payload = scenario_artifact.get("payload", {})
    access_declarations = payload.get("participant_access", []) if isinstance(payload, dict) else []
    return build_gcp_vm_range_cell_request(
        request_id=request_id,
        range_id=range_id,
        scenario_artifact=scenario_artifact,
        network_bindings=bindings,
        access_declarations=access_declarations,
        egress_mode=egress_mode,
    )


@dataclass(frozen=True)
class RangeVariableContext:
    """The per-operation binding a range-variable build needs beyond the range spec.

    Bundled into one argument (keeping the build seam within the parameter budget):
    the #1666 backend ownership binding, the digest-bound GCE scenario artifact,
    and the PLAT-238 pinned egress posture.
    """

    scenario_artifact: dict[str, Any] | None = None
    backend: str | None = None
    egress_mode: str = "status-quo"


def build_range_variables(
    request_id: str,
    range_id: int,
    user_id: int,
    range_spec: dict[str, Any],
    context: RangeVariableContext | None = None,
) -> dict[str, Any]:
    """Return backend-appropriate range variables.

    Returns the closed GCE range-cell request when the GCE backend is active.
    Otherwise it returns the legacy-plan variables, which only GCP supports. The
    range provision and destroy paths call this function only.

    ``context`` carries the per-operation binding (backend, scenario artifact,
    pinned egress mode). ``context.backend`` is the #1666
    ownership binding: when supplied it selects the shape from the persisted
    binding (so a bound destroy builds the right variables even after the deploy
    selector flips); ``None`` falls back to the deploy-wide env selector.
    ``context.egress_mode`` is the posture pinned at create (PLAT-238).
    """
    ctx = context or RangeVariableContext()
    backend = ctx.backend
    use_gce = backend == "gce" if backend else is_gce_range_cell_backend()
    if use_gce:
        return _build_gce_range_cell_variables(
            request_id,
            range_id,
            range_spec,
            ctx.scenario_artifact,
            ctx.egress_mode,
        )
    return _build_range_terraform_variables(
        request_id,
        range_id,
        user_id,
        range_spec,
        ctx.egress_mode,
    )
