"""Admit observed physical identity before any dedicated foundation effects."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from ipaddress import IPv4Address

from installation.onprem_inventory import PlatformHost
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_config import RKE2_FIREWALL_DEPENDENCY

# These are mount points whose backing is inspected, never temporary-file destinations.
SENSITIVE_PATHS = (
    "/",
    "/var/lib",
    "/var/log",
    "/etc",
    "/usr/local",
    "/root",
    "/home",
    "/tmp",  # noqa: S108  # nosec B108 - a read-only mount point name, not a file path
    "/var/tmp",  # noqa: S108  # nosec B108 - a read-only mount point name, not a file path
)


def _encrypted(chains: object) -> bool:
    """Every physical backing path must cross LUKS, or be memory-only."""
    return (
        isinstance(chains, list)
        and bool(chains)
        and all(
            isinstance(chain, list)
            and (chain == ["tmpfs"] or ("crypt" in chain and "crypto_LUKS" in chain and chain[-1] == "disk"))
            for chain in chains
        )
    )


def _verify_data_disk(host: PlatformHost, observed: Mapping[str, object]) -> None:
    """Require exactly one unused, unformatted whole disk with the reserved serial."""
    disks = observed.get("disks")
    matches = (
        [disk for disk in disks if isinstance(disk, dict) and disk.get("serial") == host.data_disk_serial]
        if isinstance(disks, list)
        else []
    )
    if len(matches) != 1 or any(
        matches[0].get(key) != value
        for key, value in (
            ("type", "disk"),
            ("fstype", None),
            ("mountpoints", []),
            ("children", []),
            ("signatures", []),
        )
    ):
        raise DeploymentInputError("reserved platform data disk is missing, ambiguous, or in use")


def verify_host(host: PlatformHost, observed: Mapping[str, object], *, installation_id: str, mtu: int) -> None:
    """Fail with value-free errors; observations never authorize formatting."""
    expected = {
        "hardware_id": host.hardware_id,
        "os_id": "ubuntu",
        "os_version": "24.04",
        "architecture": "x86_64",
        "boot_serials": [host.boot_disk_serial],
    }
    if any(observed.get(key) != value for key, value in expected.items()):
        raise DeploymentInputError("platform host identity, operating system, or boot disk does not match")
    managed = {"bigrae.conf": hashlib.sha256(RKE2_FIREWALL_DEPENDENCY.encode()).hexdigest()}
    drop_ins = observed.get("rke2_unit_drop_ins")
    if observed.get("foreign_rke2_inputs") is not False or drop_ins not in ({}, managed):
        raise DeploymentInputError("unmanaged RKE2 environment, registry, or service overrides are present")
    if observed.get("token_present") is True and observed.get("cluster_initialized") is not True:
        raise DeploymentInputError("retained RKE2 credentials without datastore state require recovery")
    kernel = re.match(r"^(\d+)\.(\d+)\.", str(observed.get("kernel", "")))
    if (
        observed.get("clock_synced") is not True
        or observed.get("tools_ready") is not True
        or kernel is None
        or tuple(map(int, kernel.groups())) < (6, 8)
    ):
        raise DeploymentInputError("platform host prerequisites or synchronized time are unavailable")
    paths = observed.get("sensitive_paths")
    swap = observed.get("swap_paths")
    nested = observed.get("nested_mounts")
    if (
        not isinstance(paths, dict)
        or set(paths) != set(SENSITIVE_PATHS)
        or not all(_encrypted(value) for value in paths.values())
        or not isinstance(swap, list)
        or not all(_encrypted(value) for value in swap)
        or not isinstance(nested, dict)
        or not all(_encrypted(value) for value in nested.values())
    ):
        raise DeploymentInputError("persistent sensitive host paths or swap lack verified LUKS backing")
    _verify_data_disk(host, observed)
    interfaces = observed.get("interfaces")
    bindings = (
        [item for item in interfaces if isinstance(item, dict) and item.get("name") == host.platform_interface]
        if isinstance(interfaces, list)
        else []
    )
    if (
        len(bindings) != 1
        or str(host.platform_address) not in bindings[0].get("addresses", [])
        or bindings[0].get("mtu") != mtu
    ):
        raise DeploymentInputError("observed platform interface, address, or MTU does not match")
    owner = observed.get("owner")
    if owner is not None and owner != {"installation_id": installation_id, "hardware_id": host.hardware_id}:
        raise DeploymentInputError("platform host belongs to another installation")
    if observed.get("rke2_present") is not False and owner is None:
        raise DeploymentInputError("refusing to adopt existing unowned RKE2 state")
    machine_id = observed.get("machine_id")
    if not isinstance(machine_id, str) or len(machine_id) != 32 or any(c not in "0123456789abcdef" for c in machine_id):
        raise DeploymentInputError("platform host has no valid machine identity")


def verify_all_hosts(
    settings: OnpremSettings, observations: Mapping[str, Mapping[str, object]], *, installation_id: str
) -> None:
    """Require complete readback and independent installed machine identities."""
    hosts = settings.inventory.platform_hosts
    if settings.foundation is None or set(observations) != {host.name for host in hosts}:
        raise DeploymentInputError(
            "foundation requires complete typed inputs and three authenticated host observations"
        )
    for host in hosts:
        verify_host(host, observations[host.name], installation_id=installation_id, mtu=settings.foundation.mtu)
    if len({observations[host.name]["machine_id"] for host in hosts}) != 3:
        raise DeploymentInputError("platform hosts must have independent installed machine identities")


def _holds_vip(target: HostAccess, host: PlatformHost, vip: IPv4Address) -> bool:
    """A retained VIP is a /32 address on the declared platform interface."""
    links = json.loads(target.run(["ip", "-json", "address", "show", "dev", host.platform_interface]).stdout)
    return any(
        item.get("family") == "inet" and item.get("local") == str(vip) and item.get("prefixlen") == 32
        for link in links
        for item in link.get("addr_info", [])
    )


def verify_platform_routes(settings: OnpremSettings, access: Mapping[str, HostAccess], *, vip_retained: bool) -> None:
    """Require the declared common layer-two network and an initially vacant VIP."""
    vip = settings.network.platform_vip
    holders = 0
    for host in settings.inventory.platform_hosts:
        target = access[host.name]
        for address in [
            vip,
            *(peer.platform_address for peer in settings.inventory.platform_hosts if peer.name != host.name),
        ]:
            routes = json.loads(target.run(["ip", "-json", "route", "get", str(address)]).stdout)
            if address == vip and vip_retained and len(routes) == 1 and routes[0].get("type") == "local":
                # On a rerun, the kube-vip leader holds the retained VIP itself.
                if not _holds_vip(target, host, vip):
                    raise DeploymentInputError("the retained platform VIP is held outside its declared interface")
                holders += 1
                continue
            if (
                len(routes) != 1
                or routes[0].get("dev") != host.platform_interface
                or routes[0].get("prefsrc") != str(host.platform_address)
                or routes[0].get("gateway")
            ):
                raise DeploymentInputError("platform peers and VIP must use the declared direct layer-two interface")
        if not vip_retained:
            result = target.run(
                [
                    "arping",
                    "-D",
                    "-c",
                    "3",
                    "-w",
                    "3",
                    "-I",
                    host.platform_interface,
                    str(settings.network.platform_vip),
                ],
                check=False,
            )
            if result.returncode:
                raise DeploymentInputError("the initial platform VIP is already in use or cannot be checked")
    if holders > 1:
        raise DeploymentInputError("more than one platform host holds the retained VIP")
