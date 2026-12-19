#!/usr/bin/env python3
"""Read-only observation run on one dedicated Proxmox range host over authenticated SSH."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess  # nosec B404 - runs only literal tool names with argument lists, never a shell
from pathlib import Path

Node = dict[str, object]

SENSITIVE_PATHS = (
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
REQUIRED_TOOLS = ("zpool", "zfs", "pvesh", "pveum", "pvesm", "wipefs", "findmnt", "lsblk")
_DEV_PREFIX = "/dev/"
OWNER_PATH = Path("/etc/bigrae/range-host-owner.json")


def _command(*argv: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run one fixed read-only command with literal arguments."""
    return subprocess.run(argv, check=check, capture_output=True, text=True, timeout=30)  # nosec B603


def _leaves(node: Node, prefix: tuple[str, ...] = ()) -> list[list[str]]:
    """Enumerate every ancestry branch independently so plaintext leaves stay visible."""
    chain = (*prefix, str(node["type"]))
    if node.get("fstype") == "crypto_LUKS":
        chain = (*chain, "crypto_LUKS")
    children = node.get("children") or []
    if isinstance(children, list) and children:
        return [path for child in children if isinstance(child, dict) for path in _leaves(child, chain)]
    return [list(chain)]


def _device_backing(source: str) -> list[list[str]]:
    """Read block-device inverse ancestry branches from device to each whole disk."""
    raw = _command(
        "lsblk", "--json", "--inverse", "--paths", "--output", "NAME,TYPE,FSTYPE,SERIAL", "--", source
    ).stdout
    nodes = json.loads(raw)["blockdevices"]
    return [path for node in nodes if isinstance(node, dict) for path in _leaves(node)]


def _backing(path: str) -> list[list[str]]:
    """Read backing-device ancestry for one existing mount target or file."""
    mount = json.loads(_command("findmnt", "--json", "--target", path, "--output", "SOURCE,FSTYPE").stdout)[
        "filesystems"
    ][0]
    if mount["fstype"] == "tmpfs":
        return [["tmpfs"]]
    if path == "/etc/pve" and mount["fstype"] in ("fuse", "fuse.pmxcfs"):
        return _backing("/var/lib/pve-cluster")
    source = str(mount["source"]).split("[", 1)[0]
    return _device_backing(source)


def _swap_entries(text: str) -> list[dict[str, str]]:
    """Parse /proc/swaps; the kernel escapes spaces in paths as \\040."""
    return [
        {"name": fields[0].replace("\\040", " "), "type": fields[1]}
        for fields in (line.split() for line in text.splitlines()[1:])
        if fields
    ]


def _nested_mounts() -> dict[str, list[list[str]]]:
    """Enumerate every nested mount target under SENSITIVE_PATHS with its ancestry branches."""
    filesystems = json.loads(_command("findmnt", "--json", "--list", "--output", "TARGET").stdout)["filesystems"]
    result: dict[str, list[list[str]]] = {}
    for item in filesystems:
        target = str(item["target"])
        if any(target.startswith(prefix + "/") for prefix in SENSITIVE_PATHS if prefix != "/"):
            result[target] = _backing(target)
    return result


def _clean_children(nodes: list[Node]) -> list[Node]:
    """Normalize child mountpoint lists recursively."""
    for item in nodes:
        item["mountpoints"] = [value for value in (item.get("mountpoints") or []) if value]
        children = item.get("children")
        if isinstance(children, list) and children:
            item["children"] = _clean_children(children)
    return nodes


def _by_id_map() -> dict[str, list[str]]:
    """Map resolved /dev/<kname> device paths to persistent /dev/disk/by-id aliases."""
    by_id = Path("/dev/disk/by-id")
    mapping: dict[str, list[str]] = {}
    if not by_id.is_dir():
        return mapping
    for entry in sorted(by_id.iterdir()):
        if entry.is_symlink() and not entry.name.startswith("wwn-"):
            target = os.path.realpath(entry)
            mapping.setdefault(target, []).append(str(entry))
    return mapping


def _disk_inventory() -> list[Node]:
    """Collect whole-disk inventory including real wipefs signatures and persistent by-id paths."""
    disks = json.loads(_command("lsblk", "--json", "--output", "NAME,TYPE,SERIAL,FSTYPE,MOUNTPOINTS").stdout)[
        "blockdevices"
    ]
    by_id = _by_id_map()
    result: list[Node] = []
    for disk in disks:
        if disk.get("type") != "disk":
            continue
        dev_path = _DEV_PREFIX + str(disk["name"])
        disk["mountpoints"] = [value for value in (disk.get("mountpoints") or []) if value]
        disk["children"] = _clean_children(list(disk.get("children") or []))
        wipe_raw = _command("wipefs", "--json", "--no-act", "--", dev_path).stdout
        disk["signatures"] = json.loads(wipe_raw).get("signatures", [])
        disk["by_id_paths"] = by_id.get(os.path.realpath(dev_path), [])
        result.append(disk)
    return result


