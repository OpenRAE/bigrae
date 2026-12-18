"""Dedicated P03 Ceph storage installation, custody, admission, and rerun behavior."""

from __future__ import annotations

import copy
import datetime
import hashlib
import hmac
import http.server
import io
import json
import socket
import ssl
import subprocess
import sys
import tarfile
import threading
import urllib.parse
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError

ROOT = Path(__file__).resolve().parents[3]


def _tls_pem_files(directory: Path) -> None:
    now = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic Storage CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=5))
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
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    sans = [
        x509.DNSName("objects.example.invalid"),
        x509.DNSName("rook-ceph-rgw-dedicated-store.rook-ceph.svc"),
        x509.DNSName("rook-ceph-rgw-dedicated-store.rook-ceph.svc.cluster.local"),
        x509.DNSName("localhost"),
    ]
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "objects.example.invalid")]))
        .issuer_name(ca_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=90))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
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
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    trust = directory / "trust"
    trust.mkdir(mode=0o700, exist_ok=True)
    for name, payload in (
        ("installation-ca.pem", ca_cert.public_bytes(serialization.Encoding.PEM)),
        ("rgw-cert.pem", leaf_cert.public_bytes(serialization.Encoding.PEM)),
        (
            "rgw-key.pem",
            leaf_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        ),
    ):
        target = trust / name
        target.write_bytes(payload)
        target.chmod(0o600)


def _storage_settings() -> OnpremSettings:
    data = yaml.safe_load((ROOT / "shifter/installation/examples/onprem.yaml").read_text())["settings"]
    for index, host in enumerate(data["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    data["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    data["storage"] = {
        "rgw_hostname": "objects.example.invalid",
        "rgw_tls_cert_ref": "file:trust/rgw-cert.pem",
        "rgw_tls_key_ref": "file:trust/rgw-key.pem",
        "block_pool_quota_gib": 128,
        "object_pool_quota_gib": 64,
        "nearfull_percent": 80,
        "backfillfull_percent": 85,
        "full_percent": 90,
        "buckets": [
            {"duty": "uploads", "name": "synthetic-uploads", "max_size_gib": 16, "max_objects": 10000},
            {"duty": "artifacts", "name": "synthetic-artifacts", "max_size_gib": 32, "max_objects": 5000},
        ],
    }
    return OnpremSettings.model_validate(data)


def test_deploy_parser_recognizes_onprem_storage_command():
    import cli

    args = cli._build_parser().parse_args(
        [
            "onprem-storage",
            "--inputs",
            "/operator/inputs",
            "--release",
            "/operator/release",
            "--state",
            "/operator/state",
            "--confirm-disks",
            "synthetic",
        ]
    )
    assert args.command == "onprem-storage"
    assert args.confirm_disks == "synthetic"


def test_storage_cli_confines_paths_and_sanitizes_failures(monkeypatch, capsys, tmp_path):
    import sys

    import cli
    import onprem_storage
    from gcp_process import GcpCommandError
    from onprem_state import foundation_state

    def failing_run(inputs, release, state_root, *, confirm_disks=""):
        with foundation_state(state_root, binding="a" * 64) as state:
            state.checkpoint("storage-cluster-bound")
        raise GcpCommandError("secret-rgw-access-key-leaked-in-child-stderr")

    monkeypatch.setattr(onprem_storage, "run_storage", failing_run)
    monkeypatch.setenv("BIGRAE_ONPREM_ROOT", str(tmp_path))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "cli",
            "onprem-storage",
            "--inputs",
            str(tmp_path / "inputs"),
            "--release",
            str(tmp_path / "release"),
            "--state",
            str(tmp_path / "state"),
        ],
    )
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 1
    err = capsys.readouterr().err
    assert "Reason: a host or cluster command failed" in err
    assert "Last recorded stage: storage-cluster-bound" in err
    assert "secret-rgw-access-key" not in err


