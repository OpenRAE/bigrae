"""Tests for database TLS chain verification, artifacts, manifests, custody, and redaction."""

from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_database import DatabaseCustody, _verify_database_prerequisites, render_database_bundle
from onprem_database_artifacts import (
    CNPG_CHART_ARCHIVE,
    DATABASE_CONFIGURATION_FILE,
    DATABASE_IMAGES_ARCHIVE,
    extract_cnpg_chart,
    load_database_configuration,
)
from onprem_database_manifests import (
    build_cnpg_cluster_manifest,
    build_database_secret_manifests,
    build_scheduled_backup_manifest,
)
from onprem_database_policy import RGW_CONSUMER_LABEL
from onprem_database_tls import REQUIRED_SERVER_DNS_SANS, verify_database_tls_material
from onprem_state import foundation_state
from onprem_storage_custody import StorageCustody
from onprem_storage_manifests import BLOCK_STORAGE_CLASS


def _generate_ca_and_certs(
    *,
    server_sans: list[str] | None = None,
    server_eku: ExtendedKeyUsageOID = ExtendedKeyUsageOID.SERVER_AUTH,
    client_eku: ExtendedKeyUsageOID = ExtendedKeyUsageOID.CLIENT_AUTH,
    forge_server_with_other_ca: bool = False,
) -> tuple[str, str, str, str, str]:
    now = datetime.datetime.now(datetime.UTC)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic Test CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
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
        .sign(ca_key, hashes.SHA256())
    )
    signer_key = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048) if forge_server_with_other_ca else ca_key
    )

    def _issue(cn: str, sans: list[str], eku: ExtendedKeyUsageOID, signing_key) -> tuple[str, str]:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(hours=1))
            .not_valid_after(now + datetime.timedelta(days=7))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signing_key.public_key()), critical=False)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=True,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
        )
        if sans:
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.DNSName(s) for s in sans]), critical=False
            )
        cert = builder.sign(signing_key, hashes.SHA256())
        cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")
        key_pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("utf-8")
        return cert_pem, key_pem

    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")
    expected_sans = server_sans if server_sans is not None else sorted(REQUIRED_SERVER_DNS_SANS)
    server_pem, server_key = _issue("bigrae-postgres-rw", expected_sans, server_eku, signer_key)
    client_pem, client_key = _issue(
        "streaming_replica",
        ["streaming-replica.bigrae-database.svc"],
        client_eku,
        ca_key,
    )
    return ca_pem, server_pem, server_key, client_pem, client_key


