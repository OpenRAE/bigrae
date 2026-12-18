"""Admit observed physical identity before any dedicated foundation effects."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from ipaddress import IPv4Address
from typing import NoReturn

from installation.onprem_inventory import PlatformHost
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_config import RKE2_FIREWALL_DEPENDENCY
from onprem_openbao_kube import OPENBAO_HOST_PRINCIPAL
from onprem_types import JsonObject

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


def _raise_invalid_data_disk() -> NoReturn:
    """Refuse a missing, ambiguous, or modified reserved platform data disk."""
    raise DeploymentInputError("reserved platform data disk is missing, ambiguous, or in use")


def _valid_crypt_leaves(nodes: object, *, require_active: bool = False) -> bool:
    """Verify at most one unmounted leaf dm-crypt child (or exactly one when active)."""
    if not isinstance(nodes, list):
        return False
    expected_len = len(nodes) == 1 if require_active else len(nodes) <= 1
    return expected_len and all(
        isinstance(child, dict)
        and child.get("type") == "crypt"
        and child.get("mountpoints") == []
        and not child.get("children")
        for child in nodes
    )


def _is_ceph_lvm_luks_child(children: object, *, require_active: bool) -> bool:
    """Verify a single unmounted Ceph LVM logical volume backed by LUKS dm-crypt."""
    if not isinstance(children, list) or len(children) != 1 or not isinstance(children[0], dict):
        return False
    lv = children[0]
    lv_identity_ok = lv.get("type") == "lvm" and str(lv.get("name", "")).startswith("ceph--")
    lv_crypto_ok = lv.get("fstype") == "crypto_LUKS" and lv.get("mountpoints") == []
    return lv_identity_ok and lv_crypto_ok and _valid_crypt_leaves(lv.get("children"), require_active=require_active)


def is_ceph_luks_osd_disk(disk: Mapping[str, object], *, require_active: bool = False) -> bool:
    """Verify an unmounted whole disk backed by raw LUKS dm-crypt or Ceph LVM LUKS dm-crypt."""
    luks_uuid = disk.get("luks_uuid")
    if disk.get("type") != "disk" or disk.get("mountpoints") != [] or not isinstance(luks_uuid, str) or not luks_uuid:
        return False
    children = disk.get("children")
    fstype = disk.get("fstype")
    result = False
    if fstype == "crypto_LUKS":
        result = _valid_crypt_leaves(children, require_active=require_active)
    elif fstype == "LVM2_member":
        result = _is_ceph_lvm_luks_child(children, require_active=require_active)
    return result


def _retained_ceph_disk_matches(
    host: PlatformHost,
    disk: Mapping[str, object],
    observed: Mapping[str, object],
    retained: Mapping[str, object],
    installation_id: str,
) -> bool:
    """Admit a LUKS-encrypted Ceph OSD disk only when it matches retained custody and carries no host mount."""
    boot_serials = observed.get("boot_serials")
    return (
        retained.get("installation_id") == installation_id
        and retained.get("hardware_id") == host.hardware_id
        and retained.get("data_disk_serial") == host.data_disk_serial
        and isinstance(boot_serials, list)
        and host.data_disk_serial not in boot_serials
        and disk.get("luks_uuid") == retained.get("luks_uuid")
        and is_ceph_luks_osd_disk(disk)
    )


def _in_progress_ceph_disk_matches(
    host: PlatformHost,
    disk: Mapping[str, object],
    observed: Mapping[str, object],
    installation_id: str,
) -> bool:
    """Admit an unmounted LUKS OSD disk when resuming an interrupted confirmed storage bootstrap."""
    boot_serials = observed.get("boot_serials")
    return (
        observed.get("owner") == {"installation_id": installation_id, "hardware_id": host.hardware_id}
        and isinstance(boot_serials, list)
        and host.data_disk_serial not in boot_serials
        and is_ceph_luks_osd_disk(disk)
    )


def _verify_data_disk(
    host: PlatformHost,
    observed: Mapping[str, object],
    *,
    installation_id: str = "",
    retained_disk: Mapping[str, object] | None = None,
    allow_confirmed_luks_resume: bool = False,
) -> None:
    """Require one unused raw whole disk, or the exact retained LUKS-encrypted Ceph OSD disk."""
    disks = observed.get("disks")
    matches = (
        [disk for disk in disks if isinstance(disk, dict) and disk.get("serial") == host.data_disk_serial]
        if isinstance(disks, list)
        else []
    )
    if len(matches) != 1:
        _raise_invalid_data_disk()
    disk = matches[0]
    if retained_disk is not None:
        if _retained_ceph_disk_matches(host, disk, observed, retained_disk, installation_id):
            return
        _raise_invalid_data_disk()
    if allow_confirmed_luks_resume and _in_progress_ceph_disk_matches(host, disk, observed, installation_id):
        return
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
        _raise_invalid_data_disk()


def _verify_identity(host: PlatformHost, observed: Mapping[str, object]) -> None:
    """Require the declared hardware, operating system, architecture, and boot disk."""
    expected = {
        "hardware_id": host.hardware_id,
        "os_id": "ubuntu",
        "os_version": "24.04",
        "architecture": "x86_64",
        "boot_serials": [host.boot_disk_serial],
    }
    if any(observed.get(key) != value for key, value in expected.items()):
        raise DeploymentInputError("platform host identity, operating system, or boot disk does not match")


def _verify_rke2_inputs(observed: Mapping[str, object]) -> None:
    """Refuse unmanaged RKE2 overrides and retained credentials without datastore state."""
    managed = {"bigrae.conf": hashlib.sha256(RKE2_FIREWALL_DEPENDENCY.encode()).hexdigest()}
    if observed.get("foreign_rke2_inputs") is not False or observed.get("rke2_unit_drop_ins") not in ({}, managed):
        raise DeploymentInputError("unmanaged RKE2 environment, registry, or service overrides are present")
    if observed.get("token_present") is True and observed.get("cluster_initialized") is not True:
        raise DeploymentInputError("retained RKE2 credentials without datastore state require recovery")


def _verify_prerequisites(observed: Mapping[str, object]) -> None:
    """Require synchronized time, the host tools, and a kernel at version 6.8 or later."""
    kernel = re.match(r"^(\d+)\.(\d+)\.", str(observed.get("kernel", "")))
    supported = kernel is not None and tuple(map(int, kernel.groups())) >= (6, 8)
    if not supported or observed.get("clock_synced") is not True or observed.get("tools_ready") is not True:
        raise DeploymentInputError("platform host prerequisites or synchronized time are unavailable")


_KUBELET_CSI_PREFIXES = ("/var/lib/kubelet/plugins/", "/var/lib/kubelet/pods/")


def _is_allowed_kubelet_rbd_mount(target: object, chains: object, *, allow_kubelet_rbd: bool) -> bool:
    """Admit kubelet CSI RBD mounts only when storage RBD mount allowance is enabled."""
    if not allow_kubelet_rbd or not isinstance(target, str):
        return False
    return target.startswith(_KUBELET_CSI_PREFIXES) and chains == [["rbd"]]


def _verify_encryption(observed: Mapping[str, object], *, allow_kubelet_rbd: bool = False) -> None:
    """Require LUKS backing for every sensitive path, every nested mount, and all swap."""
    paths = observed.get("sensitive_paths")
    swap = observed.get("swap_paths")
    nested = observed.get("nested_mounts")
    complete = (
        isinstance(paths, dict)
        and set(paths) == set(SENSITIVE_PATHS)
        and isinstance(swap, list)
        and isinstance(nested, dict)
    )
    if not complete or not all(_encrypted(value) for value in [*paths.values(), *swap]):
        raise DeploymentInputError("persistent sensitive host paths or swap lack verified LUKS backing")
    for target, chains in nested.items():
        if _is_allowed_kubelet_rbd_mount(target, chains, allow_kubelet_rbd=allow_kubelet_rbd):
            continue
        if not _encrypted(chains):
            raise DeploymentInputError("persistent sensitive host paths or swap lack verified LUKS backing")


def _verify_platform_interface(host: PlatformHost, observed: Mapping[str, object], mtu: int) -> None:
    """Require one declared platform interface with the declared address and MTU."""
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


def _verify_ownership(host: PlatformHost, observed: Mapping[str, object], installation_id: str) -> None:
    """Refuse a host that another installation owns, or that holds unowned RKE2 state."""
    owner = observed.get("owner")
    if owner is not None and owner != {"installation_id": installation_id, "hardware_id": host.hardware_id}:
        raise DeploymentInputError("platform host belongs to another installation")
    if observed.get("rke2_present") is not False and owner is None:
        raise DeploymentInputError("refusing to adopt existing unowned RKE2 state")


def _verify_machine_id(observed: Mapping[str, object]) -> None:
    """Require a 32-character lowercase hexadecimal installed machine identity."""
    machine_id = observed.get("machine_id")
    if not isinstance(machine_id, str) or re.fullmatch(r"[0-9a-f]{32}", machine_id) is None:
        raise DeploymentInputError("platform host has no valid machine identity")


def verify_host(
    host: PlatformHost,
    observed: Mapping[str, object],
    *,
    installation_id: str,
    mtu: int,
    retained_disks: Mapping[str, Mapping[str, object]] | None = None,
    allow_confirmed_luks_resume: bool = False,
    require_unused_data_disk: bool = True,
) -> None:
    """Fail with value-free errors; observations never authorize formatting."""
    _verify_identity(host, observed)
    _verify_rke2_inputs(observed)
    _verify_prerequisites(observed)
    retained = (retained_disks or {}).get(host.name)
    if require_unused_data_disk:
        _verify_data_disk(
            host,
            observed,
            installation_id=installation_id,
            retained_disk=retained,
            allow_confirmed_luks_resume=allow_confirmed_luks_resume,
        )
    _verify_encryption(observed, allow_kubelet_rbd=(retained is not None or not require_unused_data_disk))
    _verify_platform_interface(host, observed, mtu)
    _verify_ownership(host, observed, installation_id)
    _verify_machine_id(observed)


def verify_all_hosts(
    settings: OnpremSettings,
    observations: Mapping[str, Mapping[str, object]],
    *,
    installation_id: str,
    retained_disks: Mapping[str, Mapping[str, object]] | None = None,
    allow_confirmed_luks_resume: bool = False,
    require_unused_data_disk: bool = True,
) -> None:
    """Require complete readback and independent installed machine identities."""
    hosts = settings.inventory.platform_hosts
    if settings.foundation is None or set(observations) != {host.name for host in hosts}:
        raise DeploymentInputError(
            "foundation requires complete typed inputs and three authenticated host observations"
        )
    for host in hosts:
        verify_host(
            host,
            observations[host.name],
            installation_id=installation_id,
            mtu=settings.foundation.mtu,
            retained_disks=retained_disks,
            allow_confirmed_luks_resume=allow_confirmed_luks_resume,
            require_unused_data_disk=require_unused_data_disk,
        )
    if len({observations[host.name]["machine_id"] for host in hosts}) != 3:
        raise DeploymentInputError("platform hosts must have independent installed machine identities")


def _verify_openbao_principal_reservation(observed: Mapping[str, object]) -> None:
    """Require the dedicated OpenBao host UID and GID to be unassigned or reserved solely for bigrae-openbao."""
    uid_principals = observed.get("openbao_uid_principals")
    gid_principals = observed.get("openbao_gid_principals")
    if (
        not isinstance(uid_principals, list)
        or not isinstance(gid_principals, list)
        or any(
            not isinstance(item, str) or item != OPENBAO_HOST_PRINCIPAL for item in (*uid_principals, *gid_principals)
        )
    ):
        raise DeploymentInputError(
            "OpenBao dedicated storage UID or GID is unavailable or assigned to another host principal"
        )


def _verify_single_openbao_host(
    host: PlatformHost,
    ordinal: int,
    observed: Mapping[str, object],
    *,
    installation_id: str,
    required_fresh_bytes: int,
) -> None:
    """Verify P02 ownership, dedicated UID/GID availability, member claim, and encrypted free space on one host."""
    _verify_openbao_principal_reservation(observed)
    expected_foundation_owner = {"installation_id": installation_id, "hardware_id": host.hardware_id}
    if observed.get("owner") != expected_foundation_owner or observed.get("cluster_initialized") is not True:
        raise DeploymentInputError("OpenBao requires an initialized P02 platform cluster owned by this installation")
    expected_member_owner = {**expected_foundation_owner, "node_id": f"openbao-{ordinal}"}
    raft_present = observed.get("openbao_raft_initialized") is True
    member_owner = observed.get("openbao_owner")
    if member_owner is not None and member_owner != expected_member_owner:
        raise DeploymentInputError("OpenBao member storage ownership does not match this host or installation")
    if raft_present and member_owner is None:
        raise DeploymentInputError("refusing to adopt unowned OpenBao Raft state")
    free_bytes = observed.get("var_lib_free_bytes")
    needed = 2 * (1024**3) if raft_present else required_fresh_bytes
    if type(free_bytes) is not int or free_bytes < needed:
        raise DeploymentInputError("platform host lacks verified encrypted storage capacity for OpenBao")


def verify_openbao_hosts(
    settings: OnpremSettings, observations: Mapping[str, Mapping[str, object]], *, installation_id: str
) -> None:
    """Require an owned P02 cluster, LUKS-backed free storage capacity, and exact member volume ownership."""
    if settings.openbao is None:
        raise DeploymentInputError("OpenBao bootstrap requires explicit OpenBao settings")
    verify_all_hosts(
        settings,
        observations,
        installation_id=installation_id,
        require_unused_data_disk=False,
    )
    hosts = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
    required_fresh_bytes = (settings.openbao.data_size_gib + settings.openbao.audit_size_gib + 2) * (1024**3)
    for index, host in enumerate(hosts):
        _verify_single_openbao_host(
            host,
            index,
            observations[host.name],
            installation_id=installation_id,
            required_fresh_bytes=required_fresh_bytes,
        )


def _holds_vip(target: HostAccess, host: PlatformHost, vip: IPv4Address) -> bool:
    """A retained VIP is a /32 address on the declared platform interface."""
    links = json.loads(target.run(["ip", "-json", "address", "show", "dev", host.platform_interface]).stdout)
    return any(
        item.get("family") == "inet" and item.get("local") == str(vip) and item.get("prefixlen") == 32
        for link in links
        for item in link.get("addr_info", [])
    )


def _holds_retained_vip(target: HostAccess, host: PlatformHost, vip: IPv4Address, routes: list[JsonObject]) -> bool:
    """On a rerun, the kube-vip leader holds the retained VIP itself, on its declared interface."""
    if len(routes) != 1 or routes[0].get("type") != "local":
        return False
    if not _holds_vip(target, host, vip):
        raise DeploymentInputError("the retained platform VIP is held outside its declared interface")
    return True


def _verify_direct_route(host: PlatformHost, routes: list[JsonObject]) -> None:
    """Require one gateway-free route through the declared interface and source address."""
    if (
        len(routes) != 1
        or routes[0].get("dev") != host.platform_interface
        or routes[0].get("prefsrc") != str(host.platform_address)
        or routes[0].get("gateway")
    ):
        raise DeploymentInputError("platform peers and VIP must use the declared direct layer-two interface")


def _verify_vip_vacant(target: HostAccess, host: PlatformHost, vip: IPv4Address) -> None:
    """Use duplicate address detection to require that no host answers for the initial VIP."""
    result = target.run(
        ["arping", "-D", "-c", "3", "-w", "3", "-I", host.platform_interface, str(vip)],
        check=False,
    )
    if result.returncode:
        raise DeploymentInputError("the initial platform VIP is already in use or cannot be checked")


def verify_platform_routes(settings: OnpremSettings, access: Mapping[str, HostAccess], *, vip_retained: bool) -> None:
    """Require the declared common layer-two network and an initially vacant VIP."""
    vip = settings.network.platform_vip
    hosts = settings.inventory.platform_hosts
    holders = 0
    for host in hosts:
        target = access[host.name]
        peers = [peer.platform_address for peer in hosts if peer.name != host.name]
        for address in [vip, *peers]:
            routes = json.loads(target.run(["ip", "-json", "route", "get", str(address)]).stdout)
            if address == vip and vip_retained and _holds_retained_vip(target, host, vip, routes):
                holders += 1
                continue
            _verify_direct_route(host, routes)
        if not vip_retained:
            _verify_vip_vacant(target, host, vip)
    if holders > 1:
        raise DeploymentInputError("more than one platform host holds the retained VIP")
