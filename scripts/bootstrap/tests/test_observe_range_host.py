"""Unit tests for the read-only Proxmox range-host observation script."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "onprem" / "observe_range_host.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("observe_range_host", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _proc(argv: tuple[str, ...], stdout: str = "", stderr: str = "", returncode: int = 0):
    return subprocess.CompletedProcess(list(argv), returncode, stdout=stdout, stderr=stderr)


def test_leaves_and_backing_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_module()
    tree = {
        "type": "crypt",
        "fstype": "crypto_LUKS",
        "children": [
            {"type": "part", "children": [{"type": "disk"}]},
            {"type": "part", "children": [{"type": "disk"}]},
        ],
    }
    assert mod._leaves(tree) == [
        ["crypt", "crypto_LUKS", "part", "disk"],
        ["crypt", "crypto_LUKS", "part", "disk"],
    ]

    def fake_cmd(*argv: str, check: bool = True):
        if argv[0] == "findmnt" and "--target" in argv:
            target = argv[argv.index("--target") + 1]
            if target == "/run":
                return _proc(argv, json.dumps({"filesystems": [{"source": "tmpfs", "fstype": "tmpfs"}]}))
            if target == "/etc/pve":
                return _proc(argv, json.dumps({"filesystems": [{"source": "/dev/fuse", "fstype": "fuse.pmxcfs"}]}))
            return _proc(argv, json.dumps({"filesystems": [{"source": "/dev/mapper/root[/@]", "fstype": "ext4"}]}))
        if argv[0] == "lsblk":
            return _proc(
                argv,
                json.dumps(
                    {"blockdevices": [{"type": "crypt", "fstype": "crypto_LUKS", "children": [{"type": "disk"}]}]}
                ),
            )
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(mod, "_command", fake_cmd)
    assert mod._backing("/run") == [["tmpfs"]]
    assert mod._backing("/etc/pve") == [["crypt", "crypto_LUKS", "disk"]]


def test_swap_entries_and_nested_mounts_and_clean_children(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_module()
    text = "Filename\tType\tSize\n/var/swap\\040file\tfile\t1024\n/dev/dm-2\tpartition\t2048\n"
    assert mod._swap_entries(text) == [
        {"name": "/var/swap file", "type": "file"},
        {"name": "/dev/dm-2", "type": "partition"},
    ]

    def fake_cmd(*argv: str, check: bool = True):
        if "--list" in argv:
            return _proc(
                argv,
                json.dumps(
                    {
                        "filesystems": [
                            {"target": "/"},
                            {"target": "/var/lib/pve-cluster"},
                            {"target": "/boot"},
                        ]
                    }
                ),
            )
        return _proc(argv, json.dumps({"filesystems": [{"source": "/dev/mapper/root", "fstype": "ext4"}]}))

    monkeypatch.setattr(mod, "_command", fake_cmd)
    monkeypatch.setattr(mod, "_device_backing", lambda src: [["crypt", "crypto_LUKS", "disk"]])
    assert mod._nested_mounts() == {"/var/lib/pve-cluster": [["crypt", "crypto_LUKS", "disk"]]}

    cleaned = mod._clean_children(
        [{"name": "sda1", "mountpoints": [None, "/boot"], "children": [{"name": "crypt", "mountpoints": [None]}]}]
    )
    assert cleaned == [{"name": "sda1", "mountpoints": ["/boot"], "children": [{"name": "crypt", "mountpoints": []}]}]


def test_disk_inventory_boot_serials_and_interfaces(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod = _load_module()
    dev_file = tmp_path / "sda"
    dev_file.write_text("", encoding="utf-8")
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    (by_id / "ata-GOOD").symlink_to(dev_file)
    (by_id / "wwn-SKIP").symlink_to(dev_file)

    monkeypatch.setattr(mod, "_by_id_map", lambda: {str(dev_file): [str(by_id / "ata-GOOD")]})

    def fake_cmd(*argv: str, check: bool = True):
        if argv[0] == "lsblk" and "--inverse" in argv:
            return _proc(
                argv,
                json.dumps({"blockdevices": [{"type": "crypt", "children": [{"type": "disk", "serial": "BOOT-1"}]}]}),
            )
        if argv[0] == "lsblk":
            return _proc(
                argv,
                json.dumps(
                    {
                        "blockdevices": [
                            {"name": "loop0", "type": "loop"},
                            {"name": "sda", "type": "disk", "serial": "DATA-1", "mountpoints": [None]},
                        ]
                    }
                ),
            )
        if argv[0] == "wipefs":
            return _proc(argv, json.dumps({"signatures": [{"type": "zfs_member"}]}))
        if argv[0] == "findmnt":
            return _proc(argv, json.dumps({"filesystems": [{"source": "/dev/mapper/root"}]}))
        if argv[0] == "ip":
            return _proc(
                argv,
                json.dumps(
                    [
                        {
                            "ifname": "ens4",
                            "mtu": 1500,
                            "addr_info": [
                                {"family": "inet", "local": "203.0.113.10"},
                                {"family": "inet6", "local": "2001:db8::1"},
                            ],
                        }
                    ]
                ),
            )
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(mod, "_command", fake_cmd)
    monkeypatch.setattr(mod.os.path, "realpath", lambda p: str(dev_file) if str(p).endswith("/sda") else str(p))
    disks = mod._disk_inventory()
    assert len(disks) == 1
    assert disks[0]["signatures"] == [{"type": "zfs_member"}]
    assert disks[0]["by_id_paths"] == [str(by_id / "ata-GOOD")]
    assert mod._boot_serials() == ["BOOT-1"]
    assert mod._interfaces() == [{"name": "ens4", "mtu": 1500, "addresses": ["203.0.113.10"]}]


def test_zfs_storage_sdn_and_member_serial_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_module()
    tree = ["ignored", {"type": "part", "children": [{"type": "disk", "serial": "S1"}]}]
    assert mod._find_disk_serial_in_tree(tree) == "S1"
    assert mod._find_disk_serial_in_tree([{"type": "part"}]) is None

    def fake_cmd(*argv: str, check: bool = True):
        if argv[:2] == ("zpool", "list"):
            return _proc(argv, "bigrae-range\t12345\tONLINE\n")
        if argv[:2] == ("zfs", "list"):
            return _proc(argv, "aes-256-gcm\tbigrae-range\tavailable\t100000\n")
        if argv[:2] == ("zpool", "status"):
            return _proc(argv, "  pool: bigrae-range\n    mirror-0\n      /dev/sda\n      /dev/sdb1\n")
        if argv[0] == "lsblk":
            return _proc(argv, json.dumps({"blockdevices": [{"type": "disk", "serial": "DATA-B"}]}))
        if argv[:3] == ("pvesh", "get", "/storage"):
            return _proc(argv, json.dumps([{"storage": "bigrae-zfs", "type": "zfspool"}]))
        if argv[:3] == ("pvesh", "get", "/cluster/sdn/zones"):
            return _proc(argv, json.dumps([{"zone": "bigrzn", "type": "simple"}]))
        if argv[:3] == ("pvesh", "get", "/cluster/sdn/vnets"):
            return _proc(argv, json.dumps([{"vnet": "rnet0", "zone": "bigrzn"}]))
        if argv[0] == "pveversion":
            return _proc(argv, "pve-manager/8.3.0\n")
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(mod, "_command", fake_cmd)
    monkeypatch.setattr(mod.os.path, "realpath", lambda p: p)
    pools = mod._zfs_pools([{"name": "sda", "serial": "DATA-A"}])
    assert pools["bigrae-range"]["topology"] == "mirror"
    assert pools["bigrae-range"]["mirror_serials"] == ["DATA-A", "DATA-B"]
    assert pools["bigrae-range"]["encrypted"] is True
    assert pools["bigrae-range"]["available_bytes"] == 100000
    assert mod._proxmox_storage() == {"bigrae-zfs": {"storage": "bigrae-zfs", "type": "zfspool"}}
    assert mod._network_slots() == {
        "zones": {"bigrzn": {"zone": "bigrzn", "type": "simple"}},
        "vnets": {"rnet0": {"vnet": "rnet0", "zone": "bigrzn"}},
    }
    assert mod._pve_version() == "pve-manager/8.3.0"


def test_zfs_and_proxmox_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_module()
    monkeypatch.setattr(mod, "_command", lambda *a, check=True: _proc(a, stderr="no pools available", returncode=1))
    assert mod._zfs_pools([]) == {}

    monkeypatch.setattr(mod, "_command", lambda *a, check=True: _proc(a, stderr="boom", returncode=1))
    with pytest.raises(RuntimeError, match="zpool inspection failed"):
        mod._zfs_pools([])
    with pytest.raises(RuntimeError, match="Proxmox storage inspection failed"):
        mod._proxmox_storage()
    with pytest.raises(RuntimeError, match="Proxmox SDN inspection failed"):
        mod._network_slots()
    with pytest.raises(RuntimeError, match="pveversion inspection failed"):
        mod._pve_version()
    with pytest.raises(RuntimeError, match="cannot be resolved"):
        mod._resolve_member_serial("/dev/sdc", {})


def test_observe_and_helpers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod = _load_module()
    monkeypatch.setattr(mod, "_os_release", lambda: {"ID": "debian", "VERSION_ID": "12"})
    monkeypatch.setattr(mod, "_pve_version", lambda: "pve-manager/8.3.0")
    monkeypatch.setattr(mod, "_boot_serials", lambda: ["BOOT-1"])
    monkeypatch.setattr(mod, "_backing", lambda p: [["crypt", "crypto_LUKS", "disk"]])
    monkeypatch.setattr(mod, "_device_backing", lambda p: [["crypt", "crypto_LUKS", "disk"]])
    monkeypatch.setattr(mod, "_nested_mounts", lambda: {})
    monkeypatch.setattr(mod, "_disk_inventory", lambda: [])
    monkeypatch.setattr(mod, "_interfaces", lambda: [])
    monkeypatch.setattr(mod, "_memory_gib", lambda: 64)
    monkeypatch.setattr(mod, "_zfs_pools", lambda disks: {})
    monkeypatch.setattr(mod, "_proxmox_storage", lambda: {})
    monkeypatch.setattr(mod, "_network_slots", lambda: {"zones": {}, "vnets": {}})
    monkeypatch.setattr(mod, "_owner", lambda: None)
    monkeypatch.setattr(mod, "_command", lambda *a, check=True: _proc(a, "yes\n"))

    orig_read_text = Path.read_text

    def fake_read_text(self: Path, *args, **kwargs):
        if str(self) == "/sys/class/dmi/id/product_uuid":
            return "HW-UUID\n"
        if str(self) == "/etc/machine-id":
            return "a" * 32 + "\n"
        if str(self) == "/proc/swaps":
            return "Filename\tType\tSize\n"
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fake_read_text)
    result = mod.observe()
    assert result["hardware_id"] == "hw-uuid"
    assert result["clock_synced"] is True
    assert result["capacity"]["total_memory_gib"] == 64
    assert mod._match_serial_tokens(["ata-ABC-123"], ["ABC-123"]) is True

    mod_real = _load_module()
    monkeypatch.setattr(Path, "read_text", orig_read_text)
    missing_owner = tmp_path / "missing-owner.json"
    monkeypatch.setattr(mod_real, "OWNER_PATH", missing_owner)
    assert mod_real._owner() is None
    owner_file = tmp_path / "owner.json"
    owner_file.write_text(json.dumps({"installation_id": "id-1"}), encoding="utf-8")
    monkeypatch.setattr(mod_real, "OWNER_PATH", owner_file)
    assert mod_real._owner() == {"installation_id": "id-1"}