def _sample_onprem_settings() -> OnpremSettings:
    example_path = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem.yaml"
    value = yaml.safe_load(example_path.read_text(encoding="utf-8"))["settings"]
    for index, host in enumerate(value["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    value["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    value["storage"] = {
        "rgw_hostname": "objects.example.invalid",
        "rgw_tls_cert_ref": "file:trust/rgw.pem",
        "rgw_tls_key_ref": "file:trust/rgw.key",
        "block_pool_quota_gib": 256,
        "object_pool_quota_gib": 128,
        "buckets": [
            {"duty": "database-backups", "name": "synthetic-db-backups", "max_size_gib": 64, "max_objects": 50000}
        ],
    }
    value["openbao"] = {
        "data_size_gib": 8,
        "audit_size_gib": 4,
        "jwt_audience": "openbao.bigrae.internal",
        "token_ttl_seconds": 300,
        "token_max_ttl_seconds": 1800,
        "kv_max_versions": 4,
        "pki": {
            "intermediate_common_name": "Synthetic Intermediate CA",
            "intermediate_ttl_hours": 8760,
            "leaf_ttl_hours": 168,
            "leaf_max_ttl_hours": 720,
            "renew_before_hours": 48,
            "overlap_hours": 24,
            "roles": [
                {
                    "name": "postgres-server",
                    "allowed_dns_names": sorted(REQUIRED_SERVER_DNS_SANS),
                    "server_flag": True,
                    "client_flag": False,
                },
                {
                    "name": "postgres-replication",
                    "allowed_dns_names": ["streaming-replica.bigrae-database.svc"],
                    "server_flag": False,
                    "client_flag": True,
                },
            ],
        },
        "jwt_roles": [
            {
                "name": "portal-secrets",
                "namespace": "bigrae-app",
                "service_account": "portal",
                "kv_read_duties": ["database"],
                "pki_issue_roles": [],
            }
        ],
    }
    value["database"] = {
        "storage_size_gib": 40,
        "wal_size_gib": 10,
        "instances": 3,
        "backup_bucket": "synthetic-db-backups",
        "backup_prefix": "postgres/v1",
        "server_pki_role": "postgres-server",
        "client_pki_role": "postgres-replication",
        "workload_bindings": [
            {
                "duty": "portal_runtime",
                "login": "portal_app_login",
                "database": "bigrae",
                "namespace": "bigrae-app",
                "service_account": "portal",
            }
        ],
    }
    return OnpremSettings.model_validate(value)


def test_verify_database_tls_rejects_forged_issuer_wrong_key_and_bad_san():
    ca_pem, server_pem, server_key, client_pem, client_key = _generate_ca_and_certs()
    server_serial, client_serial = verify_database_tls_material(
        ca_pem=ca_pem,
        server_cert_pem=server_pem,
        server_key_pem=server_key,
        client_cert_pem=client_pem,
        client_key_pem=client_key,
    )
    assert server_serial and client_serial

    forged_ca, forged_server, forged_key, _, _ = _generate_ca_and_certs(forge_server_with_other_ca=True)
    with pytest.raises(DeploymentInputError, match="CA verification"):
        verify_database_tls_material(
            ca_pem=forged_ca,
            server_cert_pem=forged_server,
            server_key_pem=forged_key,
            client_cert_pem=client_pem,
            client_key_pem=client_key,
        )

    with pytest.raises(DeploymentInputError, match="private key does not match"):
        verify_database_tls_material(
            ca_pem=ca_pem,
            server_cert_pem=server_pem,
            server_key_pem=client_key,
            client_cert_pem=client_pem,
            client_key_pem=client_key,
        )

    _, missing_san, missing_key, _, _ = _generate_ca_and_certs(server_sans=["wrong.example.invalid"])
    with pytest.raises(DeploymentInputError, match="SAN"):
        verify_database_tls_material(
            ca_pem=ca_pem,
            server_cert_pem=missing_san,
            server_key_pem=missing_key,
            client_cert_pem=client_pem,
            client_key_pem=client_key,
        )


def test_cnpg_bundle_includes_rgw_label_secrets_and_hardened_cluster():
    settings = _sample_onprem_settings()
    pg_image = "registry.example.invalid/postgres@sha256:" + "a" * 64
    op_image = "registry.example.invalid/cnpg-operator@sha256:" + "b" * 64
    cluster = build_cnpg_cluster_manifest(
        settings,
        postgres_image=pg_image,
        rgw_endpoint_url="https://rook-ceph-rgw-dedicated-store.rook-ceph.svc.cluster.local:8443",
    )
    assert cluster["spec"]["enableSuperuserAccess"] is False
    assert cluster["spec"]["instances"] == 3
    assert "minSyncReplicas" not in cluster["spec"]
    assert "maxSyncReplicas" not in cluster["spec"]
    assert "ssl" not in cluster["spec"]["postgresql"]["parameters"]
    assert cluster["spec"]["postgresql"]["synchronous"]["number"] == settings.database.synchronous_min
    assert cluster["spec"]["storage"]["storageClass"] == BLOCK_STORAGE_CLASS
    assert cluster["spec"]["walStorage"]["storageClass"] == BLOCK_STORAGE_CLASS
    assert cluster["spec"]["postgresql"]["parameters"]["ssl_min_protocol_version"] == "TLSv1.3"
    assert cluster["spec"]["affinity"]["enablePodAntiAffinity"] is True
    assert cluster["spec"]["backup"]["barmanObjectStore"]["endpointURL"].startswith("https://")
    backup = build_scheduled_backup_manifest(settings)
    assert backup["spec"]["cluster"]["name"] == cluster["metadata"]["name"]
    assert backup["spec"]["immediate"] is True

    bundle = render_database_bundle(settings, operator_image=op_image, postgres_image=pg_image)
    db_ns = next(o for o in bundle if o["kind"] == "Namespace" and o["metadata"]["name"] == "bigrae-database")
    assert db_ns["metadata"]["labels"][RGW_CONSUMER_LABEL] == "true"

    secrets = build_database_secret_manifests(
        ca_pem="ca",
        server_cert_pem="scrt",
        server_key_pem="skey",
        client_cert_pem="ccrt",
        client_key_pem="ckey",
        backup_access_key="AKIA1234",
        backup_secret_key="SECRET1234",
    )
    assert {s["metadata"]["name"] for s in secrets} == {
        "postgres-server-tls",
        "postgres-replication-tls",
        "postgres-ca-bundle",
        "postgres-backup-rgw",
    }


def test_database_configuration_requires_digest_pinned_operator_and_postgres_images(tmp_path: Path):
    good = tmp_path / DATABASE_CONFIGURATION_FILE
    good.write_text(
        json.dumps(
            {
                "images": {
                    "cnpg_operator": "registry.example.invalid/cnpg@sha256:" + "1" * 64,
                    "postgres": "registry.example.invalid/pg@sha256:" + "2" * 64,
                },
                "operator_values": {},
            }
        ),
        encoding="utf-8",
    )
    parsed = load_database_configuration(good)
    assert parsed["images"]["postgres"].endswith("2" * 64)

    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps(
            {
                "images": {"cnpg_operator": "registry.example.invalid/cnpg:1.26", "postgres": "pg:17"},
                "operator_values": {},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(DeploymentInputError, match="digest"):
        load_database_configuration(bad)
    assert CNPG_CHART_ARCHIVE.endswith(".tgz")
    assert DATABASE_IMAGES_ARCHIVE.endswith(".tar.zst")
    assert hashlib.sha256(b"x").hexdigest()


def test_database_custody_persists_value_free_metadata_and_refuses_system_id_drift(tmp_path: Path):
    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="a" * 64) as state:
        custody = DatabaseCustody.load(state, backup_bucket="synthetic-db-backups")
        custody.record_tls(server_serial="aa11", client_serial="bb22")
        custody.record_contracts(contracts_sha256="c" * 64)
        custody.verify_or_record_system_identifier("7412345678901234567")
        custody.verify_or_record_system_identifier("7412345678901234567")
        with pytest.raises(DeploymentInputError, match="does not match retained custody"):
            custody.verify_or_record_system_identifier("9999999999999999999")
        stored = json.loads((state_root / "database-custody.json").read_text(encoding="utf-8"))
        assert stored["server_cert_serial"] == "aa11"
        assert stored["client_cert_serial"] == "bb22"
        assert stored["system_identifier"] == "7412345678901234567"
        assert "password" not in json.dumps(stored).lower()


def test_extract_cnpg_chart_validates_chart_version_independently(tmp_path: Path):
    import tarfile

    chart_path = tmp_path / CNPG_CHART_ARCHIVE
    chart_yaml = b"apiVersion: v2\nname: cloudnative-pg\nversion: 0.24.0\n"
    with tarfile.open(chart_path, "w:gz") as archive:
        import io

        info = tarfile.TarInfo("cloudnative-pg/Chart.yaml")
        info.size = len(chart_yaml)
        archive.addfile(info, io.BytesIO(chart_yaml))
    extracted = extract_cnpg_chart(chart_path, tmp_path / "out", "0.24.0")
    assert (extracted / "Chart.yaml").is_file()
    with pytest.raises(DeploymentInputError, match="chart"):
        extract_cnpg_chart(chart_path, tmp_path / "out-bad", "1.0.0")


def test_verify_database_prerequisites_refuses_unfinished_storage_with_fsid(tmp_path: Path):
    from onprem_contract_custody import ContractCustody
    from onprem_policy import DUTIES
    from onprem_storage_custody import StorageContractCustody

    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="a" * 64) as state:
        # Build a real completed P02 ContractCustody record without any internal mocking.
        contracts = ContractCustody(state)
        for duty, (ns, account, controller) in DUTIES.items():
            spec: dict[str, object] = {
                "serviceAccountName": account,
                "containers": [{"name": duty, "image": "registry.example.invalid/" + duty + "@sha256:" + "a" * 64}],
            }
            if duty == "kube-vip":
                spec["automountServiceAccountToken"] = False
            contracts.retain(duty, [{"component": duty, "namespace": ns, "controller": controller, "spec": spec}])
        contracts.finish()
        state.checkpoint("ready")

        # Record a Ceph FSID without completing P03 storage readiness.
        storage = StorageCustody(state)
        storage.record_cluster("11111111-1111-1111-1111-111111111111")
        assert StorageContractCustody(state).value["complete"] is False
        assert storage.value["storage_ready"] is False
        with pytest.raises(DeploymentInputError, match="P03"):
            _verify_database_prerequisites(state)
        with pytest.raises(DeploymentInputError, match="confirmed OSD"):
            storage.mark_ready(expected_hosts={"platform-1"})


def test_storage_custody_migrates_legacy_document_without_storage_ready(tmp_path: Path):
    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="a" * 64) as state:
        legacy = {
            "schema": "bigrae.storage-custody.v1",
            "installation_id": state.installation_id,
            "binding": state.value["binding"],
            "fsid": "11111111-1111-1111-1111-111111111111",
            "disks_confirmed": True,
            "hosts": {},
            "storage_contracts_sha256": "b" * 64,
        }
        custody_path = state_root / "storage-custody.json"
        custody_path.write_text(json.dumps(legacy), encoding="utf-8")
        custody_path.chmod(0o600)
        loaded = StorageCustody(state)
        assert loaded.value["storage_ready"] is False
        assert loaded.value["fsid"] == "11111111-1111-1111-1111-111111111111"


def test_database_kubectl_calls_use_variadic_args_and_quiet_psql(tmp_path: Path):
    from types import SimpleNamespace

    from onprem_access import HostAccess
    from onprem_database import _apply_json_manifests, _verify_duties_on_primary, _verify_provisioned_secrets

    recorded: list[tuple[list[str], str | None]] = []
    secret_obj = {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "Opaque",
        "metadata": {"name": "postgres-ca-bundle", "namespace": "bigrae-database"},
        "data": {"ca.crt": "Y2E="},
    }

    class _Runner:
        def run(self, command: list[str], *, input_text: str | None = None, **_kwargs):
            recorded.append((list(command), input_text))
            cmd_str = " ".join(command)
            if "get secret" in cmd_str:
                return SimpleNamespace(stdout=json.dumps(secret_obj))
            if "jsonpath={.status.currentPrimary}" in cmd_str:
                return SimpleNamespace(stdout="bigrae-postgres-1\n")
            return SimpleNamespace(stdout="")

    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text("", encoding="utf-8")
    access = HostAccess(host="192.0.2.18", config=ssh_cfg, runner=_Runner())  # type: ignore[arg-type]

    _apply_json_manifests(access, [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "bigrae-database"}}])
    _verify_provisioned_secrets(access, [secret_obj])
    _verify_duties_on_primary(access, _sample_onprem_settings())

    assert any("apply --server-side -f -" in " ".join(cmd) for cmd, _ in recorded)
    assert any("get secret postgres-ca-bundle" in " ".join(cmd) for cmd, _ in recorded)
    assert any("psql -q -v ON_ERROR_STOP=1 -U postgres -tA" in " ".join(cmd) for cmd, _ in recorded)

    mismatched = {**secret_obj, "data": {"ca.crt": "d3Jvbmc="}}
    with pytest.raises(DeploymentInputError, match="content did not match"):
        _verify_provisioned_secrets(access, [mismatched])


