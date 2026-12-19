"""Unit tests for P12 dedicated Proxmox range-host admission, custody, API confinement, and staging."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml
from installation.onprem_release import parse_release_manifest
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_artifacts import stage_range_artifacts
from onprem_range_client import (
    FORBIDDEN_RUNTIME_PRIVILEGES,
    RUNTIME_ROLE_PRIVILEGES,
    ProxmoxApiClient,
    verify_runtime_role_privileges,
    verify_runtime_token_confinement,
)
from onprem_range_custody import RangeHostCustodyState
from onprem_range_hosts import RANGE_SENSITIVE_PATHS, verify_all_range_hosts
from onprem_state import foundation_state

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = REPO_ROOT / "shifter/installation/examples"


def _settings() -> OnpremSettings:
    raw = yaml.safe_load((EXAMPLES / "onprem.yaml").read_text(encoding="utf-8"))
    settings = raw["settings"]
    settings["inventory"]["range_hosts"][0]["range_transit_address"] = "203.0.113.10"
    settings["inventory"]["range_hosts"][0]["range_interface"] = "ens4"
    settings["range_hosts"] = {
        "operator_user": "rangeops",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.1"],
        "time_servers": ["192.0.2.2"],
        "mtu": 1500,
        "zfs_pool_name": "bigrae-range",
        "zfs_dataset_name": "guests",
        "storage_id": "bigrae-zfs",
        "template_storage_id": "bigrae-templates",
        "vm_pool_id": "bigrae-ranges",
        "runtime_user": "bigrae-runtime@pve",
        "runtime_token_id": "provisioner",
        "runtime_role_id": "BigraeRangeRuntime",
        "api_port": 8006,
        "api_ca_bundle_ref": "file:trust/pve-ca.pem",
        "zfs_unlock_key_ref": "file:recovery/zfs-unlock.key",
        "reserve_vcpu": 4,
        "reserve_memory_gib": 8,
        "reserve_storage_gib": 20,
        "min_free_storage_gib": 10,
        "zone_name": "bigrzn",
        "vnet_prefix": "rnet",
    }
    return OnpremSettings.model_validate(settings)


def _observation(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "hardware_id": "synthetic-range-1",
        "machine_id": "a" * 32,
        "os_id": "debian",
        "os_version": "12",
        "pve_version": "pve-manager/8.3.0/00000000 (running kernel: 6.8.12)",
        "kernel": "6.8.12-pve",
        "architecture": "x86_64",
        "kvm_supported": True,
        "clock_synced": True,
        "tools_ready": True,
        "boot_serials": ["range-1-boot"],
        "sensitive_paths": {target: [["crypt", "crypto_LUKS", "disk"]] for target in RANGE_SENSITIVE_PATHS},
        "swap_paths": [],
        "nested_mounts": {},
        "disks": [
            {
                "serial": "range-1-data-a",
                "type": "disk",
                "fstype": None,
                "mountpoints": [],
                "children": [],
                "signatures": [],
            },
            {
                "serial": "range-1-data-b",
                "type": "disk",
                "fstype": None,
                "mountpoints": [],
                "children": [],
                "signatures": [],
            },
        ],
        "interfaces": [{"name": "ens4", "addresses": ["203.0.113.10"], "mtu": 1500}],
        "capacity": {"total_vcpus": 32, "total_memory_gib": 128, "boot_free_gib": 40},
        "zfs_pools": {},
        "proxmox_storage": {},
        "network_slots": {},
        "owner": None,
    }
    base.update(overrides)
    return base


def test_range_host_admission_requires_disk_confirmation_and_passes_when_confirmed() -> None:
    settings = _settings()
    obs = {"range-1": _observation()}
    with pytest.raises(DeploymentInputError, match="confirm-disks"):
        verify_all_range_hosts(settings, obs, installation_id="id-1", confirm_disks=False)
    verify_all_range_hosts(settings, obs, installation_id="id-1", confirm_disks=True)


def test_range_host_admission_rejects_unencrypted_etc_pve_and_foreign_pool() -> None:
    settings = _settings()
    bad_paths = {target: [["crypt", "crypto_LUKS", "disk"]] for target in RANGE_SENSITIVE_PATHS}
    bad_paths["/etc/pve"] = [["disk"]]
    with pytest.raises(DeploymentInputError, match="LUKS"):
        verify_all_range_hosts(
            settings, {"range-1": _observation(sensitive_paths=bad_paths)}, installation_id="id-1", confirm_disks=True
        )

    with pytest.raises(DeploymentInputError, match="unowned ZFS pool"):
        verify_all_range_hosts(
            settings,
            {"range-1": _observation(zfs_pools={"bigrae-range": {"guid": "999"}})},
            installation_id="id-1",
            confirm_disks=True,
        )


def test_range_host_admission_rejects_over_capacity_and_bad_mtu() -> None:
    settings = _settings()
    with pytest.raises(DeploymentInputError, match="placement limits"):
        verify_all_range_hosts(
            settings,
            {"range-1": _observation(capacity={"total_vcpus": 16, "total_memory_gib": 128, "boot_free_gib": 40})},
            installation_id="id-1",
            confirm_disks=True,
        )
    with pytest.raises(DeploymentInputError, match="MTU"):
        verify_all_range_hosts(
            settings,
            {"range-1": _observation(interfaces=[{"name": "ens4", "addresses": ["203.0.113.10"], "mtu": 9000}])},
            installation_id="id-1",
            confirm_disks=True,
        )


def test_range_custody_persists_value_free_metadata_and_rejects_secrets(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="b" * 64) as state:
        custody = RangeHostCustodyState.load(state)
        record = {
            "hardware_id": "synthetic-range-1",
            "machine_id": "a" * 32,
            "pool_guid": "123456",
            "dataset": "bigrae-range/guests",
            "encryption_root": "bigrae-range/guests",
            "mirror_serials": ["range-1-data-a", "range-1-data-b"],
            "storage_id": "bigrae-zfs",
            "template_storage_id": "bigrae-templates",
            "vm_pool_id": "bigrae-ranges",
            "runtime_token_id": "bigrae-runtime@pve!provisioner",
            "api_ca_sha256": "c" * 64,
            "api_cert_not_after": "2027-01-01T00:00:00Z",
            "approved_images": [],
            "network_slots": [],
        }
        custody.record_host("range-1", record, stage="range-custody-range-1")
        assert "range-1" in custody.retained_hosts()
        bad = {**record, "token_value": "sentinel-secret-do-not-write"}
        with pytest.raises(DeploymentInputError):
            custody.record_host("range-2", bad, stage="bad")


def test_runtime_role_and_token_confinement_probes() -> None:
    verify_runtime_role_privileges(RUNTIME_ROLE_PRIVILEGES)
    for forbidden in FORBIDDEN_RUNTIME_PRIVILEGES:
        with pytest.raises(DeploymentInputError):
            verify_runtime_role_privileges(RUNTIME_ROLE_PRIVILEGES | {forbidden})

    class FakeTransport:
        def __init__(self, responses: dict[tuple[str, str], tuple[int, bytes]]) -> None:
            self.responses = responses
            self.headers_seen: list[dict[str, str]] = []

        def request(self, method: str, path: str, *, headers: dict[str, str], body: bytes | None = None):
            self.headers_seen.append(dict(headers))
            return self.responses[(method, path)]

    sentinel = "bigrae-runtime@pve!provisioner=SENTINEL"
    good = FakeTransport(
        {
            ("GET", "/api2/json/pools/bigrae-ranges"): (200, b'{"data":{}}'),
            ("GET", "/api2/json/nodes/range-1/storage/bigrae-zfs/status"): (200, b'{"data":{}}'),
            ("GET", "/api2/json/pools/bigrae-denied-pool-probe"): (403, b"denied"),
            ("GET", "/api2/json/nodes/range-1/storage/bigrae-denied-storage-probe/status"): (403, b"denied"),
            ("GET", "/api2/json/cluster/sdn/zones/bigrzn"): (403, b"denied"),
            ("POST", "/api2/json/access/users"): (403, b"denied"),
            ("POST", "/api2/json/nodes/range-1/termproxy"): (403, b"denied"),
        }
    )
    verify_runtime_token_confinement(
        ProxmoxApiClient(good, sentinel),
        node="range-1",
        vm_pool_id="bigrae-ranges",
        storage_id="bigrae-zfs",
        zone_name="bigrzn",
    )
    assert all(h["Authorization"] == f"PVEAPIToken={sentinel}" for h in good.headers_seen)

    permissive = FakeTransport(
        {
            ("GET", "/api2/json/pools/bigrae-ranges"): (200, b'{"data":{}}'),
            ("GET", "/api2/json/nodes/range-1/storage/bigrae-zfs/status"): (200, b'{"data":{}}'),
            ("GET", "/api2/json/pools/bigrae-denied-pool-probe"): (403, b"denied"),
            ("GET", "/api2/json/nodes/range-1/storage/bigrae-denied-storage-probe/status"): (403, b"denied"),
            ("GET", "/api2/json/cluster/sdn/zones/bigrzn"): (403, b"denied"),
            ("POST", "/api2/json/access/users"): (403, b"denied"),
            ("POST", "/api2/json/nodes/range-1/termproxy"): (200, b'{"data":{}}'),
        }
    )
    with pytest.raises(DeploymentInputError, match="administrative or host shell"):
        verify_runtime_token_confinement(
            ProxmoxApiClient(permissive, sentinel),
            node="range-1",
            vm_pool_id="bigrae-ranges",
            storage_id="bigrae-zfs",
            zone_name="bigrzn",
        )


def test_stage_range_artifacts_verifies_digests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    import onprem_artifacts

    source = tmp_path / "src"
    source.mkdir()
    (source / "images").mkdir()
    dest = tmp_path / "dest"
    files = {
        "range-os.iso": b"iso-bytes",
        "proxmox-packages.tar.gz": b"pkg-bytes",
        "range-host-configuration.json": b"{}",
        "images/linux-base.qcow2": b"qcow2-bytes",
    }
    digests = {}
    for rel, content in files.items():
        (source / rel).write_bytes(content)
        digests[rel] = "sha256:" + hashlib.sha256(content).hexdigest()
    bundle_bytes = b'{"synthetic":"sigstore"}'
    bundle_digest = "sha256:" + hashlib.sha256(bundle_bytes).hexdigest()
    (source / "images" / "linux-base.qcow2.sigstore.json").write_bytes(bundle_bytes)
    manifest_data = json.loads((EXAMPLES / "onprem-release.json").read_text(encoding="utf-8"))
    manifest_data["range_hosts"] = {
        "range_os_iso": {
            "version": "12.0",
            "origin": "https://releases.example.invalid/os",
            "architecture": "amd64",
            "digest": digests["range-os.iso"],
        },
        "proxmox_packages": {
            "version": "8.3.0",
            "origin": "https://releases.example.invalid/pve",
            "architecture": "amd64",
            "digest": digests["proxmox-packages.tar.gz"],
        },
        "host_configuration": {
            "version": "1.0.0",
            "origin": "https://releases.example.invalid/cfg",
            "architecture": "amd64",
            "digest": digests["range-host-configuration.json"],
        },
        "approved_images": [
            {
                "image_id": "linux-base",
                "role": "linux",
                "format": "qcow2",
                "storage_content": "import",
                "artifact": {
                    "version": "1.0.0",
                    "origin": "https://releases.example.invalid/img",
                    "architecture": "amd64",
                    "digest": digests["images/linux-base.qcow2"],
                },
                "provenance_digest": bundle_digest,
            }
        ],
    }
    manifest = parse_release_manifest(json.dumps(manifest_data))

    class FakeBundle:
        @classmethod
        def from_json(cls, _data: bytes) -> FakeBundle:
            return cls()

    class FakeVerifier:
        def verify_dsse(self, _bundle: object, _policy: object) -> tuple[str, bytes]:
            stmt = {
                "_type": "https://in-toto.io/Statement/v1",
                "predicateType": "https://slsa.dev/provenance/v1",
                "subject": [{"name": "linux-base.qcow2", "digest": {"sha256": digests["images/linux-base.qcow2"][7:]}}],
            }
            return "application/vnd.in-toto+json", json.dumps(stmt).encode("utf-8")

    fake_sigstore = types.ModuleType("sigstore")
    fake_errors = types.ModuleType("sigstore.errors")
    fake_errors.Error = RuntimeError  # type: ignore[attr-defined]
    fake_models = types.ModuleType("sigstore.models")
    fake_models.Bundle = FakeBundle  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sigstore", fake_sigstore)
    monkeypatch.setitem(sys.modules, "sigstore.errors", fake_errors)
    monkeypatch.setitem(sys.modules, "sigstore.models", fake_models)
    monkeypatch.setattr(onprem_artifacts, "sigstore_policy", lambda _trust: object())
    staged = stage_range_artifacts(source, dest, manifest, settings=_settings(), verifier=FakeVerifier())  # type: ignore[arg-type]
    assert set(staged) == set(files)

    (source / "images" / "linux-base.qcow2.sigstore.json").unlink()
    with pytest.raises(DeploymentInputError, match="provenance"):
        stage_range_artifacts(source, tmp_path / "dest2", manifest, settings=_settings(), verifier=FakeVerifier())  # type: ignore[arg-type]


def test_range_host_admission_enforces_manifest_versions_and_mixed_encryption_branches() -> None:
    settings = _settings()
    with pytest.raises(DeploymentInputError, match="OS version"):
        verify_all_range_hosts(
            settings,
            {"range-1": _observation(os_version="11")},
            installation_id="id-1",
            confirm_disks=True,
            expected_os_version="12",
            expected_proxmox_version="8.3.0",
        )
    with pytest.raises(DeploymentInputError, match="Proxmox version"):
        verify_all_range_hosts(
            settings,
            {"range-1": _observation(pve_version="pve-manager/8.2.0/0000")},
            installation_id="id-1",
            confirm_disks=True,
            expected_os_version="12",
            expected_proxmox_version="8.3.0",
        )
    mixed = {target: [["crypt", "crypto_LUKS", "disk"]] for target in RANGE_SENSITIVE_PATHS}
    mixed["/var/lib"] = [["crypt", "crypto_LUKS", "disk"], ["part", "disk"]]
    with pytest.raises(DeploymentInputError, match="LUKS"):
        verify_all_range_hosts(
            settings,
            {"range-1": _observation(sensitive_paths=mixed)},
            installation_id="id-1",
            confirm_disks=True,
        )


def test_range_observer_preserves_independent_ancestry_branches_and_swaps() -> None:
    from onprem import observe_range_host

    tree = {
        "type": "raid1",
        "children": [
            {"type": "crypt", "children": [{"type": "disk", "fstype": "crypto_LUKS"}]},
            {"type": "part", "children": [{"type": "disk", "fstype": "ext4"}]},
        ],
    }
    assert observe_range_host._leaves(tree) == [
        ["raid1", "crypt", "disk", "crypto_LUKS"],
        ["raid1", "part", "disk"],
    ]
    swaps = observe_range_host._swap_entries("Filename Type Size Used Priority\n/swap\\040file file 1 0 -2\n")
    assert swaps == [{"name": "/swap file", "type": "file"}]


def test_range_custody_enforces_256k_write_bound(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="b" * 64) as state:
        custody = RangeHostCustodyState.load(state)
        record = {
            "hardware_id": "synthetic-range-1",
            "machine_id": "a" * 32,
            "pool_guid": "123456",
            "dataset": "bigrae-range/guests",
            "encryption_root": "bigrae-range/guests",
            "mirror_serials": ["range-1-data-a", "range-1-data-b"],
            "storage_id": "bigrae-zfs",
            "template_storage_id": "bigrae-templates",
            "vm_pool_id": "bigrae-ranges",
            "runtime_token_id": "bigrae-runtime@pve!provisioner",
            "api_ca_sha256": "c" * 64,
            "api_cert_not_after": None,
            "approved_images": [],
            "network_slots": [{"slot": i, "vnet": f"rnet{i}" + "x" * 60} for i in range(4000)],
        }
        with pytest.raises(DeploymentInputError, match="size bound"):
            custody.record_host("range-1", record, stage="too-big")


def test_exact_proxmox_version_duplicate_serials_and_pending_intent(tmp_path: Path) -> None:
    from onprem_range_hosts import resolve_mirror_disks

    settings = _settings()
    with pytest.raises(DeploymentInputError, match="Proxmox version"):
        verify_all_range_hosts(
            settings,
            {"range-1": _observation(pve_version="pve-manager/8.3.10/0000")},
            installation_id="id-1",
            confirm_disks=True,
            expected_os_version="12",
            expected_proxmox_version="8.3.1",
        )
    dup_disks = [
        {
            "serial": "range-1-data-a",
            "type": "disk",
            "fstype": None,
            "mountpoints": [],
            "children": [],
            "signatures": [],
        },
        {
            "serial": "range-1-data-a",
            "type": "disk",
            "fstype": None,
            "mountpoints": [],
            "children": [],
            "signatures": [],
        },
    ]
    with pytest.raises(DeploymentInputError, match="ambiguous"):
        resolve_mirror_disks(settings.inventory.range_hosts[0], {"disks": dup_disks})

    state_root = tmp_path / "pending-state"
    with foundation_state(state_root, binding="b" * 64) as state:
        custody = RangeHostCustodyState.load(state)
        custody.record_pending(
            "range-1",
            {"kind": "token-rotation", "target_token_id": "provisioner-rot"},
            stage="intent",
        )
        assert custody.pending_for("range-1") == {"kind": "token-rotation", "target_token_id": "provisioner-rot"}
        custody.clear_pending("range-1", stage="cleared")
        assert custody.pending_for("range-1") is None


def test_release_gate_names_all_onprem_commands() -> None:
    import deploy

    for cmd in ("onprem-bootstrap", "onprem-storage", "onprem-openbao", "onprem-range"):
        assert cmd in deploy._RELEASE_GATED_COMMANDS
    assert "onprem-foundation" not in deploy._RELEASE_GATED_COMMANDS


def test_exact_runtime_acls_rejects_foreign_grant() -> None:
    from onprem_range import _verify_exact_runtime_acls

    settings = _settings()
    host = settings.inventory.range_hosts[0]

    class FakeResult:
        def __init__(self, stdout: str, returncode: int = 0) -> None:
            self.stdout = stdout
            self.returncode = returncode

    class FakeAccess:
        def __init__(
            self,
            entries: list[dict[str, object]],
            *,
            privsep: int = 1,
            groups: str = "",
            token_ids: tuple[str, ...] = ("provisioner",),
            shadow_rc: int = 0,
        ) -> None:
            self.entries = entries
            self.privsep = privsep
            self.groups = groups
            self.token_ids = token_ids
            self.shadow_rc = shadow_rc

        def run(self, argv: list[str], **_kwargs: object) -> FakeResult:
            if argv[:2] == ["pveum", "acl"]:
                return FakeResult(json.dumps(self.entries))
            if argv[:2] == ["pveum", "role"]:
                return FakeResult(
                    json.dumps([{"roleid": "BigraeRangeRuntime", "privs": ",".join(sorted(RUNTIME_ROLE_PRIVILEGES))}])
                )
            if argv[:3] == ["pveum", "user", "list"]:
                return FakeResult(json.dumps([{"userid": "bigrae-runtime@pve", "groups": self.groups}]))
            if argv[0] == "python3":
                return FakeResult("", returncode=self.shadow_rc)
            return FakeResult(json.dumps([{"tokenid": tid, "privsep": self.privsep} for tid in self.token_ids]))

    expected_paths = [
        "/pool/bigrae-ranges",
        "/storage/bigrae-zfs",
        *[f"/sdn/zones/bigrzn/rnet{slot}" for slot in range(host.network_slot_limit)],
    ]
    allowed = [
        {"path": path, "ugid": ugid, "roleid": "BigraeRangeRuntime"}
        for path in expected_paths
        for ugid in ("bigrae-runtime@pve", "bigrae-runtime@pve!provisioner")
    ]
    _verify_exact_runtime_acls(host, FakeAccess(allowed), settings, "provisioner")  # type: ignore[arg-type]

    with pytest.raises(DeploymentInputError, match="missing required scoped ACL"):
        _verify_exact_runtime_acls(host, FakeAccess([]), settings, "provisioner")  # type: ignore[arg-type]

    extra = [
        *allowed,
        {"path": "/pool/foreign", "ugid": "bigrae-runtime@pve!provisioner", "roleid": "BigraeRangeRuntime"},
    ]
    with pytest.raises(DeploymentInputError, match="undeclared ACL"):
        _verify_exact_runtime_acls(host, FakeAccess(extra), settings, "provisioner")  # type: ignore[arg-type]

    with pytest.raises(DeploymentInputError, match="sibling API tokens"):
        _verify_exact_runtime_acls(
            host,
            FakeAccess(allowed, token_ids=("provisioner", "stale-sibling")),  # type: ignore[arg-type]
            settings,
            "provisioner",
        )

    with pytest.raises(DeploymentInputError, match="privsep=1"):
        _verify_exact_runtime_acls(host, FakeAccess(allowed, privsep=0), settings, "provisioner")  # type: ignore[arg-type]

    with pytest.raises(DeploymentInputError, match="group membership"):
        _verify_exact_runtime_acls(host, FakeAccess(allowed, groups="admins"), settings, "provisioner")  # type: ignore[arg-type]

    with pytest.raises(DeploymentInputError, match="password credential"):
        _verify_exact_runtime_acls(host, FakeAccess(allowed, shadow_rc=1), settings, "provisioner")  # type: ignore[arg-type]


def test_storage_contract_custody_remains_readable_after_range_binding_transition(tmp_path: Path) -> None:
    from onprem_state import canonical_config_binding

    raw = yaml.safe_load((EXAMPLES / "onprem.yaml").read_text(encoding="utf-8"))

    class FakeConfig:
        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        def model_dump(self, **_kwargs: object) -> dict[str, object]:
            return self._payload

    omitted = json.loads(json.dumps(raw))
    with_nulls = json.loads(json.dumps(raw))
    with_nulls["settings"]["range_hosts"] = None
    with_nulls["settings"]["inventory"]["range_hosts"][0]["range_transit_address"] = None
    with_nulls["settings"]["inventory"]["range_hosts"][0]["range_interface"] = None
    assert canonical_config_binding(FakeConfig(omitted)) == canonical_config_binding(FakeConfig(with_nulls))


def test_validate_baseline_helpers_cover_zfs_storage_and_sdn() -> None:
    from onprem_range import (
        _validate_sdn_baseline,
        _validate_storage_and_sdn_baseline,
        _validate_storage_baseline,
        _validate_zfs_baseline,
        _vnets_match_zone,
    )

    settings = _settings()
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    host = settings.inventory.range_hosts[0]
    good_pool = {
        "guid": "123456",
        "encryption_root": "bigrae-range/guests",
        "encrypted": True,
        "health": "ONLINE",
        "key_status": "available",
        "available_bytes": 40 * (1024**3),
    }
    good_obs: dict[str, object] = {
        "zfs_pools": {"bigrae-range": good_pool},
        "proxmox_storage": {
            "bigrae-zfs": {"type": "zfspool", "pool": "bigrae-range/guests"},
            "bigrae-templates": {"type": "dir", "path": "/bigrae-range/guests/templates"},
        },
        "network_slots": {
            "zones": {"bigrzn": {"type": "simple"}},
            "vnets": {f"rnet{slot}": {"zone": "bigrzn"} for slot in range(host.network_slot_limit)},
        },
    }
    assert _validate_zfs_baseline(good_obs, range_cfg) == good_pool
    _validate_storage_baseline(good_obs, range_cfg)
    expected_vnets = _validate_storage_and_sdn_baseline(host, good_obs, range_cfg)
    assert len(expected_vnets) == host.network_slot_limit
    assert _vnets_match_zone("not-a-dict", ["rnet0"], "bigrzn") is False

    with pytest.raises(DeploymentInputError, match="missing"):
        _validate_zfs_baseline({"zfs_pools": {}}, range_cfg)
    with pytest.raises(DeploymentInputError, match="capacity failed"):
        _validate_zfs_baseline({"zfs_pools": {"bigrae-range": {**good_pool, "available_bytes": 1}}}, range_cfg)
    with pytest.raises(DeploymentInputError, match="storage backing"):
        _validate_storage_baseline({"proxmox_storage": {}}, range_cfg)
    with pytest.raises(DeploymentInputError, match="zone readback is missing"):
        _validate_sdn_baseline(host, {"network_slots": {"zones": {}, "vnets": {}}}, range_cfg)
    with pytest.raises(DeploymentInputError, match="not a Simple zone"):
        _validate_sdn_baseline(host, {"network_slots": {"zones": {"bigrzn": {"type": "vlan"}}, "vnets": {}}}, range_cfg)
    with pytest.raises(DeploymentInputError, match="VNet readback is incomplete"):
        _validate_sdn_baseline(
            host,
            {"network_slots": {"zones": {"bigrzn": {"type": "simple"}}, "vnets": {}}},
            range_cfg,
        )


def test_token_rotation_and_acl_grant_helpers(tmp_path: Path) -> None:
    import types

    from onprem_range import (
        _ensure_replacement_token,
        _grant_token_acls,
        _list_token_ids,
        _resolve_rotation_pair,
        _revoke_old_token,
    )

    settings = _settings()
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    host = settings.inventory.range_hosts[0]

    class FakeAccess:
        def __init__(self) -> None:
            self.tokens = {"provisioner"}
            self.secrets: dict[str, str] = {"/etc/bigrae/runtime-token-provisioner.json": '{"value":"old"}'}
            self.commands: list[list[str]] = []

        def run(self, argv: list[str], *, input_text: str | None = None, check: bool = True):
            self.commands.append(list(argv))
            if argv[:4] == ["pveum", "user", "token", "list"]:
                return types.SimpleNamespace(
                    returncode=0, stdout=json.dumps([{"tokenid": tid, "privsep": 1} for tid in sorted(self.tokens)])
                )
            if argv[:4] == ["pveum", "user", "token", "add"]:
                self.tokens.add(argv[5])
                return types.SimpleNamespace(returncode=0, stdout='{"value":"new-secret"}')
            if argv[:4] == ["pveum", "user", "token", "remove"]:
                self.tokens.discard(argv[5])
                return types.SimpleNamespace(returncode=0, stdout="")
            if argv[0] == "test":
                return types.SimpleNamespace(returncode=0 if argv[2] in self.secrets else 1, stdout="")
            if argv[0] == "tee" and input_text is not None:
                self.secrets[argv[1]] = input_text
                return types.SimpleNamespace(returncode=0, stdout="")
            if argv[0] == "rm":
                self.secrets.pop(argv[2], None)
                return types.SimpleNamespace(returncode=0, stdout="")
            return types.SimpleNamespace(returncode=0, stdout="")

    access = FakeAccess()
    _grant_token_acls(host, access, settings, "provisioner")  # type: ignore[arg-type]
    assert any(cmd[:3] == ["pveum", "acl", "modify"] for cmd in access.commands)
    assert _list_token_ids(access, range_cfg.runtime_user) == {"provisioner"}  # type: ignore[arg-type]

    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="b" * 64) as state:
        custody = RangeHostCustodyState.load(state)
        existing = {"runtime_token_id": "bigrae-runtime@pve!provisioner"}
        old_id, next_id = _resolve_rotation_pair("range-1", existing, range_cfg, custody)
        assert (old_id, next_id) == ("provisioner", "provisioner-rot")
        assert _resolve_rotation_pair("range-1", existing, range_cfg, custody) == ("provisioner", "provisioner-rot")

    _ensure_replacement_token(access, range_cfg.runtime_user, "provisioner-rot")  # type: ignore[arg-type]
    assert "provisioner-rot" in access.tokens
    assert "/etc/bigrae/runtime-token-provisioner-rot.json" in access.secrets
    _revoke_old_token(access, range_cfg.runtime_user, "provisioner")  # type: ignore[arg-type]
    assert "provisioner" not in access.tokens


def test_import_single_image_verifies_digest_and_volume(tmp_path: Path) -> None:
    import types

    from onprem_range import _import_single_image

    content = b"synthetic-qcow2-payload"
    digest = hashlib.sha256(content).hexdigest()
    local_img = tmp_path / "linux-base.qcow2"
    local_img.write_bytes(content)

    image = types.SimpleNamespace(
        image_id="linux-base",
        role="linux",
        format="qcow2",
        storage_content="import",
        provenance_digest="sha256:" + "d" * 64,
        artifact=types.SimpleNamespace(digest="sha256:" + digest),
    )

    class FakeRunner:
        def run(self, argv: list[str], **_kwargs: object):
            return types.SimpleNamespace(returncode=0, stdout="")

    class FakeAccess:
        def __init__(self, remote_sha: str, vol_visible: bool = True) -> None:
            self.remote_sha = remote_sha
            self.vol_visible = vol_visible
            self.config = tmp_path / "ssh_config"
            self.host = "range-1"
            self.runner = FakeRunner()

        def run(self, argv: list[str], **_kwargs: object):
            if argv[:2] == ["pvesm", "path"]:
                return types.SimpleNamespace(returncode=0, stdout="/pool/templates/import/linux-base.qcow2\n")
            if argv[0] == "sha256sum":
                return types.SimpleNamespace(returncode=0, stdout=f"{self.remote_sha}  {argv[1]}\n")
            if argv[:2] == ["pvesm", "list"]:
                vols = [{"volid": "bigrae-templates:import/linux-base.qcow2"}] if self.vol_visible else []
                return types.SimpleNamespace(returncode=0, stdout=json.dumps(vols))
            return types.SimpleNamespace(returncode=0, stdout="")

    rec = _import_single_image(FakeAccess(digest), "bigrae-templates", image, local_img)  # type: ignore[arg-type]
    assert rec["volume_id"] == "bigrae-templates:import/linux-base.qcow2"
    assert rec["artifact_digest"] == "sha256:" + digest

    with pytest.raises(DeploymentInputError, match="not visible"):
        _import_single_image(
            FakeAccess(digest, vol_visible=False),
            "bigrae-templates",
            image,
            local_img,  # type: ignore[arg-type]
        )

    bad_img = tmp_path / "bad.qcow2"
    bad_img.write_bytes(b"corrupted")
    with pytest.raises(DeploymentInputError, match="digest verification failed"):
        _import_single_image(FakeAccess(digest), "bigrae-templates", image, bad_img)  # type: ignore[arg-type]


def test_read_remote_token_header_and_build_api_client(tmp_path: Path) -> None:
    import types

    from onprem_range import _build_api_client, _read_remote_token_header

    class FakeAccess:
        def __init__(self, payload: str) -> None:
            self._payload = payload

        def run(self, argv: list[str], **_kwargs: object):
            return types.SimpleNamespace(returncode=0, stdout=self._payload)

    good = json.dumps({"full-tokenid": "bigrae-runtime@pve!provisioner", "value": "secret-val"})
    assert _read_remote_token_header(FakeAccess(good), "provisioner") == (  # type: ignore[arg-type]
        "bigrae-runtime@pve!provisioner=secret-val"
    )
    with pytest.raises(DeploymentInputError, match="malformed"):
        _read_remote_token_header(FakeAccess("{not-json"), "provisioner")  # type: ignore[arg-type]
    with pytest.raises(DeploymentInputError, match="malformed"):
        _read_remote_token_header(
            FakeAccess(json.dumps({"full-tokenid": "", "value": "x"})),
            "provisioner",  # type: ignore[arg-type]
        )

    inputs = tmp_path / "inputs"
    trust = inputs / "trust"
    trust.mkdir(parents=True)
    ca_pem = "-----BEGIN CERTIFICATE-----\nSYNTHETIC\n-----END CERTIFICATE-----\n"
    ca_file = trust / "pve-ca.pem"
    ca_file.write_text(ca_pem, encoding="utf-8")
    ca_file.chmod(0o600)
    work = tmp_path / "work"
    work.mkdir(mode=0o700)
    settings = _settings()
    client, ca_sha = _build_api_client(settings.inventory.range_hosts[0], settings, inputs, work, "u!t=v")
    assert isinstance(client, ProxmoxApiClient)
    assert ca_sha == hashlib.sha256(ca_pem.encode("utf-8")).hexdigest()


def test_verify_and_record_baseline_and_bootstrap_all_hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import types

    import onprem_range

    settings = _settings()
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    host = settings.inventory.range_hosts[0]
    post_obs: dict[str, object] = {
        "machine_id": "a" * 32,
        "zfs_pools": {
            "bigrae-range": {
                "guid": "123456",
                "encryption_root": "bigrae-range/guests",
                "encrypted": True,
                "health": "ONLINE",
                "key_status": "available",
                "available_bytes": 40 * (1024**3),
                "mirror_serials": ["range-1-data-a", "range-1-data-b"],
            }
        },
        "proxmox_storage": {
            "bigrae-zfs": {"type": "zfspool", "pool": "bigrae-range/guests"},
            "bigrae-templates": {"type": "dir", "path": "/bigrae-range/guests/templates"},
        },
        "network_slots": {
            "zones": {"bigrzn": {"type": "simple"}},
            "vnets": {f"rnet{slot}": {"zone": "bigrzn"} for slot in range(host.network_slot_limit)},
        },
    }
    monkeypatch.setattr(onprem_range, "_verify_exact_runtime_acls", lambda *a, **k: None)
    monkeypatch.setattr(onprem_range, "_read_remote_token_header", lambda *a, **k: "u!t=v")
    monkeypatch.setattr(onprem_range, "_build_api_client", lambda *a, **k: (object(), "c" * 64))
    monkeypatch.setattr(onprem_range, "verify_runtime_token_confinement", lambda *a, **k: None)
    monkeypatch.setattr(onprem_range, "_configure_range_host", lambda *a, **k: None)
    monkeypatch.setattr(onprem_range, "_observe_range_hosts", lambda *a, **k: {host.name: post_obs})

    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="b" * 64) as state:
        custody = RangeHostCustodyState.load(state)
        verify_ctx = onprem_range._BaselineContext(settings, tmp_path, tmp_path, custody, persist=False)
        onprem_range._verify_and_record_baseline(
            verify_ctx,
            host,
            object(),
            post_obs,
            token_id="provisioner",  # type: ignore[arg-type]
        )
        assert custody.retained_hosts() == {}

        host_ctx = onprem_range._HostConfigContext(
            settings,
            state,
            tmp_path,
            tmp_path,
            types.SimpleNamespace(base_env={}),  # type: ignore[arg-type]
            confirm_disks=True,
        )
        onprem_range._bootstrap_all_hosts(
            host_ctx,
            [host],
            {host.name: post_obs},
            {host.name: object()},
            custody,  # type: ignore[arg-type]
        )
        assert host.name in custody.retained_hosts()
        assert custody.pending_for(host.name) is None

    state_root2 = tmp_path / "state2"
    with foundation_state(state_root2, binding="b" * 64) as state2:
        custody2 = RangeHostCustodyState.load(state2)
        custody2.record_pending(host.name, {"kind": "initial-bootstrap"}, stage="pending")
        host_ctx2 = onprem_range._HostConfigContext(
            settings,
            state2,
            tmp_path,
            tmp_path,
            types.SimpleNamespace(base_env={}),  # type: ignore[arg-type]
            confirm_disks=True,
        )
        with pytest.raises(DeploymentInputError, match="interrupted initial"):
            onprem_range._bootstrap_all_hosts(
                host_ctx2,
                [host],
                {host.name: post_obs},
                {host.name: object()},
                custody2,  # type: ignore[arg-type]
            )


def test_configure_range_host_and_rotate_and_import_orchestration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import types

    import onprem_range

    settings = _settings()
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    host = settings.inventory.range_hosts[0]
    inputs = tmp_path / "inputs"
    recovery = inputs / "recovery"
    recovery.mkdir(parents=True)
    unlock_file = recovery / "zfs-unlock.key"
    unlock_file.write_text("k" * 40, encoding="utf-8")
    unlock_file.chmod(0o600)

    observed = _observation(
        disks=[
            {"serial": "range-1-data-a", "by_id_paths": ["/dev/disk/by-id/ata-A"]},
            {"serial": "range-1-data-b", "by_id_paths": ["/dev/disk/by-id/ata-B"]},
        ]
    )
    calls: list[list[str]] = []

    class FakeRunner:
        def __init__(self) -> None:
            self.base_env: dict[str, str] = {}

        def run(self, argv: list[str], **_kwargs: object):
            calls.append(list(argv))
            return types.SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(onprem_range, "_resolve_ansible_playbook", lambda: "/usr/bin/ansible-playbook")
    monkeypatch.setattr(onprem_range, "ansible_environment", lambda _w, _r: {})
    monkeypatch.setattr(
        onprem_range, "_mirror_by_id_devices", lambda _h, _o: ["/dev/disk/by-id/ata-A", "/dev/disk/by-id/ata-B"]
    )

    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="b" * 64) as state:
        custody = RangeHostCustodyState.load(state)
        ctx = onprem_range._HostConfigContext(
            settings,
            state,
            tmp_path / "work",
            inputs,
            FakeRunner(),
            confirm_disks=True,  # type: ignore[arg-type]
        )
        fake_access = types.SimpleNamespace(config=tmp_path / "ssh_config")
        onprem_range._configure_range_host(
            ctx,
            host,
            observed,
            fake_access,  # type: ignore[arg-type]
            active_token_id="provisioner",
            retained_pool_guid="",
        )
        assert calls and calls[0][0] == "/usr/bin/ansible-playbook"

        with pytest.raises(DeploymentInputError, match="existing retained"):
            onprem_range._rotate_host_token(host, fake_access, settings, inputs, tmp_path, custody)  # type: ignore[arg-type]

        record = {
            "hardware_id": host.hardware_id,
            "machine_id": "a" * 32,
            "pool_guid": "123456",
            "dataset": "bigrae-range/guests",
            "encryption_root": "bigrae-range/guests",
            "mirror_serials": ["range-1-data-a", "range-1-data-b"],
            "storage_id": range_cfg.storage_id,
            "template_storage_id": range_cfg.template_storage_id,
            "vm_pool_id": range_cfg.vm_pool_id,
            "runtime_token_id": "bigrae-runtime@pve!provisioner",
            "api_ca_sha256": "c" * 64,
            "api_cert_not_after": None,
            "approved_images": [],
            "network_slots": [],
        }
        custody.record_host(host.name, record, stage="seed")
        monkeypatch.setattr(onprem_range, "_ensure_replacement_token", lambda *a, **k: None)
        monkeypatch.setattr(onprem_range, "_grant_token_acls", lambda *a, **k: None)
        monkeypatch.setattr(onprem_range, "_list_token_ids", lambda *a, **k: {"provisioner", "provisioner-rot"})
        monkeypatch.setattr(onprem_range, "_verify_exact_runtime_acls", lambda *a, **k: None)
        monkeypatch.setattr(onprem_range, "_read_remote_token_header", lambda *a, **k: "u!t=v")
        monkeypatch.setattr(onprem_range, "_build_api_client", lambda *a, **k: (object(), "d" * 64))
        monkeypatch.setattr(onprem_range, "verify_runtime_token_confinement", lambda *a, **k: None)
        monkeypatch.setattr(onprem_range, "_revoke_old_token", lambda *a, **k: None)
        onprem_range._rotate_host_token(host, fake_access, settings, inputs, tmp_path, custody)  # type: ignore[arg-type]
        assert custody.retained_hosts()[host.name]["runtime_token_id"] == "bigrae-runtime@pve!provisioner-rot"
        assert custody.pending_for(host.name) is None

        img = types.SimpleNamespace(image_id="linux-base", format="qcow2")
        manifest = types.SimpleNamespace(range_hosts=types.SimpleNamespace(approved_images=[img]))
        monkeypatch.setattr(onprem_range, "_import_single_image", lambda *a, **k: {"image_id": "linux-base"})
        onprem_range._import_host_images(
            host,
            fake_access,  # type: ignore[arg-type]
            settings,
            manifest,  # type: ignore[arg-type]
            {"images/linux-base.qcow2": tmp_path / "img.qcow2"},
            custody,
        )
        assert custody.retained_hosts()[host.name]["approved_images"] == [{"image_id": "linux-base"}]


def test_predecessor_bindings_and_run_range_bootstrap_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import types

    import onprem_range

    raw = yaml.safe_load((EXAMPLES / "onprem.yaml").read_text(encoding="utf-8"))
    settings = _settings()
    config = types.SimpleNamespace(
        deployment=types.SimpleNamespace(name=raw["deployment"]["name"]),
        secrets={"operator_ssh_key": "file:ssh/op.key"},
        model_dump=lambda mode="json": json.loads(json.dumps(raw)),
    )
    assert onprem_range._predecessor_bindings(config, None) == ()  # type: ignore[arg-type]
    pair = onprem_range._predecessor_bindings(config, "sha256:" + "a" * 64)  # type: ignore[arg-type]
    assert len(pair) == 2 and all(len(item) == 64 for item in pair)

    manifest = types.SimpleNamespace(
        components=types.SimpleNamespace(
            range_os=types.SimpleNamespace(version="12"),
            proxmox=types.SimpleNamespace(version="8.3.0"),
        )
    )
    called: list[str] = []
    monkeypatch.setattr(onprem_range, "_dedicated_range_settings", lambda _inputs: (config, settings, "b" * 64))
    monkeypatch.setattr(onprem_range, "_verified_range_release", lambda *a, **k: (manifest, {}))
    monkeypatch.setattr(
        onprem_range, "authenticated_access", lambda *a, **k: {settings.inventory.range_hosts[0].name: object()}
    )
    monkeypatch.setattr(
        onprem_range, "_observe_range_hosts", lambda *a, **k: {settings.inventory.range_hosts[0].name: {}}
    )
    monkeypatch.setattr(onprem_range, "verify_all_range_hosts", lambda *a, **k: None)
    monkeypatch.setattr(onprem_range, "_verify_and_record_baseline", lambda *a, **k: called.append("verify"))
    monkeypatch.setattr(onprem_range, "_rotate_host_token", lambda *a, **k: called.append("rotate"))
    monkeypatch.setattr(onprem_range, "_import_host_images", lambda *a, **k: called.append("import"))
    monkeypatch.setattr(onprem_range, "_bootstrap_all_hosts", lambda *a, **k: called.append("bootstrap"))

    state_root = tmp_path / "state"
    state_root.mkdir(mode=0o700)
    with pytest.raises(DeploymentInputError, match="unsupported"):
        onprem_range.run_range_bootstrap(
            onprem_range.RangeRunOptions(tmp_path, tmp_path, state_root, mode="invalid"),
            runner=types.SimpleNamespace(base_env={}),  # type: ignore[arg-type]
        )
    with pytest.raises(DeploymentInputError, match="--confirm-disks"):
        onprem_range.run_range_bootstrap(
            onprem_range.RangeRunOptions(tmp_path, tmp_path, state_root, confirm_disks="wrong"),
            runner=types.SimpleNamespace(base_env={}),  # type: ignore[arg-type]
        )
    for mode in ("verify", "rotate-token", "import-images", "bootstrap"):
        onprem_range.run_range_bootstrap(
            onprem_range.RangeRunOptions(
                tmp_path,
                tmp_path,
                state_root,
                mode=mode,
                confirm_disks=raw["deployment"]["name"],
            ),
            runner=types.SimpleNamespace(base_env={}),  # type: ignore[arg-type]
        )
    assert called == ["verify", "rotate", "import", "bootstrap"]
