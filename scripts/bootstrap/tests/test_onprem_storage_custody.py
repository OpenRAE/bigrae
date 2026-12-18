"""Journal transition, disk ownership custody, recovery encryption, and TLS checks."""

from __future__ import annotations

import datetime
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_contract_custody import ContractCustody
from onprem_policy import DUTIES
from onprem_state import foundation_state

ROOT = Path(__file__).resolve().parents[3]


def _complete_p02_contracts(state) -> None:
    custody = ContractCustody(state)
    for duty, (ns, account, controller) in DUTIES.items():
        spec = {
            "serviceAccountName": account,
            "containers": [{"name": duty, "image": f"registry.example.invalid/{duty}@sha256:" + "a" * 64}],
        }
        if duty == "kube-vip":
            spec["automountServiceAccountToken"] = False
        custody.retain(duty, [{"component": duty, "namespace": ns, "controller": controller, "spec": spec}])
    custody.finish()
    state.checkpoint("ready")


def _tls_bundle(
    *,
    sans: tuple[str, ...] = (
        "objects.example.invalid",
        "rook-ceph-rgw-dedicated-store.rook-ceph.svc",
        "rook-ceph-rgw-dedicated-store.rook-ceph.svc.cluster.local",
    ),
    wrong_ca: bool = False,
    wrong_key: bool = False,
    expired: bool = False,
    leaf_is_ca: bool = False,
    leaf_cert_sign_usage: bool = False,
    omit_basic_constraints: bool = False,
) -> tuple[str, str, str]:
    now = datetime.datetime.now(datetime.UTC)
    start = now - datetime.timedelta(days=10 if expired else 1)
    end = now - datetime.timedelta(days=1) if expired else now + datetime.timedelta(days=30)

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic Installation CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=20))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    signer_key = ec.generate_private_key(ec.SECP256R1()) if wrong_ca else ca_key
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "objects.example.invalid")]))
        .issuer_name(ca_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(end)
    )
    if not omit_basic_constraints:
        builder = builder.add_extension(
            x509.BasicConstraints(ca=leaf_is_ca, path_length=0 if leaf_is_ca else None),
            critical=True,
        )
    leaf_cert = (
        builder.add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=leaf_is_ca or leaf_cert_sign_usage,
                crl_sign=leaf_is_ca,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer_key.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name) for name in sans]), critical=False)
        .sign(signer_key, hashes.SHA256())
    )
    returned_key = ec.generate_private_key(ec.SECP256R1()) if wrong_key else leaf_key
    return (
        ca_cert.public_bytes(serialization.Encoding.PEM).decode(),
        leaf_cert.public_bytes(serialization.Encoding.PEM).decode(),
        returned_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )


def test_predecessor_transition_preserves_identity_and_completed_p02_contracts(tmp_path):
    root = tmp_path / "state"
    old_binding = "1" * 64
    new_binding = "2" * 64
    with foundation_state(root, binding=old_binding) as state:
        installation_id = state.installation_id
        _complete_p02_contracts(state)
        before_profiles = ContractCustody(state).profiles
        before_gen = state.generation

    with foundation_state(root, binding=new_binding, predecessor_binding=old_binding) as state:
        assert state.installation_id == installation_id
        assert state.generation == before_gen + 1
        assert state.stage == "storage-bound"
        custody = ContractCustody(state)
        assert custody.value["complete"] is True
        assert custody.profiles == before_profiles

    with foundation_state(root, binding=new_binding) as rerun_state:
        assert rerun_state.installation_id == installation_id
        assert ContractCustody(rerun_state).profiles == before_profiles


def test_predecessor_transition_refuses_incomplete_foundation_or_changed_nonstorage_inputs(tmp_path):
    incomplete = tmp_path / "incomplete"
    with foundation_state(incomplete, binding="1" * 64) as state:
        state.checkpoint("admitted")
    with (
        pytest.raises(DeploymentInputError),
        foundation_state(incomplete, binding="2" * 64, predecessor_binding="1" * 64),
    ):
        pass

    mismatch = tmp_path / "mismatch"
    with foundation_state(mismatch, binding="1" * 64) as state:
        _complete_p02_contracts(state)
    with (
        pytest.raises(DeploymentInputError),
        foundation_state(mismatch, binding="2" * 64, predecessor_binding="3" * 64),
    ):
        pass