def test_rook_chart_archive_rejects_traversal_and_wrong_version(tmp_path):
    from onprem_storage_artifacts import extract_rook_chart

    bad_archive = tmp_path / "bad.tgz"
    with tarfile.open(bad_archive, "w:gz") as tar:
        tar.addfile(tarfile.TarInfo("../escape.yaml"))
    with pytest.raises(DeploymentInputError):
        extract_rook_chart(bad_archive, tmp_path / "out1", "1.16.0")

    good_archive = tmp_path / "rook-ceph.tgz"
    files = {
        "rook-ceph/Chart.yaml": b"apiVersion: v2\nname: rook-ceph\nversion: 1.16.0\n",
        "rook-ceph/values.yaml": b"{}\n",
    }
    with tarfile.open(good_archive, "w:gz") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    with pytest.raises(DeploymentInputError):
        extract_rook_chart(good_archive, tmp_path / "out2", "1.15.0")
    extracted = extract_rook_chart(good_archive, tmp_path / "out3", "1.16.0")
    assert (extracted / "Chart.yaml").is_file()


def test_storage_manifests_enforce_encryption_replication_tls_quotas_and_retain():
    from onprem_storage_manifests import (
        rgw_tls_secrets,
        rook_operator_values,
        storage_cr_objects,
        storage_network_policies,
    )

    settings = _storage_settings()
    values = rook_operator_values(
        {
            "operator_values": {
                "enableDiscoveryDaemon": True,
                "csi": {"enableCephfsDriver": True, "rookUseCsiOperator": True},
            }
        }
    )
    assert values["currentNamespaceOnly"] is True
    assert values["disableDeviceHotplug"] is True
    assert values["enableDiscoveryDaemon"] is False
    assert values["monitoring"] == {"enabled": False}
    assert values["csi"]["enableRbdDriver"] is True
    assert values["csi"]["enableCephfsDriver"] is False
    assert values["csi"]["enableNFSDriver"] is False
    assert values["csi"]["enableRBDSnapshotter"] is False
    assert values["csi"]["enableVolumeGroupSnapshot"] is False
    assert values["csi"]["rookUseCsiOperator"] is False

    secrets = rgw_tls_secrets("CA-PEM", "CERT-PEM", "KEY-PEM")
    by_name = {item["metadata"]["name"]: item for item in secrets}
    assert by_name["rook-ceph-rgw-dedicated-store-ca"]["stringData"] == {"cabundle": "CA-PEM"}
    assert by_name["rook-ceph-rgw-dedicated-store-tls"]["stringData"] == {"cert": "KEY-PEM\nCERT-PEM"}

    ceph_image = "registry.example.invalid/ceph@sha256:" + "c" * 64
    device_map = {host.name: f"/dev/vdb-{index}" for index, host in enumerate(settings.inventory.platform_hosts)}
    objects = storage_cr_objects(settings, ceph_image=ceph_image, host_devices=device_map)
    kinds = {(item["kind"], item["metadata"]["name"]): item for item in objects}

    cluster = kinds[("CephCluster", "rook-ceph")]
    assert cluster["spec"]["cephVersion"] == {"image": ceph_image}
    assert cluster["spec"]["storage"].get("useAllNodes", False) is False
    assert cluster["spec"]["storage"]["useAllDevices"] is False
    assert cluster["spec"]["storage"]["config"]["encryptedDevice"] == "true"
    assert cluster["spec"]["network"]["connections"]["encryption"]["enabled"] is True
    assert cluster["spec"]["network"]["connections"]["requireMsgr2"] is True
    assert cluster["spec"]["mon"] == {"count": 3}
    assert cluster["spec"]["mgr"] == {"count": 2}
    assert cluster["spec"]["dashboard"].get("enabled", False) is False
    assert cluster["spec"]["crashCollector"] == {"disable": True}

    pool = kinds[("CephBlockPool", "dedicated-rbd")]
    assert pool["spec"]["failureDomain"] == "host"
    assert pool["spec"]["replicated"] == {"size": 3, "requireSafeReplicaSize": True}
    assert pool["spec"]["parameters"]["min_size"] == "2"
    assert pool["spec"]["quotas"]["maxBytes"] == 128 * 1024**3

    sc = kinds[("StorageClass", "dedicated-ceph-block")]
    assert sc["reclaimPolicy"] == "Retain"
    assert "ms_mode=secure" in sc["parameters"]["mapOptions"]

    store = kinds[("CephObjectStore", "dedicated-store")]
    assert store["spec"]["preservePoolsOnDelete"] is True
    assert "port" not in store["spec"]["gateway"]
    assert store["spec"]["gateway"]["securePort"] == 8443
    assert store["spec"]["dataPool"]["quotas"]["maxBytes"] == 64 * 1024**3

    for duty, gib, objs in (("uploads", 16, 10000), ("artifacts", 32, 5000)):
        user = kinds[("CephObjectStoreUser", f"dedicated-bucket-{duty}")]
        assert user["spec"]["quotas"] == {"maxBuckets": 1, "maxSize": f"{gib}G", "maxObjects": objs}
        assert "capabilities" not in user["spec"]

    netpols = storage_network_policies(settings)
    assert any(item["metadata"]["name"] == "foundation-default-deny" for item in netpols)
    assert any(item["metadata"]["name"] == "allow-rgw-consumers" for item in netpols)
    mesh = next(item for item in netpols if item["metadata"]["name"] == "allow-ceph-daemon-mesh")
    ingress_peers = mesh["spec"]["ingress"][0]["from"]
    egress_peers = mesh["spec"]["egress"][0]["to"]
    expected_host_cidrs = {f"{h.platform_address}/32" for h in settings.inventory.platform_hosts}
    assert {"podSelector": {}} in ingress_peers
    assert {peer["ipBlock"]["cidr"] for peer in ingress_peers if "ipBlock" in peer} == expected_host_cidrs
    assert str(settings.network.pod_cidr) not in {
        peer["ipBlock"]["cidr"] for peer in [*ingress_peers, *egress_peers] if "ipBlock" in peer
    }
    assert str(settings.network.platform_cidr) not in {
        peer["ipBlock"]["cidr"] for peer in [*ingress_peers, *egress_peers] if "ipBlock" in peer
    }


