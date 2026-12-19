"""Strict admission checks for standalone Proxmox VE range hosts before any effects."""

from __future__ import annotations

import re
from collections.abc import Mapping

from installation.onprem_inventory import RangeHost
from installation.settings_onprem import OnpremSettings, RangeSettings

from gcp_inputs import DeploymentInputError

RANGE_SENSITIVE_PATHS = (
    "/",
    "/etc/pve",
    "/var/lib",
    "/var/log",
    "/etc",
    "/usr/local",
    "/root",
    "/home",
    "/tmp",  # noqa: S108  # nosec B108 - read-only mount point name, not a file path
    "/var/tmp",  # noqa: S108  # nosec B108 - read-only mount point name, not a file path
)
_MACHINE_ID = re.compile(r"^[0-9a-f]{32}$")


def _encrypted(chains: object) -> bool:
    """Require LUKS dm-crypt backing (or tmpfs) for every backing chain."""
    return (
        isinstance(chains, list)
        and bool(chains)
        and all(
            isinstance(chain, list)
            and (chain == ["tmpfs"] or ("crypt" in chain and "crypto_LUKS" in chain and chain[-1] == "disk"))
            for chain in chains
        )
    )


def _verify_release_versions(
    observed: Mapping[str, object],
    expected_os_version: str | None,
    expected_proxmox_version: str | None,
) -> None:
    """Verify Debian and Proxmox versions against signed release pins."""
    pve_version = observed.get("pve_version")
    if not isinstance(pve_version, str) or not pve_version.strip():
        raise DeploymentInputError("range host has no observed Proxmox VE version")
    if expected_os_version is not None and str(observed.get("os_version", "")) != expected_os_version:
        raise DeploymentInputError("range host OS version does not match the signed release manifest")
    if expected_proxmox_version is not None:
        match = re.search(r"\bpve-manager/([^\s/]+)", pve_version)
        if match is None or match.group(1) != expected_proxmox_version:
            raise DeploymentInputError("range host Proxmox version does not match the signed release manifest")


def _verify_identity_and_versions(
    host: RangeHost,
    observed: Mapping[str, object],
    *,
    expected_os_version: str | None = None,
    expected_proxmox_version: str | None = None,
) -> None:
    """Verify hardware identity, pinned Debian/Proxmox versions, x86_64 architecture, KVM, clock, and tools."""
    expected = {
        "hardware_id": host.hardware_id,
        "os_id": "debian",
        "architecture": "x86_64",
        "boot_serials": [host.boot_disk_serial],
        "kvm_supported": True,
        "clock_synced": True,
        "tools_ready": True,
    }
    if any(observed.get(key) != value for key, value in expected.items()):
        raise DeploymentInputError("range host identity, OS, boot disk, KVM, clock, or tools do not match")
    _verify_release_versions(observed, expected_os_version, expected_proxmox_version)
    machine_id = observed.get("machine_id")
    if not isinstance(machine_id, str) or _MACHINE_ID.fullmatch(machine_id) is None:
        raise DeploymentInputError("range host has no valid machine identity")


def _verify_encryption(observed: Mapping[str, object]) -> None:
    """Require LUKS backing for boot, /etc/pve, logs, temp paths, swap, and nested mounts."""
    paths = observed.get("sensitive_paths")
    swap = observed.get("swap_paths")
    nested = observed.get("nested_mounts")
    complete = (
        isinstance(paths, dict)
        and set(paths) == set(RANGE_SENSITIVE_PATHS)
        and isinstance(swap, list)
        and isinstance(nested, dict)
    )
    if not complete or not all(_encrypted(value) for value in [*paths.values(), *swap, *nested.values()]):
        raise DeploymentInputError("range host persistent paths or swap lack verified LUKS backing")


