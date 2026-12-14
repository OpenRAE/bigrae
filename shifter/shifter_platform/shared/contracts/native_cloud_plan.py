"""Read native cloud declarations in a serialized plan, for every range backend.

These readers depend on the plan's public shape only. Provider lowering, such
as GCP project work, stays with its provider contract.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from shifter_adapter_sdk.runtime import RuntimePlan

__all__ = [
    "UNSUPPORTED",
    "cloud_only_node_addresses",
    "native_cloud_nodes",
    "records",
    "selected_secret_payloads",
    "supported",
    "token",
]

UNSUPPORTED = "Native cloud declaration is unsupported or unresolved"


def records(value: object) -> list[dict[str, Any]]:
    """Malformed presence never becomes an empty declaration."""
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError(UNSUPPORTED)
    return value


def supported(row: Mapping[str, Any], fields: set[str], defaults: Mapping[str, Any] | None = None) -> None:
    """Refuse unsupported authored values, including unknown future fields."""
    defaults = defaults or {}
    for key, value in row.items():
        if key not in fields and (key not in defaults or value != defaults[key]):
            raise ValueError(UNSUPPORTED)


def token(value: object, pattern: str = r"[A-Za-z0-9_.-]{1,256}") -> str:
    """Validate concrete provider or native identity without changing its spelling."""
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        raise ValueError(UNSUPPORTED)
    return value


def native_cloud_nodes(plan: Mapping[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """Read the public planned-node payload, retaining its native reference names."""
    result = []
    for address, resource in plan.get("resources", {}).items():
        if resource.get("resource_type") != "node":
            continue
        payload = resource["payload"]
        runtime = payload.get("spec", {}).get("node", {}).get("runtime")
        if runtime is None:
            continue
        if not isinstance(runtime, dict):
            raise ValueError(UNSUPPORTED)
        authorities = records(runtime.get("identity_authorities", []))
        applications = records(runtime.get("platform_applications", []))
        if authorities or applications:
            result.append((str(address), token(payload.get("node_name", payload.get("name"))), runtime))
    return result


def cloud_only_node_addresses(plan: Mapping[str, Any]) -> frozenset[str]:
    """A cloud declaration with no authored guest or substrate demand needs no VM.

    Keep its native node identity for cloud readback. Any OS, image, hardware,
    topology, guest composition or substrate constraint keeps the ordinary
    workload path; no declared guest effect is discarded by this projection.
    """
    result = set()
    nodes = native_cloud_nodes(plan)
    attached = _attached_workloads(nodes)
    for address, name, _runtime in nodes:
        payload = plan["resources"][address]["payload"]
        if (
            f"nodes.{name}" not in attached
            and not _has_guest_shape(payload)
            and not _has_guest_relations(plan, address)
        ):
            result.add(address)
    return frozenset(result)


def _attached_workloads(nodes: list[tuple[str, str, dict[str, Any]]]) -> set[str]:
    """An explicit attached identity keeps its workload on the guest path."""
    return {
        use.get("workload_ref")
        for _address, _name, runtime in nodes
        for authority in runtime.get("identity_authorities", [])
        for use in authority.get("identity_uses", [])
        if use.get("mode") == "attached"
    }


def _has_guest_shape(payload: dict[str, Any]) -> bool:
    """OS, hardware, topology and infrastructure declarations must retain a guest."""
    spec = payload["spec"]
    return (
        any(
            payload.get(key)
            for key in (
                "os_family",
                "os_distribution",
                "os_version",
                "architecture",
                "network_namespace_target",
                "domain_topology",
            )
        )
        or payload.get("count") not in (None, 1)
        or bool(spec.get("infrastructure"))
        or any(value for key, value in spec["node"].items() if key not in {"type", "description", "runtime"})
    )


def _has_guest_relations(plan: Mapping[str, Any], address: str) -> bool:
    """Keep substrate constraints and target placements on their original guest."""
    return any(
        row.get("address") == address and (row.get("posture") != "open" or row.get("value_domain") is not None)
        for row in plan.get("realization_constraints", [])
    ) or any(
        row.get("payload", {}).get("target_address") == address
        for row in plan["resources"].values()
        if row.get("resource_type") != "node"
    )


def selected_secret_payloads(plan: Mapping[str, Any], result: RuntimePlan, concerns: Sequence[str]) -> dict[str, bytes]:
    """Payload omission is open; an explicit native Content reference remains binding."""
    if not result.secret_payloads:
        return {}
    if "runtime-platform-applications" not in concerns:
        raise ValueError(UNSUPPORTED)
    slots = {}
    for ref, version in _secret_versions(plan):
        if ref in slots:
            raise ValueError(UNSUPPORTED)
        slots[ref] = version
    selected = {}
    for value in result.secret_payloads:
        slot = slots.get(value.version_ref)
        if slot is None or slot.get("payload_content_ref"):
            raise ValueError(UNSUPPORTED)
        selected[value.version_ref] = value.value.encode("utf-8")
    return selected


def _secret_versions(plan: Mapping[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Retain each original native version identity while enumerating payload slots."""
    for _address, name, runtime in native_cloud_nodes(plan):
        for application in records(runtime.get("platform_applications", [])):
            prefix = f"nodes.{name}.runtime.platform_applications.{application['platform_application_id']}"
            yield from _application_versions(prefix, application)


def _application_versions(prefix: str, application: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Enumerate nested versions without flattening or renaming their declarations."""
    for secret in records(application.get("secrets", [])):
        for version in records(secret.get("versions", [])):
            ref = f"{prefix}.secrets.{secret['secret_id']}.versions.{version['version_id']}"
            yield ref, version
