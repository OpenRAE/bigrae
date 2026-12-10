"""Verify the network placement of a protected GCP image operation."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime

_JSON_FORMAT = "--format=json"
_REGION = re.compile(r"[a-z]+-[a-z]+\d+", re.ASCII)


def _resource_path(value: object) -> str:
    """Normalize absolute Compute Engine resource links."""
    if not isinstance(value, str):
        return ""
    return value.removeprefix("https://www.googleapis.com/compute/v1/")


@dataclass(frozen=True)
class ImagePlacement:
    """The project, region and server-assigned VPC binding for image jobs."""

    project: str
    region: str
    network: str
    network_id: str
    subnet: str

    def __post_init__(self) -> None:
        """Reject invalid resource identities before invoking a cloud command."""
        if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", self.project):
            raise ValueError("The image placement requires a valid GCP project ID.")
        if not _REGION.fullmatch(self.region):
            raise ValueError("The image placement requires a valid GCP region.")
        if any(
            name == "default" or not re.fullmatch(r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", name)
            for name in (self.network, self.subnet)
        ):
            raise ValueError("The image placement requires a dedicated network and subnet.")
        if not re.fullmatch(r"[1-9]\d{0,19}", self.network_id, re.ASCII):
            raise ValueError("The image placement requires a positive decimal network ID.")


def verify_placement(
    read: Callable[[list[str]], str],
    placement: ImagePlacement,
    *,
    zone: str | None = None,
    created_before: datetime | None = None,
) -> None:
    """Require the exact custom VPC, regional IPv4 subnet, and optional zone."""
    project, region = placement.project, placement.region
    network, subnet = placement.network, placement.subnet

    flags = [f"--project={project}", _JSON_FORMAT]
    network_path = f"projects/{project}/global/networks/{network}"
    region_path = f"projects/{project}/regions/{region}"
    network_data = json.loads(read(["gcloud", "compute", "networks", "describe", network, *flags]))
    network_fields = (
        (str(network_data.get("id")), placement.network_id),
        (_resource_path(network_data.get("selfLink")), network_path),
        (network_data.get("autoCreateSubnetworks") is False, True),
    )
    if any(actual != expected for actual, expected in network_fields):
        raise ValueError("The image VPC does not match the bound custom-mode network.")
    subnet_data = json.loads(
        read(["gcloud", "compute", "networks", "subnets", "describe", subnet, f"--region={region}", *flags])
    )
    subnet_fields = (
        (_resource_path(subnet_data.get("selfLink")), f"{region_path}/subnetworks/{subnet}"),
        (_resource_path(subnet_data.get("region")), region_path),
        (_resource_path(subnet_data.get("network")), network_path),
        (subnet_data.get("privateIpGoogleAccess") is True, True),
        (subnet_data.get("stackType"), "IPV4_ONLY"),
    )
    if any(actual != expected for actual, expected in subnet_fields):
        raise ValueError("The image subnet must match the bound VPC and region and have Private Google Access.")
    ipaddress.IPv4Network(subnet_data.get("ipCidrRange"), strict=True)
    if created_before is not None and any(
        datetime.fromisoformat(resource.get("creationTimestamp", "")) > created_before
        for resource in (network_data, subnet_data)
    ):
        raise ValueError("The image VPC or subnet was replaced after export qualification.")
    if zone is not None:
        _verify_placement_zone(read, zone, region, region_path, flags)


def _verify_placement_zone(
    read: Callable[[list[str]], str], zone: str, region: str, region_path: str, flags: list[str]
) -> None:
    """Check that the requested zone belongs to the bound region."""
    if not re.fullmatch(rf"{re.escape(region)}-[a-z]", zone):
        raise ValueError("The image placement zone must be in the bound region.")
    zone_data = json.loads(read(["gcloud", "compute", "zones", "describe", zone, *flags]))
    if (zone_data.get("name"), _resource_path(zone_data.get("region"))) != (zone, region_path):
        raise ValueError("The selected GCP zone is not in the bound image region.")


def require_private_export_workers(read: Callable[[list[str]], str], project: str) -> dict[str, object]:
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
                _JSON_FORMAT,
            ]
        )
    )
    if policy.get("constraint") != constraint or policy.get("listPolicy", {}).get("allValues") != "DENY":
        raise ValueError("The image-build project must deny all VM external IPv4 addresses.")
    return policy


def export_qualification_fingerprint(
    placement: ImagePlacement, service_account: str, bucket: str, policy: dict[str, object]
) -> str:
    """Bind the protected export to the qualified worker settings and effective policy."""
    config = {
        "exporter": "gcloud compute images export",
        "placement": asdict(placement),
        "service_account": service_account,
        "bucket": bucket,
        "policy": policy,
    }
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def _qualification_exporter(build: dict[str, object]) -> list[str]:
    """Verify the Google exporter entry point and return its arguments."""
    steps = build.get("steps", [])
    if len(steps) != 1 or not re.fullmatch(
        r"(?:gcr\.io/compute-image-(?:import|tools)/"
        r"|[a-z0-9-]+-docker\.pkg\.dev/compute-image-(?:import|tools)/wrappers/)"
        r"gce_vm_image_export:[a-zA-Z0-9_.-]+",
        steps[0].get("name", ""),
    ):
        raise ValueError("The qualification must use the Google Compute Engine image exporter.")
    step = steps[0]
    if set(step) & {"entrypoint", "script", "env", "secretEnv", "volumes", "dir", "allowFailure", "allowExitCodes"}:
        raise ValueError("The qualification build must use the unmodified exporter entry point.")
    return step.get("args", [])


def _qualification_destination(args: list[str], placement: ImagePlacement, service_account: str, bucket: str) -> str:
    """Verify worker arguments and return the qualified storage destination."""
    for key, expected in (
        ("network", placement.network),
        ("subnet", placement.subnet),
        ("compute_service_account", service_account),
    ):
        if [arg for arg in args if arg.startswith(f"-{key}=")] != [f"-{key}={expected}"]:
            raise ValueError(f"The qualification build has a different {key}.")
    destinations = [arg.removeprefix("-destination_uri=") for arg in args if arg.startswith("-destination_uri=")]
    prefix = f"gs://{bucket}/qualification/"
    if len(destinations) != 1 or not re.fullmatch(rf"{re.escape(prefix)}[a-z0-9][a-z0-9.-]*\.tar\.gz", destinations[0]):
        raise ValueError("The qualification build must export to the qualification prefix of the image bucket.")

    return destinations[0]


def _qualification_build_scope(build_id: object, build_location: object, project: str) -> tuple[str, list[str]]:
    """Validate the qualification build coordinates before calling the CLI."""
    if (
        not isinstance(build_id, str)
        or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", build_id)
        or not isinstance(build_location, str)
        or (build_location != "global" and not _REGION.fullmatch(build_location))
    ):
        raise ValueError("Provide the Cloud Build ID and location for the private export qualification.")
    return build_id, [f"--project={project}", f"--region={build_location}"]


def require_export_qualification(
    read: Callable[[list[str]], str],
    placement: ImagePlacement,
    *,
    build_id: object,
    build_location: object,
    service_account: str,
    bucket: str,
) -> datetime:
    """Check a live private export before publishing protected placement bindings."""
    project = placement.project
    build_id, scope = _qualification_build_scope(build_id, build_location, project)
    build = json.loads(read(["gcloud", "builds", "describe", build_id, *scope, _JSON_FORMAT]))
    identity = f"projects/{project}/serviceAccounts/{service_account}"
    if (build.get("id"), build.get("status"), build.get("serviceAccount")) != (build_id, "SUCCESS", identity):
        raise ValueError("The qualification build must succeed under the configured image build identity.")
    destination = _qualification_destination(_qualification_exporter(build), placement, service_account, bucket)

    log = read(["gcloud", "builds", "log", build_id, *scope])
    if not any(_private_export_worker_log(line) for line in log.splitlines()):
        raise ValueError("The qualification build log must confirm private worker creation.")
    output = json.loads(read(["gcloud", "storage", "objects", "describe", destination, _JSON_FORMAT]))
    if output.get("bucket") != bucket or not re.fullmatch(r"[1-9]\d*", str(output.get("size")), re.ASCII):
        raise ValueError("The qualification build must write a nonempty disk export to Cloud Storage.")
    return datetime.fromisoformat(build.get("startTime", ""))


def _private_export_worker_log(line: str) -> bool:
    """Recognize the exporter's private-worker fallback in a single log line."""
    before, marker, after = line.partition("Falling back to no-external-ip mode")
    return bool(marker and "CreateInstances" in before and "denied by organization policy." in after)


def _read_cloud(argv: list[str]) -> str:
    """Run a bounded read-only cloud lookup."""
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
        placement = ImagePlacement(
            project=os.environ.get("GCP_PROJECT_ID", ""),
            region=region,
            network=os.environ.get("GCP_PACKER_NETWORK", ""),
            network_id=os.environ.get("GCP_PACKER_NETWORK_ID", ""),
            subnet=os.environ.get("GCP_PACKER_SUBNETWORK", ""),
        )
        verify_placement(_read_cloud, placement, zone=os.environ.get("GCP_PACKER_ZONE") or f"{region}-a")
        if sys.argv[1] == "export":
            policy = require_private_export_workers(_read_cloud, placement.project)
            qualified = export_qualification_fingerprint(
                placement,
                os.environ.get("GCP_PACKER_BUILD_SERVICE_ACCOUNT", ""),
                os.environ.get("GCP_GCE_BASE_IMAGE_BUCKET", ""),
                policy,
            )
            if os.environ.get("GCP_PACKER_EXPORT_QUALIFICATION") != qualified:
                raise ValueError("The private export qualification does not match the current placement and policy.")
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        print("::error::The image VPC, regional subnet, or zone failed the protected placement check.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
