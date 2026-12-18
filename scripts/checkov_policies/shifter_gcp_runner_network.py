"""GCP GitHub Actions runner network isolation (ADR-008-R2/R4, #1546).

The runner lives in a dedicated custom-mode VPC and admits SSH only from the
Google IAP relay range. Checkov already reports an external IP and world-open
SSH in general. These policies add the runner-specific invariants, and they
check the connected path, not the presence of a value. They read every
Terraform file of the module, so a resource in a sibling file is in scope:

- CKV_SHIFTER_10: the module declares one custom-mode network,
  ``google_compute_network.runner``. Every subnetwork, router, and firewall of
  the module attaches to it. The module output gives the runner subnet, and
  every runner instance of the root uses that output.
- CKV_SHIFTER_11: every ingress allow rule of the module is TCP 22 from
  exactly the IAP range to target service accounts, with no other source.
- CKV_SHIFTER_12: no runner firewall allows ingress from ``0.0.0.0/0``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from checkov.common.models.enums import CheckCategories
from shifter_terraform_source import ResourceSource, SourcePolicy, as_list, attribute, blocks, local_values

RUNNER_MODULE = "platform/terraform/gcp/modules/github-runner-network"
RUNNER_ROOT_TF = "platform/terraform/gcp/global/github-runner/main.tf"
RUNNER_MODULE_SOURCE = "../../modules/github-runner-network"
RUNNER_MODULE_NAME = "runner_network"

# Google's fixed IAP TCP-forwarding relay range.
IAP_TCP_SOURCE_RANGE = "35.235.240.0/20"
WORLD = "0.0.0.0/0"

RUNNER_NETWORK = "google_compute_network.runner"
RUNNER_NETWORK_REFS = frozenset(f"${{{RUNNER_NETWORK}.{field}}}" for field in ("id", "name", "self_link"))
NETWORK_ATTACHED_TYPES = ("google_compute_subnetwork", "google_compute_router", "google_compute_firewall")
SUBNET_OUTPUT = "subnet_self_link"
SUBNET_OUTPUT_VALUE = "${google_compute_subnetwork.runner.self_link}"
INSTANCE_SUBNETWORK = f"${{module.{RUNNER_MODULE_NAME}.{SUBNET_OUTPUT}}}"
ADR = "(ADR-008, #1546)"


def _resolve(item: Any, local: dict[str, Any]) -> list[Any]:
    """Resolve a ``${local.name}`` item to its value; keep other items."""
    if isinstance(item, str) and item.startswith("${local.") and item.endswith("}"):
        name = item[len("${local.") : -1]
        if name in local:
            return as_list(local[name])
    return [item]


def _named(definitions: dict[str, Any], kind: str) -> list[tuple[str, dict[str, Any]]]:
    """Return ``(name, body)`` of each top-level block of one kind, such as output or module."""
    return [
        (name, body)
        for entry in as_list(definitions.get(kind))
        if isinstance(entry, dict)
        for name, body in entry.items()
        if isinstance(body, dict)
    ]


def _in_runner_module(source: ResourceSource) -> bool:
    return source.is_in(RUNNER_MODULE)


def _is_module_anchor(source: ResourceSource) -> bool:
    """Return whether the resource is the first resource of the runner-network module."""
    starts = [
        (path, body.get("__start_line__", 0))
        for path, definitions in source.module_files()
        for _, _, body in blocks(definitions, "resource")
    ]
    return bool(starts) and min(starts) == (source.path, source.body.get("__start_line__", 0))


def _module_locals(files: list[tuple[Path, dict[str, Any]]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for _, definitions in files:
        found.update(local_values(definitions))
    return found


def _module_resources(files: list[tuple[Path, dict[str, Any]]]) -> list[tuple[str, str, dict[str, Any]]]:
    return [resource for _, definitions in files for resource in blocks(definitions, "resource")]


def _module_violations(files: list[tuple[Path, dict[str, Any]]]) -> list[str]:
    resources = _module_resources(files)
    networks = [(name, body) for kind, name, body in resources if kind == "google_compute_network"]
    reasons = []
    if [name for name, _ in networks] != ["runner"]:
        reasons.append(f"runner network module must declare exactly one network, {RUNNER_NETWORK} {ADR}")
    if any(attribute(body, "auto_create_subnetworks") is not False for _, body in networks):
        reasons.append(f"runner google_compute_network must set auto_create_subnetworks = false {ADR}")
    reasons += [
        f"{kind}.{name} must attach to {RUNNER_NETWORK}, not another network {ADR}"
        for kind, name, body in resources
        if kind in NETWORK_ATTACHED_TYPES and attribute(body, "network") not in RUNNER_NETWORK_REFS
    ]
    outputs = [
        attribute(body, "value")
        for _, definitions in files
        for name, body in _named(definitions, "output")
        if name == SUBNET_OUTPUT
    ]
    if outputs != [SUBNET_OUTPUT_VALUE]:
        reasons.append(f"runner network module output {SUBNET_OUTPUT} must be google_compute_subnetwork.runner {ADR}")
    return reasons


def _instance_violations(source: ResourceSource) -> list[str]:
    reasons = []
    modules = [body for name, body in _named(source.file_definitions(), "module") if name == RUNNER_MODULE_NAME]
    if len(modules) != 1 or attribute(modules[0], "source") != RUNNER_MODULE_SOURCE:
        reasons.append(f"runner root must call module.{RUNNER_MODULE_NAME} from {RUNNER_MODULE_SOURCE} {ADR}")
    interfaces = as_list(source.body.get("network_interface"))
    if not interfaces or any(
        not isinstance(interface, dict)
        or attribute(interface, "subnetwork") != INSTANCE_SUBNETWORK
        or "network" in interface
        for interface in interfaces
    ):
        reasons.append(f"runner instance network interfaces must use only {INSTANCE_SUBNETWORK} {ADR}")
    return reasons


class RunnerDedicatedNetwork(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_10",
            name="Ensure the GCP runner uses its dedicated custom-mode VPC",
            resources=("google_*",),
            category=CheckCategories.NETWORKING,
        )

    def applies(self, source: ResourceSource) -> bool:
        if _in_runner_module(source):
            return _is_module_anchor(source)
        return source.is_file(RUNNER_ROOT_TF) and source.resource_type == "google_compute_instance"

    def violations(self, source: ResourceSource) -> list[str]:
        if source.is_file(RUNNER_ROOT_TF):
            return _instance_violations(source)
        return _module_violations(source.module_files())


def _ingress_allow_violations(name: str, body: dict[str, Any], local: dict[str, Any]) -> list[str]:
    where = f"google_compute_firewall.{name}"
    reasons = []
    ranges = [value for item in as_list(attribute(body, "source_ranges")) for value in _resolve(item, local)]
    if ranges != [IAP_TCP_SOURCE_RANGE]:
        reasons.append(f"{where} must admit ingress only from the IAP range {IAP_TCP_SOURCE_RANGE}, got {ranges!r}")
    other_sources = [key for key in ("source_tags", "source_service_accounts") if key in body]
    if other_sources:
        reasons.append(f"{where} must not admit other sources ({', '.join(other_sources)})")
    allows = as_list(body.get("allow"))
    shapes = [
        (attribute(allow, "protocol"), as_list(attribute(allow, "ports"))) if isinstance(allow, dict) else None
        for allow in allows
    ]
    if shapes != [("tcp", ["22"])]:
        reasons.append(f"{where} must allow only TCP port 22")
    if not as_list(attribute(body, "target_service_accounts")):
        reasons.append(f"{where} must target the runner service account")
    return reasons


class RunnerIapSourceRange(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_11",
            name="Ensure the only GCP runner ingress is SSH from the IAP relay range",
            resources=("google_*",),
            category=CheckCategories.NETWORKING,
        )

    def applies(self, source: ResourceSource) -> bool:
        return _in_runner_module(source) and _is_module_anchor(source)

    def violations(self, source: ResourceSource) -> list[str]:
        files = source.module_files()
        local = _module_locals(files)
        ingress_allows = [
            (name, body)
            for kind, name, body in _module_resources(files)
            if kind == "google_compute_firewall"
            and "allow" in body
            and str(attribute(body, "direction", "INGRESS")).upper() == "INGRESS"
        ]
        if not ingress_allows:
            return [
                f"runner SSH firewall must scope ingress to the IAP range {IAP_TCP_SOURCE_RANGE} "
                "(no public or broad-CIDR SSH) (ADR-008-R2/R4, #1546)"
            ]
        return [reason for name, body in ingress_allows for reason in _ingress_allow_violations(name, body, local)]


class RunnerNoWorldIngress(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_12",
            name="Ensure no GCP runner firewall allows ingress from 0.0.0.0/0",
            resources=("google_compute_firewall",),
            category=CheckCategories.NETWORKING,
        )

    def applies(self, source: ResourceSource) -> bool:
        return _in_runner_module(source)

    def violations(self, source: ResourceSource) -> list[str]:
        if "allow" not in source.body:
            return []
        local = _module_locals(source.module_files())
        ranges = [value for item in as_list(attribute(source.body, "source_ranges")) for value in _resolve(item, local)]
        if WORLD not in ranges:
            return []
        return [
            "runner firewall must not ALLOW ingress from 0.0.0.0/0 (source_ranges); "
            "SSH is IAP-only (a deny-all from 0.0.0.0/0 is the required fail-closed "
            "default) (ADR-008-R2/R4, #1546)"
        ]


dedicated_network = RunnerDedicatedNetwork()
iap_source_range = RunnerIapSourceRange()
no_world_ingress = RunnerNoWorldIngress()