def test_health_observation_reports_degraded_redundancy_when_one_host_is_down():
    from onprem_storage_probes import parse_storage_health

    ceph_status = {
        "fsid": "11111111-2222-3333-4444-555555555555",
        "health": {"status": "HEALTH_WARN"},
        "quorum_names": ["a", "b"],
        "osdmap": {"num_osds": 3, "num_up_osds": 2, "num_in_osds": 3, "full": False, "nearfull": False},
        "pgmap": {"pgs_by_state": [{"state_name": "active+undersized+degraded", "count": 64}]},
    }
    osd_dump = {
        "full_ratio": 0.9,
        "backfillfull_ratio": 0.85,
        "nearfull_ratio": 0.8,
        "pools": [
            {"pool_name": "dedicated-rbd", "size": 3, "min_size": 2, "quota_max_bytes": 128 * 1024**3},
            {
                "pool_name": "dedicated-store.rgw.buckets.data",
                "size": 3,
                "min_size": 2,
                "quota_max_bytes": 64 * 1024**3,
            },
        ],
    }
    degraded = parse_storage_health(ceph_status, osd_dump, rgw_https_ready=True, host_separated=True)
    assert degraded.degraded_redundancy is True
    assert degraded.quorum_count == 2
    assert degraded.active_osds == 2

    healthy_status = copy.deepcopy(ceph_status)
    healthy_status["health"]["status"] = "HEALTH_OK"
    healthy_status["quorum_names"] = ["a", "b", "c"]
    healthy_status["osdmap"].update(num_up_osds=3, num_in_osds=3)
    healthy_status["pgmap"]["pgs_by_state"] = [{"state_name": "active+clean", "count": 64}]
    healthy = parse_storage_health(healthy_status, osd_dump, rgw_https_ready=True, host_separated=True)
    assert healthy.degraded_redundancy is False
    assert healthy.health_status == "HEALTH_OK"
    assert healthy.nearfull is False and healthy.backfillfull is False and healthy.full is False

    squid_full_status = copy.deepcopy(healthy_status)
    squid_full_status["osdmap"].pop("full")
    squid_full_status["osdmap"].pop("nearfull")
    squid_full_status["health"] = {
        "status": "HEALTH_ERR",
        "checks": {
            "OSD_FULL": {"severity": "HEALTH_ERR", "summary": {"message": "3 full osd(s)", "count": 3}},
            "OSD_BACKFILLFULL": {"severity": "HEALTH_WARN"},
            "OSD_NEARFULL": {"severity": "HEALTH_WARN"},
        },
    }
    squid_osd_dump = copy.deepcopy(osd_dump)
    squid_osd_dump["flags"] = "sortbitwise,recovery_deletes,purged_snapdirs,pglog_hardlimit"
    squid_osd_dump["pools"][0]["flags_names"] = "hashpspool,full,selfmanaged_snaps"
    full_obs = parse_storage_health(squid_full_status, squid_osd_dump, rgw_https_ready=True, host_separated=True)
    assert full_obs.full is True
    assert full_obs.backfillfull is True
    assert full_obs.nearfull is True