def test_retained_ceph_disk_is_admitted_only_for_matching_luks_uuid_and_owner(tmp_path):
    from onprem_hosts import verify_host
    from onprem_storage_custody import StorageCustody

    settings = yaml.safe_load((ROOT / "shifter/installation/examples/onprem.yaml").read_text())["settings"]
    for index, host in enumerate(settings["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    settings["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    intent = OnpremSettings.model_validate(settings)
    host = intent.inventory.platform_hosts[0]
    observed = {
        "hardware_id": host.hardware_id,
        "os_id": "ubuntu",
        "os_version": "24.04",
        "architecture": "x86_64",
        "boot_serials": [host.boot_disk_serial],
        "sensitive_paths": {
            path: [["lvm", "crypt", "part", "crypto_LUKS", "disk"]]
            for path in ("/", "/var/lib", "/var/log", "/etc", "/usr/local", "/root", "/home", "/tmp", "/var/tmp")  # noqa: S108
        },
        "swap_paths": [],
        "nested_mounts": {},
        "disks": [
            {
                "serial": host.data_disk_serial,
                "type": "disk",
                "fstype": "crypto_LUKS",
                "luks_uuid": "11111111-2222-3333-4444-555555555555",
                "mountpoints": [],
                "children": [{"name": "osd-crypt-0", "type": "crypt", "fstype": None, "mountpoints": []}],
                "signatures": [{"type": "crypto_LUKS"}],
            }
        ],
        "interfaces": [{"name": "enp2s0", "addresses": ["192.0.2.18"], "mtu": 1500}],
        "machine_id": "a" * 32,
        "owner": {"installation_id": "b" * 32, "hardware_id": host.hardware_id},
        "rke2_present": True,
        "foreign_rke2_inputs": False,
        "rke2_unit_drop_ins": {},
        "token_present": True,
        "cluster_initialized": True,
        "clock_synced": True,
        "tools_ready": True,
        "kernel": "6.8.0",
    }

    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        installation_id = state.installation_id
        observed["owner"]["installation_id"] = installation_id
        with pytest.raises(DeploymentInputError):
            verify_host(host, observed, installation_id=installation_id, mtu=1500)

        custody = StorageCustody(state)
        custody.record_cluster("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        custody.record_disk(
            host.name,
            hardware_id=host.hardware_id,
            data_disk_serial=host.data_disk_serial,
            luks_uuid="11111111-2222-3333-4444-555555555555",
            osd_id=0,
            osd_fsid="99999999-8888-7777-6666-555555555555",
        )
        retained = custody.retained_disks()

    verify_host(host, observed, installation_id=installation_id, mtu=1500, retained_disks=retained)

    foreign_uuid = deepcopy(observed)
    foreign_uuid["disks"][0]["luks_uuid"] = "ffffffff-eeee-dddd-cccc-bbbbbbbbbbbb"
    with pytest.raises(DeploymentInputError):
        verify_host(host, foreign_uuid, installation_id=installation_id, mtu=1500, retained_disks=retained)

    mounted = deepcopy(observed)
    mounted["disks"][0]["children"][0]["mountpoints"] = ["/mnt/unexpected"]
    with pytest.raises(DeploymentInputError):
        verify_host(host, mounted, installation_id=installation_id, mtu=1500, retained_disks=retained)


def test_encrypted_recovery_envelope_protects_osd_keys_offline(tmp_path):
    from onprem_storage_custody import read_storage_recovery, write_storage_recovery

    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    secret_key = "synthetic-luks-slot-secret-material-do-not-expose"
    recovery_material = "offline-custodian-recovery-secret-material-0123456789"
    keys = {"0": secret_key, "1": "second-osd-secret-key"}

    with pytest.raises(DeploymentInputError):
        write_storage_recovery(root, installation_id="a" * 32, fsid="f" * 36, recovery_material="too-short", keys=keys)

    path = write_storage_recovery(
        root,
        installation_id="a" * 32,
        fsid="12345678-1234-5678-9abc-def012345678",
        recovery_material=recovery_material,
        keys=keys,
    )
    assert secret_key.encode() not in path.read_bytes()
    recovered = read_storage_recovery(
        root,
        installation_id="a" * 32,
        fsid="12345678-1234-5678-9abc-def012345678",
        recovery_material=recovery_material,
    )
    assert recovered == keys

    with pytest.raises(DeploymentInputError):
        read_storage_recovery(
            root,
            installation_id="a" * 32,
            fsid="12345678-1234-5678-9abc-def012345678",
            recovery_material="wrong-offline-custodian-recovery-secret-material-0000",
        )
    with pytest.raises(DeploymentInputError):
        read_storage_recovery(
            root,
            installation_id="b" * 32,
            fsid="12345678-1234-5678-9abc-def012345678",
            recovery_material=recovery_material,
        )


def test_rgw_tls_material_verifies_ca_chain_key_match_and_both_sans():
    from onprem_storage_tls import verify_rgw_tls_material

    ca_pem, cert_pem, key_pem = _tls_bundle()
    verify_rgw_tls_material(ca_pem=ca_pem, cert_pem=cert_pem, key_pem=key_pem, rgw_hostname="objects.example.invalid")

    for kwargs in (
        {"wrong_ca": True},
        {"wrong_key": True},
        {"expired": True},
        {"leaf_is_ca": True},
        {"leaf_cert_sign_usage": True},
        {"omit_basic_constraints": True},
        {"sans": ("objects.example.invalid",)},
        {"sans": ("rook-ceph-rgw-dedicated-store.rook-ceph.svc",)},
    ):
        bad_ca, bad_cert, bad_key = _tls_bundle(**kwargs)
        with pytest.raises(DeploymentInputError):
            verify_rgw_tls_material(
                ca_pem=bad_ca,
                cert_pem=bad_cert,
                key_pem=bad_key,
                rgw_hostname="objects.example.invalid",
            )


def test_render_template_spec_allows_nested_json_braces_and_rejects_malformed_placeholders():
    from onprem_storage_artifacts import render_template_spec

    rendered = render_template_spec(
        {
            "containers": [
                {
                    "env": [
                        {
                            "name": "ROOK_DEVICES",
                            "value": '[{"id":"/dev/{{DEVICE_NAME}}","storeConfig":{"osdsPerDevice":1}}]',
                        }
                    ]
                }
            ]
        },
        {"DEVICE_NAME": "vdb"},
    )
    assert rendered["containers"][0]["env"][0]["value"] == '[{"id":"/dev/vdb","storeConfig":{"osdsPerDevice":1}}]'

    for malformed in ("{DEVICE_NAME}}", "{{DEVICE_NAME}", "{{device_name}}"):
        with pytest.raises(DeploymentInputError, match="malformed placeholder"):
            render_template_spec({"value": malformed}, {"DEVICE_NAME": "vdb"})