def _boot_serials() -> list[str]:
    """Return distinct disk serials backing the root filesystem."""
    root = json.loads(_command("findmnt", "--json", "--target", "/", "--output", "SOURCE").stdout)["filesystems"][0][
        "source"
    ]
    nodes = json.loads(_command("lsblk", "--json", "--inverse", "--output", "TYPE,SERIAL", "--", str(root)).stdout)[
        "blockdevices"
    ]
    found: set[str] = set()
    pending = list(nodes)
    while pending:
        node = pending.pop()
        if node.get("type") == "disk" and node.get("serial"):
            found.add(str(node["serial"]))
        for child in node.get("children") or []:
            if isinstance(child, dict):
                pending.append(child)
    return sorted(found)


def _interfaces() -> list[Node]:
    """Report each interface with its MTU and IPv4 addresses."""
    return [
        {
            "name": item["ifname"],
            "mtu": item["mtu"],
            "addresses": [address["local"] for address in item["addr_info"] if address["family"] == "inet"],
        }
        for item in json.loads(_command("ip", "-json", "address", "show").stdout)
    ]


def _find_disk_serial_in_tree(nodes: list[object]) -> str | None:
    """Walk an lsblk JSON tree and return the first whole-disk serial found."""
    pending = list(nodes)
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        if node.get("type") == "disk" and node.get("serial"):
            return str(node["serial"])
        children = node.get("children")
        if isinstance(children, list):
            pending.extend(children)
    return None


def _resolve_member_serial(member_path: str, dev_to_serial: dict[str, str]) -> str:
    """Resolve a whole-disk or partition ZFS member path to its owning whole-disk serial."""
    resolved = os.path.realpath(member_path)
    if resolved in dev_to_serial:
        return dev_to_serial[resolved]
    ancestry = _command("lsblk", "--json", "--inverse", "--output", "TYPE,SERIAL", "--", resolved, check=False)
    if ancestry.returncode == 0 and ancestry.stdout.strip():
        serial = _find_disk_serial_in_tree(json.loads(ancestry.stdout).get("blockdevices", []))
        if serial is not None:
            return serial
    raise RuntimeError("ZFS pool member cannot be resolved to a physical disk serial")


def _inspect_zfs_pool(name: str, guid: str, health: str, dev_to_serial: dict[str, str]) -> dict[str, object]:
    """Read encryption, capacity, mirror topology, and member serials for one imported pool."""
    ds_proc = _command(
        "zfs", "list", "-Hp", "-o", "encryption,encryptionroot,keystatus,available", "--", name, check=False
    )
    encrypted, encryption_root, key_status, available_bytes = False, "", "", 0
    if ds_proc.returncode == 0:
        ds_parts = ds_proc.stdout.strip().split("\t")
        if len(ds_parts) == 4:
            encrypted = ds_parts[0] not in ("", "off")
            encryption_root, key_status, available_bytes = ds_parts[1], ds_parts[2], int(ds_parts[3])
    status_proc = _command("zpool", "status", "-P", "--", name, check=False)
    lines = status_proc.stdout.splitlines() if status_proc.returncode == 0 else []
    tokens = [sline.strip().split()[0] for sline in lines if sline.strip()]
    has_mirror = any(tok.startswith("mirror-") for tok in tokens)
    mirror_serials = sorted(_resolve_member_serial(tok, dev_to_serial) for tok in tokens if tok.startswith(_DEV_PREFIX))
    return {
        "guid": guid,
        "health": health,
        "encrypted": encrypted,
        "encryption_root": encryption_root,
        "key_status": key_status,
        "available_bytes": available_bytes,
        "mirror_serials": mirror_serials,
        "topology": "mirror" if has_mirror else "non-mirror",
    }


def _zfs_pools(disks: list[Node]) -> dict[str, dict[str, object]]:
    """Observe imported ZFS pools, GUIDs, health, encryption root, available bytes, and resolved mirror serials."""
    listing = _command("zpool", "list", "-Hp", "-o", "name,guid,health", check=False)
    if listing.returncode != 0:
        if "no pools available" in listing.stderr.lower():
            return {}
        raise RuntimeError("zpool inspection failed")
    dev_to_serial = {
        os.path.realpath(_DEV_PREFIX + str(disk["name"])): str(disk["serial"])
        for disk in disks
        if disk.get("serial") and disk.get("name")
    }
    pools: dict[str, dict[str, object]] = {}
    for line in listing.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            pools[parts[0]] = _inspect_zfs_pool(parts[0], parts[1], parts[2], dev_to_serial)
    return pools