def resolve_mirror_disks(host: RangeHost, observed: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """Resolve each declared mirror serial to exactly one observed whole disk."""
    disks = observed.get("disks")
    if not isinstance(disks, list):
        raise DeploymentInputError("range host disk observation is missing")
    resolved: dict[str, dict[str, object]] = {}
    for serial in host.data_disk_serials:
        matches = [disk for disk in disks if isinstance(disk, dict) and disk.get("serial") == serial]
        if len(matches) != 1:
            raise DeploymentInputError("range host mirror disk serial is missing or ambiguous")
        resolved[serial] = matches[0]
    return resolved


def _verify_mirror_pair(
    host: RangeHost,
    observed: Mapping[str, object],
    range_cfg: RangeSettings,
    *,
    installation_id: str,
    retained: Mapping[str, object] | None,
    confirm_disks: bool,
) -> None:
    """Require either two unused raw mirror disks (with confirmation) or an exact owned encrypted pool."""
    if len(host.data_disk_serials) != 2:
        raise DeploymentInputError("range host requires an exact two-disk mirror pair")
    by_serial = resolve_mirror_disks(host, observed)
    pools = observed.get("zfs_pools")
    existing_pool = pools.get(range_cfg.zfs_pool_name) if isinstance(pools, dict) else None
    if retained is not None:
        _verify_retained_pool(host, existing_pool, retained, range_cfg)
        return
    if existing_pool is not None:
        raise DeploymentInputError("refusing to adopt an existing unowned ZFS pool")
    if observed.get("owner") not in (None, {"installation_id": installation_id, "hardware_id": host.hardware_id}):
        raise DeploymentInputError("range host belongs to another installation")
    for serial in host.data_disk_serials:
        disk = by_serial[serial]
        if any(
            disk.get(key) != value
            for key, value in (
                ("type", "disk"),
                ("fstype", None),
                ("mountpoints", []),
                ("children", []),
                ("signatures", []),
            )
        ):
            raise DeploymentInputError("range host mirror disk is not raw and unused")
    if not confirm_disks:
        raise DeploymentInputError("initial ZFS mirror preparation requires explicit --confirm-disks")


def _verify_retained_pool(
    host: RangeHost,
    existing_pool: object,
    retained: Mapping[str, object],
    range_cfg: RangeSettings,
) -> None:
    """Require an existing encrypted, unlocked, online mirror matching retained GUID and serials."""
    if not isinstance(existing_pool, dict):
        raise DeploymentInputError("retained ZFS pool is missing; refusing automatic recreation")
    if (
        existing_pool.get("guid") != retained.get("pool_guid")
        or existing_pool.get("health") != "ONLINE"
        or existing_pool.get("encrypted") is not True
        or existing_pool.get("key_status") not in (None, "", "available")
        or existing_pool.get("encryption_root") != retained.get("encryption_root")
        or sorted(existing_pool.get("mirror_serials", [])) != sorted(host.data_disk_serials)
    ):
        raise DeploymentInputError("retained ZFS mirror identity, encryption, key status, or health check failed")
    avail_bytes = existing_pool.get("available_bytes")
    min_bytes = (range_cfg.reserve_storage_gib + range_cfg.min_free_storage_gib) * (1024**3)
    if type(avail_bytes) is not int or avail_bytes < min_bytes:
        raise DeploymentInputError("retained ZFS pool lacks required free storage headroom")


def _verify_placement_bounds(host: RangeHost, observed: Mapping[str, object], range_cfg: RangeSettings) -> None:
    """Require observed vCPU, memory, and boot disk capacity to cover declared limits plus reserves."""
    cap = observed.get("capacity")
    if not isinstance(cap, dict):
        raise DeploymentInputError("range host capacity observation is missing")
    total_vcpus = cap.get("total_vcpus")
    total_mem = cap.get("total_memory_gib")
    boot_free = cap.get("boot_free_gib")
    if (
        type(total_vcpus) is not int
        or type(total_mem) is not int
        or type(boot_free) is not int
        or host.vcpu_limit > total_vcpus - range_cfg.reserve_vcpu
        or host.memory_gib_limit > total_mem - range_cfg.reserve_memory_gib
        or boot_free < range_cfg.min_free_storage_gib
    ):
        raise DeploymentInputError("range host placement limits exceed observed capacity after reserves")


def _verify_transit_interface(host: RangeHost, observed: Mapping[str, object], mtu: int) -> None:
    """Require one declared transit interface carrying the declared IPv4 address and MTU."""
    interfaces = observed.get("interfaces")
    matches = (
        [item for item in interfaces if isinstance(item, dict) and item.get("name") == host.range_interface]
        if isinstance(interfaces, list)
        else []
    )
    if (
        len(matches) != 1
        or str(host.range_transit_address) not in matches[0].get("addresses", [])
        or matches[0].get("mtu") != mtu
    ):
        raise DeploymentInputError("observed range transit interface, address, or MTU does not match")


def _verify_ownership(host: RangeHost, observed: Mapping[str, object], installation_id: str) -> None:
    """Refuse hosts owned by another installation."""
    owner = observed.get("owner")
    if owner is not None and owner != {"installation_id": installation_id, "hardware_id": host.hardware_id}:
        raise DeploymentInputError("range host belongs to another installation")


def verify_range_host(
    host: RangeHost,
    observed: Mapping[str, object],
    range_cfg: RangeSettings,
    *,
    installation_id: str,
    retained: Mapping[str, object] | None = None,
    confirm_disks: bool = False,
    expected_versions: tuple[str | None, str | None] = (None, None),
) -> None:
    """Run all read-only admission checks on one range host before effects."""
    expected_os_version, expected_proxmox_version = expected_versions
    _verify_identity_and_versions(
        host,
        observed,
        expected_os_version=expected_os_version,
        expected_proxmox_version=expected_proxmox_version,
    )
    if retained is not None and str(observed.get("machine_id", "")) != str(retained.get("machine_id", "")):
        raise DeploymentInputError("range host machine identity changed since custody was recorded")
    _verify_encryption(observed)
    _verify_ownership(host, observed, installation_id)
    _verify_mirror_pair(
        host,
        observed,
        range_cfg,
        installation_id=installation_id,
        retained=retained,
        confirm_disks=confirm_disks,
    )
    _verify_placement_bounds(host, observed, range_cfg)
    _verify_transit_interface(host, observed, range_cfg.mtu)


def verify_all_range_hosts(
    settings: OnpremSettings,
    observations: Mapping[str, Mapping[str, object]],
    *,
    installation_id: str,
    retained_hosts: Mapping[str, Mapping[str, object]] | None = None,
    confirm_disks: bool = False,
    expected_os_version: str | None = None,
    expected_proxmox_version: str | None = None,
) -> None:
    """Require complete observations and independent machine identities across all range hosts."""
    range_cfg = settings.range_hosts
    hosts = settings.inventory.range_hosts
    if range_cfg is None or set(observations) != {host.name for host in hosts}:
        raise DeploymentInputError("range-host bootstrap requires complete settings and host observations")
    retained_map = retained_hosts or {}
    for host in hosts:
        verify_range_host(
            host,
            observations[host.name],
            range_cfg,
            installation_id=installation_id,
            retained=retained_map.get(host.name),
            confirm_disks=confirm_disks,
            expected_versions=(expected_os_version, expected_proxmox_version),
        )
    if len({observations[host.name]["machine_id"] for host in hosts}) != len(hosts):
        raise DeploymentInputError("range hosts must have independent installed machine identities")