def test_validate_rendered_cnpg_deployment_enforces_exact_image_and_sa():
    from onprem_database import _pin_rendered_cnpg_operator_images, _validate_rendered_cnpg_deployment

    pinned = "registry.example.invalid/cnpg-operator@sha256:" + "b" * 64
    raw = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n"
        "  name: cloudnative-pg-controller-manager\n  namespace: cnpg-system\n"
        "spec:\n  template:\n    spec:\n      serviceAccountName: cnpg-manager\n"
        "      containers:\n        - name: manager\n          image: registry.example.invalid/cnpg-operator:1.26.0\n"
        "          env:\n            - name: OPERATOR_IMAGE_NAME\n"
        "              value: registry.example.invalid/cnpg-operator:1.26.0\n"
    )
    good = _pin_rendered_cnpg_operator_images(raw, operator_image=pinned)
    assert f"value: {pinned}" in good
    _validate_rendered_cnpg_deployment(good, operator_image=pinned)
    bad = good.replace(pinned, "registry.example.invalid/cnpg-operator:latest")
    with pytest.raises(DeploymentInputError, match="image"):
        _validate_rendered_cnpg_deployment(bad, operator_image=pinned)


def test_database_predecessor_bindings_allow_release_upgrade_from_database_ready(tmp_path: Path):
    from onprem_database import _database_settings_and_bindings

    example_path = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem.yaml"
    root = yaml.safe_load(example_path.read_text(encoding="utf-8"))
    settings = _sample_onprem_settings().model_dump(mode="json")
    prev_digest = "sha256:" + "1" * 64
    new_digest = "sha256:" + "2" * 64
    root["settings"] = {**settings, "release_manifest_digest": prev_digest}
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(root), encoding="utf-8")
    _, _, prev_binding, _ = _database_settings_and_bindings(inputs)

    root["settings"]["release_manifest_digest"] = new_digest
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(root), encoding="utf-8")
    _, _, new_binding, predecessors = _database_settings_and_bindings(inputs, previous_release_digest=prev_digest)
    assert new_binding != prev_binding
    assert prev_binding in predecessors


