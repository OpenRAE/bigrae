#!/usr/bin/env python3
"""Read host facts without changing disks, services, ownership, or credentials."""

from __future__ import annotations

import contextlib
import grp
import hashlib
import json
import os
import platform
import pwd
import re
import shutil
import subprocess  # nosec B404 - runs only literal tool names with argument lists, never a shell
from pathlib import Path

Node = dict[str, object]
OPENBAO_DEDICATED_ID = 64320

# These are mount points whose backing is inspected, never temporary-file destinations.
PATHS = (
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

# Environment, unit, and registry inputs that would change RKE2 outside the managed configuration.
FOREIGN_RKE2_INPUTS = (
    "/etc/default/rke2-server",
    "/etc/sysconfig/rke2-server",
    "/etc/systemd/system/rke2-server.service",
    "/run/systemd/system/rke2-server.service",
    "/run/systemd/system/rke2-server.service.d",
    "/etc/rancher/rke2/config.yaml.d",
    "/etc/rancher/rke2/registries.yaml",
)
REQUIRED_TOOLS = ("nft", "iptables", "conntrack", "cryptsetup", "zstd", "tar", "ip", "arping")


def command(*argv: str) -> str:
    """Use literal tools and structured arguments; raw failures remain private."""
    return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=30).stdout  # nosec B603


def leaves(node: Node, prefix: tuple[str, ...] = ()) -> list[list[str]]:
    """Enumerate every ancestry branch; mixed plaintext backing must be visible."""
    chain = (*prefix, node["type"])
    if node.get("fstype") == "crypto_LUKS":
        chain = (*chain, "crypto_LUKS")
    if node.get("children"):
        return [path for child in node["children"] for path in leaves(child, chain)]
    return [list(chain)]


def backing(path: str) -> list[list[str]]:
    """Read backing-device ancestry for an existing path, including a swap file."""
    mount = json.loads(command("findmnt", "--json", "--target", path, "--output", "SOURCE,FSTYPE"))["filesystems"][0]
    if mount["fstype"] == "tmpfs":
        return [["tmpfs"]]
    source = mount["source"].split("[", 1)[0]
    return device_backing(source)


def device_backing(source: str) -> list[list[str]]:
    """Read the ancestry of a block device from the device to each whole disk."""
    if re.fullmatch(r"/dev/rbd\d+(?:p\d+)?", source):
        return [["rbd"]]
    nodes = json.loads(
        command("lsblk", "--json", "--inverse", "--paths", "--output", "NAME,TYPE,FSTYPE,SERIAL", "--", source)
    )["blockdevices"]
    return [path for node in nodes for path in leaves(node)]


def flatten(nodes: list[Node]) -> list[Node]:
    """List each block device node and all of its children in one sequence."""
    result = []
    pending = list(reversed(nodes))
    while pending:
        node = pending.pop()
        result.append(node)
        pending.extend(reversed(node.get("children", [])))
    return result


def swap_entries(text: str) -> list[dict[str, str]]:
    """Parse the kernel swap table; the kernel escapes a space in a path as \\040."""
    return [
        {"name": fields[0].replace("\\040", " "), "type": fields[1]}
        for fields in (line.split() for line in text.splitlines()[1:])
        if fields
    ]


def _clean_children(nodes: list[Node]) -> list[Node]:
    """Normalize child mountpoints so encrypted OSD mappers carry clean lists."""
    for item in nodes:
        item["mountpoints"] = [value for value in item.get("mountpoints", []) if value]
        if item.get("children"):
            item["children"] = _clean_children(item["children"])
    return nodes


_CRYPTO_LUKS = "crypto_LUKS"


def _is_raw_disk_luks(disk: Node) -> bool:
    """Check whether a whole disk carries a direct LUKS header."""
    if disk.get("fstype") == _CRYPTO_LUKS:
        return True
    signatures = disk.get("signatures") or []
    return any(isinstance(sig, dict) and sig.get("type") == _CRYPTO_LUKS for sig in signatures)


def _ceph_lvm_child(disk: Node) -> Node | None:
    """Return the single Ceph LVM logical volume child when present on a whole disk."""
    children = disk.get("children", [])
    if disk.get("fstype") != "LVM2_member" or len(children) != 1:
        return None
    child = children[0]
    if child.get("type") == "lvm" and str(child.get("name", "")).startswith("ceph--"):
        return child
    return None


def _populate_disk_luks_uuid(disk: Node) -> None:
    """Populate luks_uuid when a whole disk or its Ceph LVM child holds a LUKS header."""
    if disk["type"] != "disk":
        return
    if _is_raw_disk_luks(disk):
        disk["luks_uuid"] = command("cryptsetup", "luksUUID", "--", "/dev/" + disk["name"]).strip()
        return
    lvm_node = _ceph_lvm_child(disk)
    if lvm_node is None:
        return
    lvm_path = "/dev/mapper/" + str(lvm_node["name"])
    is_lv_luks = subprocess.run(  # nosec B603
        ("cryptsetup", "isLuks", "--", lvm_path),
        check=False,
        capture_output=True,
        timeout=15,
    )
    if is_lv_luks.returncode == 0:
        lvm_node["fstype"] = _CRYPTO_LUKS
        disk["luks_uuid"] = command("cryptsetup", "luksUUID", "--", lvm_path).strip()


