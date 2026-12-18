"""TDD tests for P04 journal binding transition, host storage checks, and restricted Kubernetes manifests."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from installation.loader import validate_root_config_data
from installation.onprem_release import parse_release_manifest
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError

ROOT = Path(__file__).resolve().parents[3]


def _base_root_dict() -> dict[str, object]:
    data = yaml.safe_load((ROOT / "shifter/installation/examples/onprem.yaml").read_text())
    for index, host in enumerate(data["settings"]["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    data["settings"]["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    return data


def _openbao_root_dict() -> dict[str, object]:
    data = _base_root_dict()
    data["settings"]["openbao"] = {
        "data_size_gib": 16,
        "audit_size_gib": 8,
        "jwt_audience": "https://openbao.bigrae.internal",
        "token_ttl_seconds": 900,
        "token_max_ttl_seconds": 3600,
        "kv_max_versions": 4,
        "pki": {
            "intermediate_common_name": "BigRAE Dedicated Intermediate Authority",
            "intermediate_ttl_hours": 26280,
            "leaf_ttl_hours": 720,
            "leaf_max_ttl_hours": 2160,
            "renew_before_hours": 168,
            "overlap_hours": 48,
            "roles": [
                {
                    "name": "postgresql-server",
                    "allowed_dns_names": ["pg-rw.shifter-platform.svc.cluster.local"],
                    "allowed_ip_sans": ["10.41.0.20"],
                    "server_flag": True,
                    "client_flag": False,
                }
            ],
        },
        "jwt_roles": [
            {
                "name": "database-operator",
                "namespace": "shifter-platform",
                "service_account": "postgresql-cert-manager",
                "kv_read_duties": ["postgresql"],
                "pki_issue_roles": ["postgresql-server"],
            }
        ],
    }
    return data


def _binding_of(raw: dict[str, object]) -> str:
    config = validate_root_config_data(raw)
    return hashlib.sha256(json.dumps(config.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()


def _complete_p02_contracts(state) -> str:
    from onprem_contract_custody import ContractCustody
    from onprem_policy import DUTIES

    custody = ContractCustody(state)
    image = "registry.example.invalid/system@sha256:" + "1" * 64
    for duty, (ns, account, controller) in DUTIES.items():
        spec: dict[str, object] = {
            "serviceAccountName": account,
            "containers": [{"name": duty, "image": image}],
        }
        if duty == "kube-vip":
            spec["automountServiceAccountToken"] = False
        custody.retain(
            duty,
            [{"component": duty, "namespace": ns, "controller": controller, "spec": spec}],
        )
    custody.finish()
    state.checkpoint("ready")
    return state.value["contracts_sha256"]


def test_narrow_journal_binding_transition_preserves_installation_and_p02_contracts(tmp_path: Path) -> None:
    from onprem_contract_custody import ContractCustody
    from onprem_state import OpenbaoCustodyState, foundation_state

    p02_raw = _base_root_dict()
    p02_binding = _binding_of(p02_raw)
    state_dir = tmp_path / "state"

    with foundation_state(state_dir, binding=p02_binding) as p02_state:
        original_id = p02_state.installation_id
        old_contracts_sha = _complete_p02_contracts(p02_state)
        p02_gen = p02_state.generation

    p04_raw = _openbao_root_dict()
    p04_raw["settings"]["release_manifest_digest"] = "sha256:" + "e" * 64
    p04_binding = _binding_of(p04_raw)

    # Without explicit predecessor authorization for the changed release digest, transition is refused.
    no_openbao = deepcopy(p04_raw)
    del no_openbao["settings"]["openbao"]
    wrong_predecessor = _binding_of(no_openbao)
    with (
        pytest.raises(DeploymentInputError, match="different inventory or release inputs"),
        foundation_state(state_dir, binding=p04_binding, allowed_predecessor_bindings=(wrong_predecessor,)),
    ):
        pass

    # With exact predecessor digest authorization, transition succeeds and preserves installation_id + P02 contracts.
    with foundation_state(
        state_dir,
        binding=p04_binding,
        allowed_predecessor_bindings=(p02_binding,),
    ) as p04_state:
        assert p04_state.installation_id == original_id
        assert p04_state.generation > p02_gen
        custody = ContractCustody(p04_state)
        assert custody.value["complete"] is True
        assert custody.value["binding"] == p04_binding
        # Retained predecessor digest remains readable for admission annotation reconciliation.
        predecessor = custody.read(old_contracts_sha, allow_retained_predecessor=True)
        assert predecessor["components"] == custody.value["components"]

        bao_state = OpenbaoCustodyState.load(p04_state)
        bao_state.record_initialized(share_sha256s=["a" * 64, "b" * 64, "c" * 64], cluster_id="cluster-1")
        assert OpenbaoCustodyState.load(p04_state).value["share_sha256s"] == ["a" * 64, "b" * 64, "c" * 64]


def test_journal_transition_refuses_incomplete_p02_or_modified_host_inventory(tmp_path: Path) -> None:
    from onprem_state import foundation_state

    p02_raw = _base_root_dict()
    p02_binding = _binding_of(p02_raw)
    incomplete_dir = tmp_path / "incomplete"
    with foundation_state(incomplete_dir, binding=p02_binding) as state:
        state.checkpoint("configured-platform-1")

    p04_binding = _binding_of(_openbao_root_dict())
    with (
        pytest.raises(DeploymentInputError),
        foundation_state(incomplete_dir, binding=p04_binding, allowed_predecessor_bindings=(p02_binding,)),
    ):
        pass


def test_openbao_host_verification_enforces_luks_capacity_and_member_ownership() -> None:
    from onprem_hosts import SENSITIVE_PATHS, verify_openbao_hosts

    settings = OnpremSettings.model_validate(_openbao_root_dict()["settings"])
    installation_id = "1" * 32
    observations = {}
    for index, host in enumerate(sorted(settings.inventory.platform_hosts, key=lambda item: item.name)):
        observations[host.name] = {
            "hardware_id": host.hardware_id,
            "os_id": "ubuntu",
            "os_version": "24.04",
            "architecture": "x86_64",
            "boot_serials": [host.boot_disk_serial],
            "sensitive_paths": {path: [["crypt", "crypto_LUKS", "disk"]] for path in SENSITIVE_PATHS},
            "swap_paths": [[["crypt", "crypto_LUKS", "disk"]]],
            "nested_mounts": {},
            "disks": [
                {
                    "serial": host.data_disk_serial,
                    "type": "disk",
                    "fstype": None,
                    "mountpoints": [],
                    "children": [],
                    "signatures": [],
                }
            ],
            "interfaces": [{"name": "enp2s0", "mtu": 1500, "addresses": [str(host.platform_address)]}],
            "machine_id": f"{index + 1:032x}",
            "owner": {"installation_id": installation_id, "hardware_id": host.hardware_id},
            "rke2_present": True,
            "token_present": True,
            "cluster_initialized": True,
            "rke2_unit_drop_ins": {},
            "foreign_rke2_inputs": False,
            "kernel": "6.8.0-45-generic",
            "clock_synced": True,
            "tools_ready": True,
            "var_lib_free_bytes": 40 * (1024**3),
            "openbao_owner": None,
            "openbao_raft_initialized": False,
            "openbao_uid_principals": [],
            "openbao_gid_principals": [],
        }

    verify_openbao_hosts(settings, observations, installation_id=installation_id)

    # P03 Rook-Ceph consuming the separate reserved data_disk_serial must NOT block OpenBao operations (core-F2).
    ceph_disk_in_use = deepcopy(observations)
    for host in settings.inventory.platform_hosts:
        ceph_disk_in_use[host.name]["disks"][0] = {  # type: ignore[index]
            "serial": host.data_disk_serial,
            "type": "disk",
            "fstype": "ceph_bluestore",
            "mountpoints": [],
            "children": [{"type": "part", "fstype": "ceph_bluestore"}],
            "signatures": ["ceph"],
        }
        ceph_disk_in_use[host.name]["openbao_raft_initialized"] = True
        ceph_disk_in_use[host.name]["openbao_owner"] = {
            "installation_id": installation_id,
            "hardware_id": host.hardware_id,
            "node_id": f"openbao-{int(host.name.split('-')[1]) - 1}",
        }
        ceph_disk_in_use[host.name]["openbao_uid_principals"] = ["bigrae-openbao"]
        ceph_disk_in_use[host.name]["openbao_gid_principals"] = ["bigrae-openbao"]
    verify_openbao_hosts(settings, ceph_disk_in_use, installation_id=installation_id)

    foreign_uid = deepcopy(observations)
    foreign_uid["platform-1"]["openbao_uid_principals"] = ["_apt"]
    with pytest.raises(DeploymentInputError, match="dedicated storage UID or GID"):
        verify_openbao_hosts(settings, foreign_uid, installation_id=installation_id)

    foreign_gid = deepcopy(observations)
    foreign_gid["platform-2"]["openbao_gid_principals"] = ["daemon"]
    with pytest.raises(DeploymentInputError, match="dedicated storage UID or GID"):
        verify_openbao_hosts(settings, foreign_gid, installation_id=installation_id)

    low_disk = deepcopy(observations)
    low_disk["platform-1"]["var_lib_free_bytes"] = 20 * (1024**3)
    with pytest.raises(DeploymentInputError, match="capacity"):
        verify_openbao_hosts(settings, low_disk, installation_id=installation_id)

    unowned_raft = deepcopy(observations)
    unowned_raft["platform-2"]["openbao_raft_initialized"] = True
    with pytest.raises(DeploymentInputError, match=r"unowned|ownership"):
        verify_openbao_hosts(settings, unowned_raft, installation_id=installation_id)

    swapped_member = deepcopy(observations)
    swapped_member["platform-1"]["openbao_owner"] = {
        "installation_id": installation_id,
        "hardware_id": "synthetic-platform-1",
        "node_id": "openbao-2",
    }
    with pytest.raises(DeploymentInputError, match=r"ownership|member"):
        verify_openbao_hosts(settings, swapped_member, installation_id=installation_id)


def test_rendered_openbao_manifests_enforce_restricted_security_and_node_pinned_storage() -> None:
    from onprem_openbao_kube import OPENBAO_NAMESPACE, render_openbao_manifests

    settings = OnpremSettings.model_validate(_openbao_root_dict()["settings"])
    manifest_data = json.loads((ROOT / "shifter/installation/examples/onprem-release.json").read_text())
    manifest_data["components"]["openbao"] = {
        "version": "2.7.3",
        "origin": "oci://registry.example.invalid/openbao/openbao-ubi",
        "architecture": "amd64",
        "digest": "sha256:" + "d" * 64,
    }
    manifest = parse_release_manifest(json.dumps(manifest_data))
    objects = render_openbao_manifests(
        settings,
        manifest,
        tls_bundle={"tls.crt": "CERT", "tls.key": "KEY", "ca.crt": "CA"},
    )
    by_kind = {}
    for obj in objects:
        by_kind.setdefault(obj["kind"], []).append(obj)

    ns = by_kind["Namespace"][0]
    assert ns["metadata"]["name"] == OPENBAO_NAMESPACE == "bigrae-openbao"
    assert ns["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"

    policies = {item["metadata"]["name"]: item for item in by_kind["NetworkPolicy"]}
    assert set(policies) == {"foundation-default-deny", "openbao-peer-and-dns"}

    sa_names = {item["metadata"]["name"] for item in by_kind["ServiceAccount"]}
    assert sa_names == {"openbao", "openbao-foundation-admin", "openbao-auth-probe"}

    from onprem_openbao_kube import openbao_client_ingress_policy

    post_revocation_policy = openbao_client_ingress_policy(settings)
    assert post_revocation_policy["metadata"]["name"] == "openbao-declared-clients"

    pvs = by_kind["PersistentVolume"]
    assert len(pvs) == 6
    assert all(pv["spec"]["persistentVolumeReclaimPolicy"] == "Retain" for pv in pvs)

    cfg_map = next(item for item in by_kind["ConfigMap"] if item["metadata"]["name"] == "openbao-config")
    member_0_cfg = json.loads(cfg_map["data"]["openbao-0.json"])
    assert member_0_cfg["listener"][0]["tcp"]["disable_unauthed_generate_root_endpoints"] == "false"

    sts = by_kind["StatefulSet"][0]
    assert sts["spec"]["replicas"] == 3
    assert sts["spec"]["updateStrategy"] == {"type": "OnDelete"}
    pod_spec = sts["spec"]["template"]["spec"]
    assert pod_spec["automountServiceAccountToken"] is False
    assert pod_spec["securityContext"] == {
        "runAsNonRoot": True,
        "runAsUser": 64320,
        "runAsGroup": 64320,
        "fsGroup": 64320,
        "fsGroupChangePolicy": "OnRootMismatch",
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    container = pod_spec["containers"][0]
    assert container["image"].endswith("@sha256:" + "d" * 64)
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }

    from onprem_openbao_kube import listener_dns_names, public_ca_configmap

    assert "openbao.bigrae-openbao.svc.cluster.local" in listener_dns_names()
    ca_cm = public_ca_configmap(
        "installation-ca",
        "shifter-platform",
        "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n",
    )
    assert ca_cm["kind"] == "ConfigMap"
    with pytest.raises(DeploymentInputError, match="public PEM certificates"):
        public_ca_configmap(
            "installation-ca",
            "shifter-platform",
            "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n-----BEGIN PRIVATE KEY-----\nX\n",
        )