def test_parse_workload_credentials_and_append_only_bucket_policy():
    from onprem_database import _parse_workload_credentials
    from onprem_storage_manifests import build_rgw_append_only_bucket_policy

    settings = _sample_onprem_settings()
    raw = json.dumps({"portal_app_login": "synthetic-strong-password-1234"})
    verifiers = _parse_workload_credentials(raw, settings)
    assert verifiers["portal_app_login"].startswith("SCRAM-SHA-256$4096:")
    assert "synthetic-strong-password-1234" not in verifiers["portal_app_login"]
    with pytest.raises(DeploymentInputError, match="declared login"):
        _parse_workload_credentials(json.dumps({}), settings)

    policy = build_rgw_append_only_bucket_policy("synthetic-db-backups", "dedicated-bucket-database-backups")
    stmt = policy["Statement"][0]
    assert stmt["Effect"] == "Deny"
    assert "s3:DeleteObject" in stmt["Action"]
    assert "s3:DeleteObjectVersion" in stmt["Action"]
    assert "s3:DeleteBucket" in stmt["Action"]
    assert "s3:PutBucketPolicy" in stmt["Action"]
    assert "s3:PutBucketAcl" in stmt["Action"]
    assert "s3:PutObjectAcl" in stmt["Action"]
    assert "s3:PutObjectVersionAcl" in stmt["Action"]