def test_raw_disk_preparation_requires_matching_deployment_confirmation(tmp_path):
    from onprem_storage import verify_disk_confirmation

    with pytest.raises(DeploymentInputError):
        verify_disk_confirmation(deployment_name="synthetic", confirm_disks="", raw_disks_present=True)
    with pytest.raises(DeploymentInputError):
        verify_disk_confirmation(deployment_name="synthetic", confirm_disks="wrong-name", raw_disks_present=True)
    verify_disk_confirmation(deployment_name="synthetic", confirm_disks="synthetic", raw_disks_present=True)
    verify_disk_confirmation(deployment_name="synthetic", confirm_disks="", raw_disks_present=False)


def test_kubelet_rbd_nested_mount_admitted_only_with_verified_retained_ceph_custody():
    from onprem.observe_host import device_backing
    from onprem_hosts import verify_host

    assert device_backing("/dev/rbd0") == [["rbd"]]
    settings = _storage_settings()
    host = settings.inventory.platform_hosts[0]
    install_id = "11111111111111111111111111111111"
    luks_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    observed = {
        "hardware_id": host.hardware_id,
        "os_id": "ubuntu",
        "os_version": "24.04",
        "architecture": "x86_64",
        "boot_serials": [host.boot_disk_serial],
        "sensitive_paths": {
            p: [["lvm", "crypt", "part", "crypto_LUKS", "disk"]]
            for p in ("/", "/var/lib", "/var/log", "/etc", "/usr/local", "/root", "/home", "/tmp", "/var/tmp")  # noqa: S108
        },
        "swap_paths": [],
        "nested_mounts": {"/var/lib/kubelet/pods/abc/volumes/kubernetes.io~csi/pvc-1/mount": [["rbd"]]},
        "disks": [
            {
                "name": "vdb",
                "serial": host.data_disk_serial,
                "type": "disk",
                "fstype": "crypto_LUKS",
                "luks_uuid": luks_uuid,
                "mountpoints": [],
                "children": [{"name": "osd-0", "type": "crypt", "mountpoints": []}],
                "signatures": [{"type": "crypto_LUKS"}],
            }
        ],
        "interfaces": [{"name": "enp2s0", "addresses": [str(host.platform_address)], "mtu": 1500}],
        "machine_id": "a" * 32,
        "owner": {"installation_id": install_id, "hardware_id": host.hardware_id},
        "rke2_present": True,
        "foreign_rke2_inputs": False,
        "rke2_unit_drop_ins": {},
        "token_present": True,
        "cluster_initialized": True,
        "clock_synced": True,
        "tools_ready": True,
        "kernel": "6.8.0",
    }
    retained = {
        host.name: {
            "installation_id": install_id,
            "hardware_id": host.hardware_id,
            "data_disk_serial": host.data_disk_serial,
            "luks_uuid": luks_uuid,
        }
    }
    verify_host(host, observed, installation_id=install_id, mtu=1500, retained_disks=retained)

    lvm_luks = copy.deepcopy(observed)
    lvm_luks["disks"][0] = {
        "name": "vdb",
        "serial": host.data_disk_serial,
        "type": "disk",
        "fstype": "LVM2_member",
        "luks_uuid": luks_uuid,
        "mountpoints": [],
        "children": [
            {
                "name": "ceph--vg-osd--block",
                "type": "lvm",
                "fstype": "crypto_LUKS",
                "luks_uuid": luks_uuid,
                "mountpoints": [],
                "children": [{"name": "dm-osd-0", "type": "crypt", "mountpoints": []}],
            }
        ],
        "signatures": [{"type": "LVM2_member"}],
    }
    verify_host(host, lvm_luks, installation_id=install_id, mtu=1500, retained_disks=retained)

    # Non-kubelet RBD mount or missing retained custody must still be refused.
    bad_mount = copy.deepcopy(observed)
    bad_mount["nested_mounts"] = {"/var/lib/foreign-mount": [["rbd"]]}
    with pytest.raises(DeploymentInputError, match="LUKS"):
        verify_host(host, bad_mount, installation_id=install_id, mtu=1500, retained_disks=retained)

    raw_host = copy.deepcopy(observed)
    raw_host["disks"][0].update(fstype=None, luks_uuid=None, children=[], signatures=[])
    with pytest.raises(DeploymentInputError, match="LUKS"):
        verify_host(host, raw_host, installation_id=install_id, mtu=1500, retained_disks=None)