def _proxmox_storage() -> dict[str, dict[str, object]]:
    """Observe configured Proxmox storage definitions."""
    proc = _command("pvesh", "get", "/storage", "--output-format", "json", check=False)
    if proc.returncode != 0:
        raise RuntimeError("Proxmox storage inspection failed")
    items = json.loads(proc.stdout)
    return {str(item["storage"]): item for item in items if isinstance(item, dict) and item.get("storage") is not None}


def _network_slots() -> dict[str, dict[str, object]]:
    """Observe configured Proxmox SDN zones and VNets."""
    zones_proc = _command("pvesh", "get", "/cluster/sdn/zones", "--output-format", "json", check=False)
    vnets_proc = _command("pvesh", "get", "/cluster/sdn/vnets", "--output-format", "json", check=False)
    if zones_proc.returncode != 0 or vnets_proc.returncode != 0:
        raise RuntimeError("Proxmox SDN inspection failed")
    zones = {
        str(item["zone"]): item
        for item in json.loads(zones_proc.stdout)
        if isinstance(item, dict) and item.get("zone") is not None
    }
    vnets = {
        str(item["vnet"]): item
        for item in json.loads(vnets_proc.stdout)
        if isinstance(item, dict) and item.get("vnet") is not None
    }
    return {"zones": zones, "vnets": vnets}


def _os_release() -> dict[str, str]:
    """Read /etc/os-release key-value pairs."""
    data: dict[str, str] = {}
    for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            data[key] = value.strip().strip('"')
    return data


def _memory_gib() -> int:
    """Return total installed RAM rounded down to GiB."""
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) // (1024 * 1024)
    return 0


def _pve_version() -> str:
    """Return installed Proxmox VE version string."""
    result = _command("pveversion", check=False)
    if result.returncode != 0:
        raise RuntimeError("pveversion inspection failed")
    return result.stdout.strip()


def _owner() -> dict[str, object] | None:
    """Return the retained range-host owner record if present."""
    if not OWNER_PATH.exists():
        return None
    value = json.loads(OWNER_PATH.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else None


def observe() -> dict[str, object]:
    """Collect complete read-only range-host evidence without emitting secrets."""
    os_info = _os_release()
    hardware_id = Path("/sys/class/dmi/id/product_uuid").read_text(encoding="utf-8").strip().lower()
    machine_id = Path("/etc/machine-id").read_text(encoding="utf-8").strip()
    stat_root = os.statvfs("/")
    swaps = _swap_entries(Path("/proc/swaps").read_text(encoding="utf-8"))
    clock_out = _command("timedatectl", "show", "-p", "NTPSynchronized", "--value").stdout.strip()
    disks = _disk_inventory()
    return {
        "hardware_id": hardware_id,
        "machine_id": machine_id,
        "os_id": os_info.get("ID", ""),
        "os_version": os_info.get("VERSION_ID", ""),
        "pve_version": _pve_version(),
        "kernel": platform.release(),
        "architecture": platform.machine(),
        "kvm_supported": Path("/dev/kvm").exists(),
        "clock_synced": clock_out == "yes",
        "tools_ready": all(shutil.which(tool) is not None for tool in REQUIRED_TOOLS),
        "boot_serials": _boot_serials(),
        "sensitive_paths": {target: _backing(target) for target in SENSITIVE_PATHS},
        "swap_paths": [
            _backing(item["name"]) if item["type"] == "file" else _device_backing(item["name"]) for item in swaps
        ],
        "nested_mounts": _nested_mounts(),
        "disks": disks,
        "interfaces": _interfaces(),
        "capacity": {
            "total_vcpus": os.cpu_count() or 0,
            "total_memory_gib": _memory_gib(),
            "boot_free_gib": (stat_root.f_bavail * stat_root.f_frsize) // (1024**3),
        },
        "zfs_pools": _zfs_pools(disks),
        "proxmox_storage": _proxmox_storage(),
        "network_slots": _network_slots(),
        "owner": _owner(),
    }


def _match_serial_tokens(tokens: list[str], serials: list[str]) -> bool:
    """Helper check kept local to avoid external imports in piped script."""
    return all(any(re.search(re.escape(serial), token) for token in tokens) for serial in serials)


if __name__ == "__main__":
    print(json.dumps(observe(), sort_keys=True))