def disk_inventory() -> list[Node]:
    """Only whole disks carry readable signatures; an empty optical drive has no medium."""
    disks = json.loads(command("lsblk", "--json", "--output", "NAME,TYPE,SERIAL,FSTYPE,MOUNTPOINTS"))["blockdevices"]
    for disk in disks:
        disk["mountpoints"] = [value for value in disk.get("mountpoints", []) if value]
        disk["children"] = _clean_children(disk.get("children", []))
        disk["signatures"] = (
            json.loads(command("wipefs", "--json", "--no-act", "--", "/dev/" + disk["name"])).get("signatures", [])
            if disk["type"] == "disk"
            else None
        )
        _populate_disk_luks_uuid(disk)
    return disks


def unit_drop_ins(directory: Path) -> dict[str, str | None] | None:
    """Digest each regular drop-in file; a link or other entry has no digest."""
    if directory.is_symlink():
        return None
    if not directory.exists():
        return {}
    return {
        entry.name: hashlib.sha256(entry.read_bytes()).hexdigest()
        if entry.is_file() and not entry.is_symlink()
        else None
        for entry in directory.iterdir()
    }


def interfaces() -> list[Node]:
    """Report each interface with its MTU and IPv4 addresses."""
    return [
        {
            "name": item["ifname"],
            "mtu": item["mtu"],
            "addresses": [address["local"] for address in item["addr_info"] if address["family"] == "inet"],
        }
        for item in json.loads(command("ip", "-json", "address", "show"))
    ]


def rke2_facts() -> dict[str, object]:
    """Report retained RKE2 state and any RKE2 input that the bootstrap does not manage."""
    member = Path("/var/lib/rancher/rke2/server/db/etcd/member")
    installed = ("/var/lib/rancher/rke2", "/etc/rancher/rke2/config.yaml", "/usr/local/bin/rke2")
    return {
        "rke2_present": any(Path(path).exists() for path in installed),
        "token_present": Path("/var/lib/rancher/rke2/server/token").is_file(),
        "cluster_initialized": (member / "snap/db").is_file() and any((member / "wal").glob("*.wal")),
        "rke2_unit_drop_ins": unit_drop_ins(Path("/etc/systemd/system/rke2-server.service.d")),
        "foreign_rke2_inputs": any(Path(path).exists() or Path(path).is_symlink() for path in FOREIGN_RKE2_INPUTS),
    }


def principal_owners(target_id: int) -> dict[str, list[str]]:
    """Report all local and NSS user or group names claiming the dedicated OpenBao numeric identity."""
    uid_names = {entry.pw_name for entry in pwd.getpwall() if entry.pw_uid == target_id}
    with contextlib.suppress(KeyError):
        uid_names.add(pwd.getpwuid(target_id).pw_name)
    gid_names = {entry.gr_name for entry in grp.getgrall() if entry.gr_gid == target_id}
    with contextlib.suppress(KeyError):
        gid_names.add(grp.getgrgid(target_id).gr_name)
    return {
        "openbao_uid_principals": sorted(uid_names),
        "openbao_gid_principals": sorted(gid_names),
    }


def observe() -> dict[str, object]:
    """Report only custody and readiness facts; never read token or key files."""
    os_release = {
        key: value.strip('"')
        for key, value in (
            line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line
        )
    }
    root = json.loads(command("findmnt", "--json", "--target", "/", "--output", "SOURCE"))["filesystems"][0]["source"]
    ancestors = flatten(
        json.loads(command("lsblk", "--json", "--inverse", "--output", "TYPE,SERIAL", "--", root))["blockdevices"]
    )
    owner = Path("/etc/bigrae/foundation-owner.json")
    openbao_owner = Path("/etc/bigrae/openbao-storage-owner.json")
    var_lib_stats = os.statvfs("/var/lib")
    swaps = swap_entries(Path("/proc/swaps").read_text())
    return {
        "hardware_id": Path("/sys/class/dmi/id/product_uuid").read_text().strip(),
        "os_id": os_release["ID"],
        "os_version": os_release["VERSION_ID"],
        "architecture": platform.machine(),
        "boot_serials": sorted({item["serial"] for item in ancestors if item["type"] == "disk"}),
        "sensitive_paths": {path: backing(path) for path in PATHS},
        "swap_paths": [
            backing(item["name"]) if item["type"] == "file" else device_backing(item["name"]) for item in swaps
        ],
        "nested_mounts": {
            item["target"]: backing(item["target"])
            for item in json.loads(command("findmnt", "--json", "--list", "--output", "TARGET"))["filesystems"]
            if any(item["target"].startswith(path + "/") for path in PATHS if path != "/")
        },
        "disks": disk_inventory(),
        "interfaces": interfaces(),
        "machine_id": Path("/etc/machine-id").read_text().strip(),
        "owner": json.loads(owner.read_text()) if owner.exists() else None,
        "var_lib_free_bytes": var_lib_stats.f_bavail * var_lib_stats.f_frsize,
        "openbao_owner": json.loads(openbao_owner.read_text()) if openbao_owner.exists() else None,
        "openbao_raft_initialized": Path("/var/lib/bigrae/openbao/data/raft/raft.db").is_file(),
        **principal_owners(OPENBAO_DEDICATED_ID),
        **rke2_facts(),
        "kernel": platform.release(),
        "clock_synced": command("timedatectl", "show", "--property=NTPSynchronized", "--value").strip() == "yes",
        "tools_ready": all(shutil.which(tool) for tool in REQUIRED_TOOLS),
    }


if __name__ == "__main__":
    print(json.dumps(observe()))