def test_verify_backup_credentials_match_p03_rejects_foreign_keys(tmp_path: Path):
    import base64
    from types import SimpleNamespace

    from onprem_access import HostAccess
    from onprem_database import _verify_backup_credentials_match_p03

    secret_obj = {
        "data": {
            "AccessKey": base64.b64encode(b"P03ACCESSKEY123").decode("ascii"),
            "SecretKey": base64.b64encode(b"P03SECRETKEY123").decode("ascii"),
        }
    }

    class _Runner:
        def run(self, command: list[str], **_kwargs):
            return SimpleNamespace(stdout=json.dumps(secret_obj))

    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text("", encoding="utf-8")
    access = HostAccess(host="192.0.2.18", config=ssh_cfg, runner=_Runner())  # type: ignore[arg-type]

    _verify_backup_credentials_match_p03(access, access_key="P03ACCESSKEY123", secret_key="P03SECRETKEY123")
    with pytest.raises(DeploymentInputError, match="database-backups principal"):
        _verify_backup_credentials_match_p03(access, access_key="OTHERACCESSKEY", secret_key="OTHERSECRETKEY")


def test_storage_contract_lineage_survives_consecutive_binding_transitions(tmp_path: Path):
    from onprem_contract_custody import ContractCustody
    from onprem_policy import DUTIES
    from onprem_storage_custody import StorageContractCustody
    from onprem_storage_policy import STEADY_STORAGE_DUTIES, STORAGE_DUTIES

    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="1" * 64) as state:
        contracts = ContractCustody(state)
        for duty, (ns, account, controller) in DUTIES.items():
            spec: dict[str, object] = {
                "serviceAccountName": account,
                "containers": [{"name": duty, "image": "registry.example.invalid/" + duty + "@sha256:" + "a" * 64}],
            }
            if duty == "kube-vip":
                spec["automountServiceAccountToken"] = False
            contracts.retain(duty, [{"component": duty, "namespace": ns, "controller": controller, "spec": spec}])
        contracts.finish()
        state.checkpoint("ready")

        storage = StorageCustody(state)
        storage.confirm_disks()
        storage.record_cluster("11111111-1111-1111-1111-111111111111")
        storage.record_disk(
            "platform-1",
            hardware_id="hw-1",
            data_disk_serial="disk-1",
            luks_uuid="22222222-2222-2222-2222-222222222222",
            osd_id=0,
            osd_fsid="33333333-3333-3333-3333-333333333333",
        )
        sc = StorageContractCustody(state)
        for duty in sorted(STEADY_STORAGE_DUTIES):
            ns, account, controller = STORAGE_DUTIES[duty]
            sc.retain(
                duty,
                [
                    {
                        "component": duty,
                        "namespace": ns,
                        "controller": controller,
                        "spec": {
                            "serviceAccountName": account,
                            "containers": [
                                {"name": duty, "image": "registry.example.invalid/" + duty + "@sha256:" + "b" * 64}
                            ],
                        },
                    }
                ],
            )
        sc.finish()
        sc.storage.mark_ready(expected_hosts={"platform-1"})
        assert sc.storage.value["storage_ready"] is True

        # Consecutive transitions R1 -> R2 -> R3 preserve storage_ready and completed contracts.
        sc.authorize_binding_transition("2" * 64)
        sc.authorize_binding_transition("3" * 64)
        assert sc.value["binding"] == "3" * 64
        assert sc.storage.value["storage_ready"] is True
        reloaded = StorageContractCustody(state, accepted_bindings={"3" * 64})
        assert reloaded.value["complete"] is True


def test_parse_backup_credentials_and_custody_error_paths(tmp_path: Path):
    from onprem_database import _parse_backup_credentials

    ak, sk = _parse_backup_credentials(json.dumps({"access_key_id": "AKIA123456", "secret_access_key": "SECRET123456"}))
    assert ak == "AKIA123456" and sk == "SECRET123456"
    for bad in (
        "not-json",
        json.dumps({"access_key_id": "short", "secret_access_key": "short"}),
        json.dumps({"a": "b"}),
    ):
        with pytest.raises(DeploymentInputError, match="backup credentials"):
            _parse_backup_credentials(bad)

    state_root = tmp_path / "state"
    with foundation_state(state_root, binding="a" * 64) as state:
        with pytest.raises(DeploymentInputError, match="missing for an already-ready"):
            DatabaseCustody.load(state, backup_bucket="synthetic-db-backups", require_existing=True)
        custody = DatabaseCustody.load(state, backup_bucket="synthetic-db-backups")
        with pytest.raises(DeploymentInputError, match="system_identifier is invalid"):
            custody.verify_or_record_system_identifier("not-a-number")
        (state_root / "database-custody.json").write_text("{bad json", encoding="utf-8")
        with pytest.raises(DeploymentInputError, match="unsafe, malformed, or foreign"):
            DatabaseCustody.load(state, backup_bucket="synthetic-db-backups")


