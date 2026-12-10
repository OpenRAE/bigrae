"""Verify the network placement of a protected GCP image operation."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable


def _resource_path(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.removeprefix("https://www.googleapis.com/compute/v1/")


def verify_placement(
    read: Callable[[list[str]], str],
    *,
    project: str,
    region: str,
    network: str,
    network_id: str,
    subnet: str,
    zone: str | None = None,
) -> None:
    """Require the exact custom VPC, regional IPv4 subnet, and optional zone."""
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise ValueError("The image placement requires a valid GCP project ID.")
    if not re.fullmatch(r"[a-z]+-[a-z]+[0-9]+", region):
        raise ValueError("The image placement requires a valid GCP region.")
    if any(
        name == "default" or not re.fullmatch(r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", name) for name in (network, subnet)
    ):
        raise ValueError("The image placement requires a dedicated network and subnet.")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", network_id):
        raise ValueError("The image placement requires a positive decimal network ID.")
    if zone is not None and not re.fullmatch(rf"{re.escape(region)}-[a-z]", zone):
        raise ValueError("The image placement zone must be in the bound region.")

    flags = [f"--project={project}", "--format=json"]
    network_path = f"projects/{project}/global/networks/{network}"
    region_path = f"projects/{project}/regions/{region}"
    network_data = json.loads(read(["gcloud", "compute", "networks", "describe", network, *flags]))
    if (
        str(network_data.get("id")) != network_id
        or _resource_path(network_data.get("selfLink")) != network_path
        or network_data.get("autoCreateSubnetworks") is not False
    ):
        raise ValueError("The image VPC does not match the bound custom-mode network.")
    subnet_data = json.loads(
        read(["gcloud", "compute", "networks", "subnets", "describe", subnet, f"--region={region}", *flags])
    )
    if (
        _resource_path(subnet_data.get("selfLink")) != f"{region_path}/subnetworks/{subnet}"
        or _resource_path(subnet_data.get("region")) != region_path
        or _resource_path(subnet_data.get("network")) != network_path
        or subnet_data.get("privateIpGoogleAccess") is not True
        or subnet_data.get("stackType") != "IPV4_ONLY"
    ):
        raise ValueError("The image subnet must match the bound VPC and region and have Private Google Access.")
    ipaddress.IPv4Network(subnet_data.get("ipCidrRange"), strict=True)
    if zone is not None:
        zone_data = json.loads(read(["gcloud", "compute", "zones", "describe", zone, *flags]))
        if zone_data.get("name") != zone or _resource_path(zone_data.get("region")) != region_path:
            raise ValueError("The selected GCP zone is not in the bound image region.")


def require_private_export_workers(read: Callable[[list[str]], str], project: str) -> None:
    """Require the effective policy to deny external IPv4 for export workers."""
    constraint = "constraints/compute.vmExternalIpAccess"
    policy = json.loads(
        read(
            [
                "gcloud",
                "resource-manager",
                "org-policies",
                "describe",
                constraint,
                "--effective",
                f"--project={project}",
                "--format=json",
            ]
        )
    )
    if policy.get("constraint") != constraint or policy.get("listPolicy", {}).get("allValues") != "DENY":
        raise ValueError("The image-build project must deny all VM external IPv4 addresses.")


def _read_cloud(argv: list[str]) -> str:
    result = subprocess.run(argv, capture_output=True, check=True, text=True, timeout=60)  # nosec B603
    return result.stdout


def main() -> int:
    """Read the protected workflow bindings and check the selected placement."""
    if sys.argv[1:] not in (["build"], ["validate"], ["export"]):
        raise SystemExit("Pass one image operation: build, validate, or export.")
    region = os.environ.get("GCP_REGION", "")
    try:
        if sys.argv[1] == "build" and os.environ.get("GCP_PACKER_USE_INTERNAL_IP") != "true":
            raise ValueError("The protected builder requires GCP_PACKER_USE_INTERNAL_IP=true.")
        verify_placement(
            _read_cloud,
            project=os.environ.get("GCP_PROJECT_ID", ""),
            region=region,
            network=os.environ.get("GCP_PACKER_NETWORK", ""),
            network_id=os.environ.get("GCP_PACKER_NETWORK_ID", ""),
            subnet=os.environ.get("GCP_PACKER_SUBNETWORK", ""),
            zone=os.environ.get("GCP_PACKER_ZONE") or f"{region}-a",
        )
        if sys.argv[1] == "export":
            require_private_export_workers(_read_cloud, os.environ["GCP_PROJECT_ID"])
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        print("::error::The image VPC, regional subnet, or zone failed the protected placement check.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