class LocalRgwTlsServer:
    """In-process HTTPS S3 server enforcing SigV4, maxBuckets=1, versioning, and per-user bucket ownership."""

    def __init__(
        self,
        cert_path: Path,
        key_path: Path,
        users: dict[str, str],
        *,
        allow_anonymous: bool = False,
        allow_extra_buckets: bool = False,
        allow_cross_bucket: bool = False,
        disable_versioning: bool = False,
    ) -> None:
        self.cert_path = cert_path
        self.key_path = key_path
        self.users = dict(users)
        self.allow_anonymous = allow_anonymous
        self.allow_extra_buckets = allow_extra_buckets
        self.allow_cross_bucket = allow_cross_bucket
        self.disable_versioning = disable_versioning
        self.buckets: dict[str, dict[str, object]] = {}
        self._version_seq = 0
        self._lock = threading.Lock()
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    def _verify_sigv4(self, handler: http.server.BaseHTTPRequestHandler, body: bytes) -> str | None:
        auth = handler.headers.get("Authorization", "")
        if not auth:
            return "__anon__" if self.allow_anonymous else None
        if not auth.startswith("AWS4-HMAC-SHA256 "):
            return None
        parts = dict(
            item.strip().split("=", 1) for item in auth.removeprefix("AWS4-HMAC-SHA256 ").split(",") if "=" in item
        )
        cred = parts.get("Credential", "")
        signed_str = parts.get("SignedHeaders", "")
        given_sig = parts.get("Signature", "")
        ak, *scope_parts = cred.split("/")
        sk = self.users.get(ak)
        if sk is None or len(scope_parts) != 4:
            return None
        datestamp, region, service, req_tag = scope_parts
        amz_date = handler.headers.get("x-amz-date", "")
        payload_hash = hashlib.sha256(body).hexdigest()
        if handler.headers.get("x-amz-content-sha256") != payload_hash:
            return "__bad_sha__"
        parsed = urllib.parse.urlsplit(handler.path)
        signed_keys = signed_str.split(";")
        canon_headers = "".join(f"{k}:{(handler.headers.get(k) or '').strip()}\n" for k in signed_keys)
        canon_req = "\n".join([handler.command, parsed.path, parsed.query, canon_headers, signed_str, payload_hash])
        scope = f"{datestamp}/{region}/{service}/{req_tag}"
        sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canon_req.encode("utf-8")).hexdigest()])

        def _sign(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

        k_signing = _sign(_sign(_sign(_sign(("AWS4" + sk).encode("utf-8"), datestamp), region), service), req_tag)
        expected = hmac.new(k_signing, sts.encode("utf-8"), hashlib.sha256).hexdigest()
        return ak if hmac.compare_digest(expected, given_sig) else None

    def _handle_bucket_root(self, method: str, bname: str, caller: str) -> tuple[int, bytes, dict[str, str]]:
        binfo = self.buckets.get(bname)
        if method == "HEAD":
            if binfo is None:
                return 404, b"", {}
            if binfo["owner"] != caller and not self.allow_cross_bucket and caller != "__anon__":
                return 403, b"", {}
            return 200, b"", {}
        if method == "PUT":
            owned = sum(1 for item in self.buckets.values() if item["owner"] == caller)
            if owned >= 1 and not self.allow_extra_buckets:
                return 400, b"<Error><Code>TooManyBuckets</Code></Error>", {}
            if binfo is not None:
                return 409, b"<Error><Code>BucketAlreadyExists</Code></Error>", {}
            self.buckets[bname] = {"owner": caller, "versioning": False, "objects": {}}
            return 200, b"", {}
        if method == "GET":
            if binfo is None:
                return 404, b"", {}
            if (
                binfo["owner"] != caller
                and not self.allow_cross_bucket
                and not (caller == "__anon__" and self.allow_anonymous)
            ):
                return 403, b"<Error><Code>AccessDenied</Code></Error>", {}
            return 200, b"<ListBucketResult/>", {}
        return 405, b"", {}

    def _handle_bucket_member(
        self, method: str, binfo: dict[str, object], key: str, qs: dict[str, list[str]], body: bytes
    ) -> tuple[int, bytes, dict[str, str]]:
        if "versioning" in qs and not key:
            if method == "PUT":
                binfo["versioning"] = b"<Status>Enabled</Status>" in body and not self.disable_versioning
                return 200, b"", {}
            state = "Enabled" if binfo["versioning"] else "Suspended"
            return 200, f"<VersioningConfiguration><Status>{state}</Status></VersioningConfiguration>".encode(), {}
        objects: dict[str, dict[str, bytes]] = binfo["objects"]  # type: ignore[assignment]
        if method == "PUT" and key:
            self._version_seq += 1
            vid = f"v{self._version_seq}" if binfo["versioning"] else ""
            objects.setdefault(key, {})[vid or "null"] = body
            return 200, b"", ({"x-amz-version-id": vid} if vid else {})
        if method == "GET" and key:
            vid = qs.get("versionId", ["null"])[0]
            versions = objects.get(key, {})
            return (200, versions[vid], {}) if vid in versions else (404, b"", {})
        if method == "DELETE" and key:
            vid = qs.get("versionId", ["null"])[0]
            objects.get(key, {}).pop(vid, None)
            return 204, b"", {}
        return 405, b"", {}

    def _dispatch_s3(self, handler: http.server.BaseHTTPRequestHandler) -> tuple[int, bytes, dict[str, str]]:
        length = int(handler.headers.get("Content-Length") or "0")
        body = handler.rfile.read(length) if length > 0 else b""
        caller = self._verify_sigv4(handler, body)
        if caller == "__bad_sha__":
            return 400, b"<Error><Code>XAmzContentSHA256Mismatch</Code></Error>", {}
        if caller is None:
            return 403, b"<Error><Code>AccessDenied</Code></Error>", {}
        parsed = urllib.parse.urlsplit(handler.path)
        segs = [s for s in parsed.path.split("/") if s]
        if not segs:
            return 404, b"", {}
        bname, key = segs[0], "/".join(segs[1:])
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        with self._lock:
            if not key and not parsed.query:
                return self._handle_bucket_root(handler.command, bname, caller)
            binfo = self.buckets.get(bname)
            if binfo is None:
                return 404, b"", {}
            if binfo["owner"] != caller and not self.allow_cross_bucket:
                return 403, b"<Error><Code>AccessDenied</Code></Error>", {}
            return self._handle_bucket_member(handler.command, binfo, key, qs, body)

    def __enter__(self) -> LocalRgwTlsServer:
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _handle(self) -> None:
                code, payload, headers = outer._dispatch_s3(self)
                self.send_response(code)
                self.send_header("Content-Length", str(len(payload)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD" and payload:
                    self.wfile.write(payload)

            do_HEAD = _handle
            do_GET = _handle
            do_PUT = _handle
            do_DELETE = _handle

        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(self.cert_path), keyfile=str(self.key_path))
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        self._httpd = httpd
        self.port = httpd.server_address[1]
        self._thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def closed_ephemeral_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_rgw_s3_probe_script_executes_real_tls_sigv4_versioning_and_scope_denials(tmp_path):
    from onprem_storage_probes import _RGW_S3_PROBE_SCRIPT, _self_signed_wrong_ca_pem

    _tls_pem_files(tmp_path)
    ca_pem = (tmp_path / "trust/installation-ca.pem").read_text()
    cert_path = tmp_path / "trust/rgw-cert.pem"
    key_path = tmp_path / "trust/rgw-key.pem"
    users = {"AK-uploads": "SK-uploads-secret", "AK-artifacts": "SK-artifacts-secret"}
    buckets = [
        {"duty": "uploads", "name": "synthetic-uploads", "access_key": "AK-uploads", "secret_key": users["AK-uploads"]},
        {
            "duty": "artifacts",
            "name": "synthetic-artifacts",
            "access_key": "AK-artifacts",
            "secret_key": users["AK-artifacts"],
        },
    ]

    with LocalRgwTlsServer(cert_path, key_path, users) as srv:
        payload = {
            "endpoint": f"https://localhost:{srv.port}",
            "plaintext_port": closed_ephemeral_port(),
            "ca_pem": ca_pem,
            "wrong_ca_pem": _self_signed_wrong_ca_pem(),
            "buckets": buckets,
        }
        ok = subprocess.run(
            [sys.executable, "-c", _RGW_S3_PROBE_SCRIPT], input=json.dumps(payload), text=True, capture_output=True
        )
        assert ok.returncode == 0 and ok.stdout.strip() == "rgw-ok", ok.stderr
        # Second run verifies idempotent HEAD-before-PUT under maxBuckets=1!
        ok2 = subprocess.run(
            [sys.executable, "-c", _RGW_S3_PROBE_SCRIPT], input=json.dumps(payload), text=True, capture_output=True
        )
        assert ok2.returncode == 0 and ok2.stdout.strip() == "rgw-ok", ok2.stderr

        # Open plaintext port must be rejected.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as plain_listener:
            plain_listener.bind(("127.0.0.1", 0))
            plain_listener.listen(1)
            open_payload = {**payload, "plaintext_port": plain_listener.getsockname()[1]}
            bad_plain = subprocess.run(
                [sys.executable, "-c", _RGW_S3_PROBE_SCRIPT],
                input=json.dumps(open_payload),
                text=True,
                capture_output=True,
            )
            assert bad_plain.returncode != 0 and "plaintext port" in bad_plain.stderr

        # Untrusted CA must fail TLS verification.
        bad_ca_payload = {**payload, "ca_pem": _self_signed_wrong_ca_pem()}
        bad_ca = subprocess.run(
            [sys.executable, "-c", _RGW_S3_PROBE_SCRIPT],
            input=json.dumps(bad_ca_payload),
            text=True,
            capture_output=True,
        )
        assert bad_ca.returncode != 0

    for broken_flag in ("allow_anonymous", "allow_extra_buckets", "allow_cross_bucket", "disable_versioning"):
        with LocalRgwTlsServer(cert_path, key_path, users, **{broken_flag: True}) as broken_srv:
            broken_payload = {
                "endpoint": f"https://localhost:{broken_srv.port}",
                "plaintext_port": closed_ephemeral_port(),
                "ca_pem": ca_pem,
                "wrong_ca_pem": _self_signed_wrong_ca_pem(),
                "buckets": buckets,
            }
            failed = subprocess.run(
                [sys.executable, "-c", _RGW_S3_PROBE_SCRIPT],
                input=json.dumps(broken_payload),
                text=True,
                capture_output=True,
            )
            assert failed.returncode != 0, f"Expected probe failure for {broken_flag}"