def _make_fake_db_runner(
    tmp_path: Path,
    *,
    rendered_chart: str,
    status_payload: dict[str, object],
    p03_secret: dict[str, object],
    applied_secrets: dict[str, dict[str, object]],
    commands: list[list[str]],
    verify_output: str = "",
):
    from types import SimpleNamespace

    class _FakeRunner:
        def run(self, command: list[str], *, input_text: str | None = None, **_kwargs):
            commands.append(list(command))
            joined = " ".join(command)
            if command[:2] == ["helm", "template"]:
                return SimpleNamespace(stdout=rendered_chart)
            if "mktemp -d" in joined:
                return SimpleNamespace(stdout=f"{tmp_path}/stage-123\n")
            if "apply --server-side -f -" in joined and input_text and input_text.lstrip().startswith("{"):
                bundle = json.loads(input_text)
                for item in bundle.get("items", []):
                    if item.get("kind") == "Secret":
                        applied_secrets[item["metadata"]["name"]] = item
                return SimpleNamespace(stdout="")
            if "get secret rook-ceph-object-user-" in joined:
                return SimpleNamespace(stdout=json.dumps(p03_secret))
            if "get secret " in joined:
                parts = joined.split()
                secret_name = parts[parts.index("secret") + 1]
                return SimpleNamespace(stdout=json.dumps(applied_secrets[secret_name]))
            if "jsonpath={.status.currentPrimary}" in joined:
                has_primary = bool(status_payload["status"].get("currentPrimary"))  # type: ignore[union-attr]
                return SimpleNamespace(stdout="bigrae-postgres-1\n" if has_primary else "")
            if "get cluster " in joined:
                return SimpleNamespace(stdout=json.dumps(status_payload))
            if "SELECT system_identifier" in joined:
                return SimpleNamespace(stdout="7412345678901234567\n")
            if "psql -q -v ON_ERROR_STOP=1" in joined:
                return SimpleNamespace(stdout=verify_output)
            return SimpleNamespace(stdout="")

    return _FakeRunner()


def _sample_db_fixture(tmp_path: Path):
    """Build shared synthetic CNPG chart, status, P03 secret, and HostAccess objects for unit tests."""
    import base64

    from onprem_access import HostAccess

    settings = _sample_onprem_settings()
    rendered_chart = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n"
        "  name: cloudnative-pg-controller-manager\n  namespace: cnpg-system\n"
        "spec:\n  template:\n    spec:\n      serviceAccountName: cnpg-manager\n"
        "      containers:\n        - name: manager\n          image: registry.example.invalid/cnpg-operator:1.26.0\n"
        "          env:\n            - name: OPERATOR_IMAGE_NAME\n"
        "              value: registry.example.invalid/cnpg-operator:1.26.0\n"
    )
    ready_status: dict[str, object] = {
        "status": {
            "readyInstances": 3,
            "currentPrimary": "bigrae-postgres-1",
            "lastSuccessfulBackup": "2026-12-20T00:00:00Z",
            "conditions": [
                {"type": "Ready", "status": "True"},
                {"type": "ContinuousArchiving", "status": "True"},
            ],
        }
    }
    p03_secret: dict[str, object] = {
        "data": {
            "AccessKey": base64.b64encode(b"BACKUPKEY123").decode("ascii"),
            "SecretKey": base64.b64encode(b"BACKUPSEC123").decode("ascii"),
        }
    }
    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text("", encoding="utf-8")
    commands: list[list[str]] = []
    runner = _make_fake_db_runner(
        tmp_path,
        rendered_chart=rendered_chart,
        status_payload=ready_status,
        p03_secret=p03_secret,
        applied_secrets={},
        commands=commands,
    )
    access_map = {
        h.name: HostAccess(host=str(h.management_address), config=ssh_cfg, runner=runner)  # type: ignore[arg-type]
        for h in settings.inventory.platform_hosts
    }
    primary = access_map[min(settings.inventory.platform_hosts, key=lambda h: h.name).name]
    return settings, rendered_chart, ready_status, p03_secret, ssh_cfg, commands, runner, access_map, primary


def test_database_operator_install_image_import_wait_and_duty_reconciliation(tmp_path: Path):
    from onprem_access import HostAccess
    from onprem_database import (
        _import_database_images,
        _install_cnpg_operator,
        _reconcile_duties_on_primary,
        _verify_duties_on_primary,
        _wait_for_cluster_and_read_identity,
    )

    settings, rendered_chart, ready_status, p03_secret, ssh_cfg, commands, runner, access_map, primary = (
        _sample_db_fixture(tmp_path)
    )
    op_image = "registry.example.invalid/cnpg-operator@sha256:" + "b" * 64
    img_archive = tmp_path / DATABASE_IMAGES_ARCHIVE
    img_archive.write_bytes(b"fake-zstd-images")
    img_digest = "sha256:" + hashlib.sha256(b"fake-zstd-images").hexdigest()
    _import_database_images(access_map, settings, img_archive, img_digest)
    assert sum(1 for c in commands if c[0] == "scp") == len(settings.inventory.platform_hosts)

    chart_dir = tmp_path / "chart"
    chart_dir.mkdir()
    workdir = tmp_path / "work"
    workdir.mkdir()
    _install_cnpg_operator(
        primary,
        chart_dir,
        operator_image=op_image,
        operator_values={"replicaCount": 1},
        workdir=workdir,
        runner=runner,  # type: ignore[arg-type]
    )
    assert (workdir / "cnpg-values.json").is_file()
    assert _wait_for_cluster_and_read_identity(primary) == "7412345678901234567"
    _reconcile_duties_on_primary(primary, settings)
    _verify_duties_on_primary(primary, settings)

    def _access(payload: dict[str, object], verify_output: str = "") -> HostAccess:
        fake = _make_fake_db_runner(
            tmp_path,
            rendered_chart=rendered_chart,
            status_payload=payload,
            p03_secret=p03_secret,
            applied_secrets={},
            commands=[],
            verify_output=verify_output,
        )
        return HostAccess(host="192.0.2.18", config=ssh_cfg, runner=fake)  # type: ignore[arg-type]

    no_primary_status = {**ready_status, "status": {**ready_status["status"], "currentPrimary": ""}}  # type: ignore[dict-item]
    bad_primary = _access(no_primary_status)
    with pytest.raises(DeploymentInputError, match="without currentPrimary"):
        _wait_for_cluster_and_read_identity(bad_primary)
    with pytest.raises(DeploymentInputError, match="without a currentPrimary"):
        _reconcile_duties_on_primary(bad_primary, settings)
    with pytest.raises(DeploymentInputError, match="without a currentPrimary"):
        _verify_duties_on_primary(bad_primary, settings)
    with pytest.raises(DeploymentInputError, match="violations"):
        _verify_duties_on_primary(_access(ready_status, verify_output="bad\n"), settings)
    with pytest.raises(DeploymentInputError, match="did not reach 3/3 Ready"):
        _wait_for_cluster_and_read_identity(_access({"status": {"readyInstances": 1}}), timeout_seconds=0)


def test_deploy_and_verify_database_end_to_end(tmp_path: Path):
    from installation.onprem_release import ArtifactPin, DatabaseArtifacts, OnpremReleaseManifest

    from onprem_access import HostAccess
    from onprem_database import (
        DatabaseRunOptions,
        _check_existing_system_identifier,
        _DatabaseDeployTarget,
        _DatabaseReleaseBundle,
        _deploy_and_verify_database,
        _load_database_inputs,
    )

    settings, rendered_chart, _ready_status, p03_secret, ssh_cfg, _commands, runner, access_map, primary = (
        _sample_db_fixture(tmp_path)
    )
    op_image = "registry.example.invalid/cnpg-operator@sha256:" + "b" * 64
    pg_image = "registry.example.invalid/postgres@sha256:" + "c" * 64
    bad_runner = _make_fake_db_runner(
        tmp_path,
        rendered_chart=rendered_chart,
        status_payload={"status": {"currentPrimary": ""}},
        p03_secret=p03_secret,
        applied_secrets={},
        commands=[],
    )
    bad_primary = HostAccess(host="192.0.2.18", config=ssh_cfg, runner=bad_runner)  # type: ignore[arg-type]

    ca_pem, srv_crt, srv_key, cli_crt, cli_key = _generate_ca_and_certs()
    inputs_dir = tmp_path / "inputs"
    (inputs_dir / "trust").mkdir(parents=True)
    for name, content in (
        ("trust/ca.pem", ca_pem),
        ("trust/srv.pem", srv_crt),
        ("trust/srv.key", srv_key),
        ("trust/cli.pem", cli_crt),
        ("trust/cli.key", cli_key),
        ("trust/backup.json", json.dumps({"access_key_id": "BACKUPKEY123", "secret_access_key": "BACKUPSEC123"})),
        ("trust/workloads.json", json.dumps({"portal_app_login": "synthetic-strong-password-1234"})),
    ):
        file_path = inputs_dir / name
        file_path.write_text(content, encoding="utf-8")
        file_path.chmod(0o600)
    settings = settings.model_copy(update={"ca_bundle_ref": "file:trust/ca.pem"})
    options = DatabaseRunOptions(
        inputs=inputs_dir,
        release=tmp_path / "release",
        state_root=tmp_path / "state",
        server_cert_ref="file:trust/srv.pem",
        server_key_ref="file:trust/srv.key",
        client_cert_ref="file:trust/cli.pem",
        client_key_ref="file:trust/cli.key",
        backup_credentials_ref="file:trust/backup.json",
        workload_credentials_ref="file:trust/workloads.json",
    )
    loaded = _load_database_inputs(options, settings)
    img_archive = tmp_path / DATABASE_IMAGES_ARCHIVE
    img_archive.write_bytes(b"fake-zstd-images")
    img_digest = "sha256:" + hashlib.sha256(b"fake-zstd-images").hexdigest()
    pin = ArtifactPin(
        version="0.24.0",
        origin="https://example.invalid/artifacts",
        architecture="amd64",
        digest=img_digest,
    )
    manifest = OnpremReleaseManifest.model_construct(
        database=DatabaseArtifacts(cnpg_chart=pin, database_images=pin, database_configuration=pin)
    )
    chart_dir = tmp_path / "chart"
    chart_dir.mkdir()
    workdir = tmp_path / "work"
    workdir.mkdir()
    with foundation_state(tmp_path / "deploy-state", binding="a" * 64) as state:
        custody = DatabaseCustody.load(state, backup_bucket=settings.database.backup_bucket)
        _check_existing_system_identifier(primary, custody)
        _deploy_and_verify_database(
            _DatabaseDeployTarget(
                primary=primary,
                access=access_map,
                settings=settings,
                workdir=workdir,
                runner=runner,  # type: ignore[arg-type]
            ),
            _DatabaseReleaseBundle(
                manifest=manifest,
                staged={DATABASE_IMAGES_ARCHIVE: img_archive},
                configuration={"images": {"cnpg_operator": op_image, "postgres": pg_image}, "operator_values": {}},
                chart_dir=chart_dir,
            ),
            loaded,
            custody,
        )
        assert custody.value["system_identifier"] == "7412345678901234567"
        assert custody.value["contracts_sha256"] is not None
        _check_existing_system_identifier(primary, custody)
        with pytest.raises(DeploymentInputError, match="no currentPrimary pod"):
            _check_existing_system_identifier(bad_primary, custody)


def test_database_tls_artifacts_and_cli_parser_edge_cases(tmp_path: Path):
    import io
    import tarfile

    from cli import _build_parser
    from onprem_database_artifacts import stage_database_artifacts
    from onprem_database_tls import _load_certs, _load_private_key

    # CLI subparser wiring for onprem-database.
    args = _build_parser().parse_args(
        [
            "onprem-database",
            "--inputs",
            str(tmp_path / "in"),
            "--release",
            str(tmp_path / "rel"),
            "--state",
            str(tmp_path / "state"),
            "--server-cert-ref",
            "file:s.pem",
            "--server-key-ref",
            "file:s.key",
            "--client-cert-ref",
            "file:c.pem",
            "--client-key-ref",
            "file:c.key",
            "--backup-credentials-ref",
            "file:b.json",
            "--workload-credentials-ref",
            "file:w.json",
        ]
    )
    assert args.command == "onprem-database"

    # TLS PEM validation edge cases.
    for bad_pem in ("not pem", ""):
        with pytest.raises(DeploymentInputError, match="certificate bundle"):
            _load_certs(bad_pem)
    with pytest.raises(DeploymentInputError, match="private key is not valid PEM"):
        _load_private_key("not a key")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    unsupported_key = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode("utf-8")
    )
    with pytest.raises(DeploymentInputError, match="RSA"):
        _load_private_key(unsupported_key)
    ca_pem, srv_crt, srv_key, cli_crt, cli_key = _generate_ca_and_certs(
        server_eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    with pytest.raises(DeploymentInputError, match="ExtendedKeyUsage"):
        verify_database_tls_material(
            ca_pem=ca_pem,
            server_cert_pem=srv_crt,
            server_key_pem=srv_key,
            client_cert_pem=cli_crt,
            client_key_pem=cli_key,
        )

    # Artifact error paths: missing database manifest, symlink archive, traversal archive, bad config.
    from installation.onprem_release import OnpremReleaseManifest

    with pytest.raises(DeploymentInputError, match="complete database artifacts"):
        stage_database_artifacts(tmp_path, tmp_path / "stage", OnpremReleaseManifest.model_construct(database=None))

    sym_archive = tmp_path / "sym.tgz"
    with tarfile.open(sym_archive, "w:gz") as archive:
        sym = tarfile.TarInfo("cloudnative-pg/link")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        archive.addfile(sym)
    with pytest.raises(DeploymentInputError, match="forbidden special"):
        extract_cnpg_chart(sym_archive, tmp_path / "sym-out", "0.24.0")

    trav_archive = tmp_path / "trav.tgz"
    with tarfile.open(trav_archive, "w:gz") as archive:
        info = tarfile.TarInfo("../escape.txt")
        data = b"x"
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    with pytest.raises(DeploymentInputError, match="escapes"):
        extract_cnpg_chart(trav_archive, tmp_path / "trav-out", "0.24.0")

    for payload in (
        "{bad",
        json.dumps({"images": {}}),
        json.dumps({"images": {"cnpg_operator": "x", "postgres": "y"}, "operator_values": []}),
    ):
        cfg = tmp_path / "cfg.json"
        cfg.write_text(payload, encoding="utf-8")
        with pytest.raises(DeploymentInputError):
            load_database_configuration(cfg)
