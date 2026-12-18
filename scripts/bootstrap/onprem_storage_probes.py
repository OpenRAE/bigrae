"""Native Ceph health, replication, encryption, RGW TLS, scoped bucket, and policy probes."""

from __future__ import annotations

import base64
import copy
import json
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from installation.onprem_release import ArtifactPin
from installation.settings_onprem import OnpremSettings

from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_hosts import is_ceph_luks_osd_disk
from onprem_kube import APPLICATION_NAMESPACES, apply, default_deny, namespace
from onprem_probes import restricted_pod
from onprem_storage_custody import StorageCustody, read_storage_recovery, write_storage_recovery
from onprem_storage_manifests import BLOCK_POOL_NAME, RGW_CONSUMER_LABEL
from onprem_storage_policy import STORAGE_INPUT_POLICY_NAME, STORAGE_POD_POLICY_NAME
from onprem_storage_tls import INTERNAL_RGW_SERVICE, OBJECT_STORE_NAME, STORAGE_NAMESPACE
from onprem_types import JsonObject

_DEGRADED_PG_TOKENS = ("degraded", "undersized", "incomplete", "down", "peering", "stale", "unknown")


@dataclass(frozen=True)
class StorageHealthObservation:
    """Bounded, secret-free storage health and redundancy observation."""

    fsid: str
    health_status: str
    quorum_count: int
    active_osds: int
    total_osds: int
    degraded_redundancy: bool
    nearfull: bool
    backfillfull: bool
    full: bool
    rgw_https_ready: bool


def parse_storage_health(
    ceph_status: Mapping[str, object],
    osd_dump: Mapping[str, object],
    *,
    rgw_https_ready: bool,
    host_separated: bool,
) -> StorageHealthObservation:
    """Summarize Ceph quorum, OSD redundancy, and full ratios without leaking secrets or raw logs."""
    health = ceph_status.get("health")
    health_status = str(health.get("status", "UNKNOWN")) if isinstance(health, dict) else "UNKNOWN"
    quorum = ceph_status.get("quorum_names")
    quorum_count = len(quorum) if isinstance(quorum, list) else 0
    osdmap = ceph_status.get("osdmap") if isinstance(ceph_status.get("osdmap"), dict) else {}
    total_osds = int(osdmap.get("num_osds", 0))  # type: ignore[arg-type]
    up_osds = int(osdmap.get("num_up_osds", 0))  # type: ignore[arg-type]
    in_osds = int(osdmap.get("num_in_osds", 0))  # type: ignore[arg-type]
    active_osds = min(up_osds, in_osds)
    pgmap = ceph_status.get("pgmap") if isinstance(ceph_status.get("pgmap"), dict) else {}
    pgs_by_state = pgmap.get("pgs_by_state") if isinstance(pgmap.get("pgs_by_state"), list) else []
    pg_degraded = not pgs_by_state or any(
        isinstance(item, dict)
        and any(token in str(item.get("state_name", "")).lower() for token in _DEGRADED_PG_TOKENS)
        for item in pgs_by_state
    )
    degraded = quorum_count < 3 or total_osds < 3 or active_osds < 3 or not host_separated or pg_degraded
    checks = health.get("checks", {}) if isinstance(health, dict) and isinstance(health.get("checks"), dict) else {}
    flags = set(str(osd_dump.get("flags", "")).split(","))
    pool_flags = {
        token
        for pool in osd_dump.get("pools", [])
        if isinstance(pool, dict)
        for token in str(pool.get("flags_names", "")).split(",")
        if token
    }
    return StorageHealthObservation(
        fsid=str(ceph_status.get("fsid", "")).strip().lower(),
        health_status=health_status,
        quorum_count=quorum_count,
        active_osds=active_osds,
        total_osds=total_osds,
        degraded_redundancy=degraded,
        nearfull=(
            bool(osdmap.get("nearfull"))
            or "nearfull" in flags
            or "OSD_NEARFULL" in checks
            or "POOL_NEAR_FULL" in checks
        ),
        backfillfull="backfillfull" in flags or "OSD_BACKFILLFULL" in checks,
        full=(
            bool(osdmap.get("full"))
            or "full" in flags
            or "full" in pool_flags
            or "OSD_FULL" in checks
            or "POOL_FULL" in checks
        ),
        rgw_https_ready=rgw_https_ready,
    )


_ROOK_ADMIN_ARGS = (
    "--conf=/var/lib/rook/rook-ceph/rook-ceph.config",
    "--keyring=/var/lib/rook/rook-ceph/client.admin.keyring",
)


def ceph_exec(access: HostAccess, *ceph_args: str) -> str:
    """Run one literal Ceph or RGW admin CLI command inside an active rook-ceph-operator Pod."""
    pods = json.loads(
        access.kubectl("get", "pods", "-n", STORAGE_NAMESPACE, "-l", "app=rook-ceph-operator", "-o", "json").stdout
    )["items"]
    ready = [
        item["metadata"]["name"]
        for item in pods
        if any(
            c.get("type") == "Ready" and c.get("status") == "True" for c in item.get("status", {}).get("conditions", [])
        )
    ]
    binary, *rest = ceph_args
    for pod_name in ready:
        res = access.kubectl(
            "exec",
            "-n",
            STORAGE_NAMESPACE,
            pod_name,
            "-c",
            "rook-ceph-operator",
            "--",
            binary,
            *_ROOK_ADMIN_ARGS,
            *rest,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout
    raise DeploymentInputError("no ready Rook operator Pod is available for storage verification")


def _host_separated_osd_map(osd_tree: Mapping[str, object], expected_hosts: set[str]) -> dict[str, int]:
    """Verify each declared platform host owns exactly one active OSD in the CRUSH tree."""
    nodes = osd_tree.get("nodes")
    if not isinstance(nodes, list):
        return {}
    by_id = {item["id"]: item for item in nodes if isinstance(item, dict) and "id" in item}
    mapping: dict[str, int] = {}
    for item in nodes:
        if not isinstance(item, dict) or item.get("type") != "host" or item.get("name") not in expected_hosts:
            continue
        children = [by_id.get(cid) for cid in item.get("children", []) if cid in by_id]
        up_osds = [
            int(child["id"])
            for child in children
            if isinstance(child, dict) and child.get("type") == "osd" and child.get("status") == "up"
        ]
        if len(up_osds) == 1:
            mapping[str(item["name"])] = up_osds[0]
    return mapping if set(mapping) == expected_hosts else {}


def configure_and_verify_replication_and_quotas(
    access: HostAccess, settings: OnpremSettings
) -> tuple[StorageHealthObservation, dict[str, int]]:
    """Apply OSD full ratios, then read back three-host CRUSH separation, pool sizes, and quotas."""
    storage_cfg = settings.storage
    if storage_cfg is None:
        raise DeploymentInputError("storage health verification requires settings.storage")
    ceph_exec(access, "ceph", "osd", "set-nearfull-ratio", f"{storage_cfg.nearfull_percent / 100:.2f}")
    ceph_exec(access, "ceph", "osd", "set-backfillfull-ratio", f"{storage_cfg.backfillfull_percent / 100:.2f}")
    ceph_exec(access, "ceph", "osd", "set-full-ratio", f"{storage_cfg.full_percent / 100:.2f}")

    expected_hosts = {host.name for host in settings.inventory.platform_hosts}
    for _ in range(60):
        status = json.loads(ceph_exec(access, "ceph", "status", "-f", "json"))
        osd_dump = json.loads(ceph_exec(access, "ceph", "osd", "dump", "-f", "json"))
        osd_tree = json.loads(ceph_exec(access, "ceph", "osd", "tree", "-f", "json"))
        host_osds = _host_separated_osd_map(osd_tree, expected_hosts)
        obs = parse_storage_health(status, osd_dump, rgw_https_ready=True, host_separated=bool(host_osds))
        if not obs.degraded_redundancy and obs.health_status == "HEALTH_OK":
            break
        time.sleep(5)
    else:
        raise DeploymentInputError("Ceph cluster did not reach three-host healthy quorum and placement")

    pools = {
        str(pool["pool_name"]): pool
        for pool in osd_dump.get("pools", [])
        if isinstance(pool, dict) and "pool_name" in pool
    }
    required_pools = [
        BLOCK_POOL_NAME,
        f"{OBJECT_STORE_NAME}.rgw.buckets.data",
        f"{OBJECT_STORE_NAME}.rgw.buckets.index",
        f"{OBJECT_STORE_NAME}.rgw.meta",
    ]
    for name in required_pools:
        pool = pools.get(name)
        if pool is None or pool.get("size") != 3 or pool.get("min_size") != 2:
            raise DeploymentInputError("Ceph pool replication does not enforce size 3 and min_size 2")
    if pools[BLOCK_POOL_NAME].get("quota_max_bytes") != storage_cfg.block_pool_quota_gib * 1024**3:
        raise DeploymentInputError("Ceph block pool byte quota readback did not match declared settings")
    if (
        pools[f"{OBJECT_STORE_NAME}.rgw.buckets.data"].get("quota_max_bytes")
        != storage_cfg.object_pool_quota_gib * 1024**3
    ):
        raise DeploymentInputError("Ceph RGW data pool byte quota readback did not match declared settings")
    return obs, host_osds


def retain_and_verify_osd_encryption(
    primary: HostAccess,
    access: Mapping[str, HostAccess],
    settings: OnpremSettings,
    custody: StorageCustody,
    *,
    host_osds: Mapping[str, int],
    recovery_material: str,
) -> None:
    """Verify LUKS OSD backing on every host, record ownership, and write encrypted offline key custody."""
    observer = (get_repo_root() / "scripts/bootstrap/onprem/observe_host.py").read_text(encoding="utf-8")
    osd_uuids = {
        int(item["osd"]): str(item["uuid"]).strip().lower()
        for item in json.loads(ceph_exec(primary, "ceph", "osd", "dump", "-f", "json")).get("osds", [])
        if isinstance(item, dict) and "osd" in item and "uuid" in item
    }
    keys: dict[str, str] = {}
    for host in sorted(settings.inventory.platform_hosts, key=lambda item: item.name):
        observed = json.loads(access[host.name].run(["python3", "-"], input_text=observer).stdout)
        disks = [
            d for d in observed.get("disks", []) if isinstance(d, dict) and d.get("serial") == host.data_disk_serial
        ]
        if len(disks) != 1 or not is_ceph_luks_osd_disk(disks[0], require_active=True):
            raise DeploymentInputError("platform host data disk lacks active LUKS dm-crypt OSD backing")
        osd_id = host_osds[host.name]
        osd_fsid = osd_uuids.get(osd_id, "")
        if not osd_fsid:
            raise DeploymentInputError("Ceph OSD dump did not report an OSD UUID for the assigned host")
        dmcrypt_raw = ceph_exec(primary, "ceph", "config-key", "get", f"dm-crypt/osd/{osd_fsid}/luks").strip()
        if not dmcrypt_raw:
            raise DeploymentInputError("Ceph monitor store did not return the OSD LUKS encryption key")
        custody.record_disk(
            host.name,
            hardware_id=host.hardware_id,
            data_disk_serial=host.data_disk_serial,
            luks_uuid=str(disks[0]["luks_uuid"]),
            osd_id=osd_id,
            osd_fsid=osd_fsid,
        )
        keys[str(osd_id)] = dmcrypt_raw

    fsid = str(custody.value["fsid"])
    write_storage_recovery(
        custody.state.path.parent,
        installation_id=custody.state.installation_id,
        fsid=fsid,
        recovery_material=recovery_material,
        keys=keys,
    )
    if (
        read_storage_recovery(
            custody.state.path.parent,
            installation_id=custody.state.installation_id,
            fsid=fsid,
            recovery_material=recovery_material,
        )
        != keys
    ):
        raise DeploymentInputError("offline storage recovery envelope failed round-trip verification")


_RGW_S3_PROBE_SCRIPT = """
import base64
import datetime
import hashlib
import hmac
import json
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

payload = json.loads(sys.stdin.read())
endpoint = payload["endpoint"]
ca_pem = payload["ca_pem"]
wrong_ca_pem = payload["wrong_ca_pem"]
buckets = payload["buckets"]
parsed = urllib.parse.urlparse(endpoint)
host, port = parsed.hostname, parsed.port or 8443
plaintext_port = int(payload.get("plaintext_port", 80))

try:
    with socket.create_connection((host, plaintext_port), timeout=2):
        raise SystemExit("plaintext port 80 accepted a connection")
except OSError:
    pass

bad_ctx = ssl.create_default_context(cadata=wrong_ca_pem)
try:
    with socket.create_connection((host, port), timeout=5) as raw:
        with bad_ctx.wrap_socket(raw, server_hostname=host):
            raise SystemExit("wrong CA unexpectedly validated RGW TLS")
except ssl.SSLError:
    pass

good_ctx = ssl.create_default_context(cadata=ca_pem)

def s3_request(method, path, query="", body=b"", access_key="", secret_key="", headers=None):
    headers = dict(headers or {})
    url = f"https://{host}:{port}{path}" + (f"?{query}" if query else "")
    if access_key:
        now = datetime.datetime.now(datetime.timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        datestamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(body).hexdigest()
        headers["host"] = f"{host}:{port}"
        headers["x-amz-date"] = amz_date
        headers["x-amz-content-sha256"] = payload_hash
        signed_keys = sorted(k.lower() for k in headers)
        canon_headers = "".join(f"{k}:{headers[k].strip()}\\n" for k in signed_keys)
        signed_str = ";".join(signed_keys)
        canon_req = "\\n".join([method, path, query, canon_headers, signed_str, payload_hash])
        scope = f"{datestamp}/us-east-1/s3/aws4_request"
        digest = hashlib.sha256(canon_req.encode()).hexdigest()
        sts = "\\n".join(["AWS4-HMAC-SHA256", amz_date, scope, digest])
        def sign(key, msg):
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()
        k_date = sign(("AWS4" + secret_key).encode("utf-8"), datestamp)
        k_region = sign(k_date, "us-east-1")
        k_service = sign(k_region, "s3")
        k_signing = sign(k_service, "aws4_request")
        sig = hmac.new(k_signing, sts.encode("utf-8"), hashlib.sha256).hexdigest()
        headers["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
            f"SignedHeaders={signed_str}, Signature={sig}"
        )
    data_arg = body if method in {"PUT", "POST"} else None
    req = urllib.request.Request(url, data=data_arg, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, context=good_ctx, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()

ver_xml = (
    b'<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
    b"<Status>Enabled</Status></VersioningConfiguration>"
)
for item in buckets:
    bname, ak, sk = item["name"], item["access_key"], item["secret_key"]
    h_code, _, _ = s3_request("HEAD", f"/{bname}", access_key=ak, secret_key=sk)
    if h_code == 404:
        code, _, _ = s3_request("PUT", f"/{bname}", access_key=ak, secret_key=sk)
        if code not in (200, 409):
            raise SystemExit(f"bucket create failed: {code}")
    elif h_code != 200:
        raise SystemExit(f"bucket head failed: {h_code}")
    code, _, _ = s3_request("PUT", f"/{bname}", query="versioning=", body=ver_xml, access_key=ak, secret_key=sk)
    if code != 200:
        raise SystemExit(f"enable versioning failed: {code}")
    code, _, ver_body = s3_request("GET", f"/{bname}", query="versioning=", access_key=ak, secret_key=sk)
    if code != 200 or b"<Status>Enabled</Status>" not in ver_body:
        raise SystemExit("versioning readback not Enabled")
    anon_code, _, _ = s3_request("GET", f"/{bname}")
    if anon_code not in (401, 403):
        raise SystemExit(f"anonymous bucket access was not denied: {anon_code}")
    extra_code, _, _ = s3_request("PUT", f"/{bname}-extra", access_key=ak, secret_key=sk)
    if extra_code not in (400, 403):
        raise SystemExit(f"maxBuckets=1 did not block extra bucket creation: {extra_code}")
    code, hdrs, _ = s3_request("PUT", f"/{bname}/_probe", body=b"storage-probe-v1", access_key=ak, secret_key=sk)
    vid = hdrs.get("x-amz-version-id") or hdrs.get("X-Amz-Version-Id")
    if code != 200 or not vid:
        raise SystemExit("versioned object PUT did not return a VersionId")
    q = urllib.parse.urlencode({"versionId": vid})
    code, _, data = s3_request("GET", f"/{bname}/_probe", query=q, access_key=ak, secret_key=sk)
    if code != 200 or data != b"storage-probe-v1":
        raise SystemExit("versioned object readback mismatch")
    s3_request("DELETE", f"/{bname}/_probe", query=q, access_key=ak, secret_key=sk)

if len(buckets) >= 2:
    first, second = buckets[0], buckets[1]
    checks = (("GET", f"/{second['name']}"), ("PUT", f"/{second['name']}/cross"), ("GET", f"/{second['name']}/_probe"))
    for method, path in checks:
        c_code, _, _ = s3_request(
            method,
            path,
            body=(b"x" if method == "PUT" else b""),
            access_key=first["access_key"],
            secret_key=first["secret_key"],
        )
        if c_code != 403:
            raise SystemExit(f"cross-bucket {method} was not denied with 403: {c_code}")

print("rgw-ok")
"""


def _read_user_credentials(access: HostAccess, duty: str) -> tuple[str, str]:
    secret_name = f"rook-ceph-object-user-{OBJECT_STORE_NAME}-dedicated-bucket-{duty}"
    for _ in range(60):
        res = access.kubectl("get", "secret", secret_name, "-n", STORAGE_NAMESPACE, "-o", "json", check=False)
        if res.returncode == 0:
            data = json.loads(res.stdout).get("data", {})
            ak = base64.b64decode(data["AccessKey"]).decode("utf-8")
            sk = base64.b64decode(data["SecretKey"]).decode("utf-8")
            if ak and sk:
                return ak, sk
        time.sleep(2)
    raise DeploymentInputError("Rook did not publish scoped RGW user credentials within the bound")


def _self_signed_wrong_ca_pem() -> str:
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = dt.datetime.now(dt.UTC)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Untrusted Probe CA")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=5))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")


def provision_and_verify_scoped_buckets(
    access: HostAccess,
    settings: OnpremSettings,
    *,
    ca_pem: str,
    python_probe_image: str,
) -> None:
    """Verify RGW HTTPS/wrong-CA/no-HTTP, create versioned buckets, set quotas, and prove cross-bucket denial."""
    storage_cfg = settings.storage
    if storage_cfg is None:
        raise DeploymentInputError("bucket provisioning requires settings.storage")
    buckets_payload = []
    for bucket in storage_cfg.buckets:
        ak, sk = _read_user_credentials(access, bucket.duty)
        buckets_payload.append(
            {
                "duty": bucket.duty,
                "name": bucket.name,
                "access_key": ak,
                "secret_key": sk,
            }
        )

    ns_name = "bigrae-rgw-probe-" + uuid.uuid4().hex[:10]
    ns_obj = namespace(ns_name)
    ns_obj["metadata"]["labels"][RGW_CONSUMER_LABEL] = "true"
    allow_egress: JsonObject = {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "allow-rgw-probe-egress", "namespace": ns_name},
        "spec": {
            "podSelector": {},
            "policyTypes": ["Egress"],
            "egress": [
                {
                    "to": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}}}],
                    "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
                },
                {
                    "to": [
                        {
                            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": STORAGE_NAMESPACE}},
                            "podSelector": {"matchLabels": {"app": "rook-ceph-rgw"}},
                        },
                        {"ipBlock": {"cidr": str(settings.network.service_cidr)}},
                    ],
                    "ports": [{"protocol": "TCP", "port": 8443}, {"protocol": "TCP", "port": 80}],
                },
            ],
        },
    }
    apply(access, [ns_obj, default_deny(ns_name), allow_egress])
    try:
        probe_input = json.dumps(
            {
                "endpoint": f"https://{INTERNAL_RGW_SERVICE}:8443",
                "ca_pem": ca_pem,
                "wrong_ca_pem": _self_signed_wrong_ca_pem(),
                "buckets": buckets_payload,
            }
        )
        apply(access, [restricted_pod("rgw-runner", ns_name, python_probe_image)])
        access.kubectl("wait", "pod/rgw-runner", "-n", ns_name, "--for=condition=Ready", "--timeout=180s")
        result = access.kubectl(
            "exec",
            "-i",
            "-n",
            ns_name,
            "rgw-runner",
            "--",
            "python3",
            "-c",
            _RGW_S3_PROBE_SCRIPT,
            input_text=probe_input,
        )
        if result.stdout.strip() != "rgw-ok":
            raise DeploymentInputError("RGW TLS or scoped bucket access probe failed")
    finally:
        access.kubectl("delete", "namespace", ns_name, "--wait=true", "--timeout=120s")

    for bucket in storage_cfg.buckets:
        max_bytes = str(bucket.max_size_gib * 1024**3)
        max_objs = str(bucket.max_objects)
        ceph_exec(
            access,
            "radosgw-admin",
            "quota",
            "set",
            "--quota-scope=bucket",
            f"--bucket={bucket.name}",
            f"--max-size={max_bytes}",
            f"--max-objects={max_objs}",
        )
        ceph_exec(access, "radosgw-admin", "quota", "enable", "--quota-scope=bucket", f"--bucket={bucket.name}")
        stats = json.loads(ceph_exec(access, "radosgw-admin", "bucket", "stats", f"--bucket={bucket.name}"))
        quota = stats.get("bucket_quota", {})
        if (
            quota.get("enabled") is not True
            or int(quota.get("max_size", -1)) != bucket.max_size_gib * 1024**3
            or int(quota.get("max_objects", -1)) != bucket.max_objects
        ):
            raise DeploymentInputError("RGW per-bucket quota readback did not match declared settings")


def verify_storage_admission_and_network(
    access: HostAccess,
    settings: OnpremSettings,
    *,
    ceph_image: str,
    probe_pin: ArtifactPin,
) -> None:
    """Prove storage Pod/CR admission denials, RBAC isolation, and unlabeled RGW network denial."""
    probe_image = probe_pin.origin.removeprefix("oci://") + "@" + probe_pin.digest
    tampered_pod = restricted_pod("storage-denial-probe", STORAGE_NAMESPACE, probe_image)
    for _ in range(20):
        res_pod = access.kubectl(
            "create", "--dry-run=server", "-f", "-", input_text=json.dumps(tampered_pod), check=False
        )
        if res_pod.returncode and STORAGE_POD_POLICY_NAME in res_pod.stderr:
            break
        time.sleep(0.5)
    else:
        raise DeploymentInputError("storage system Pod admission denial was not established")

    tampered_cluster = {
        "apiVersion": "ceph.rook.io/v1",
        "kind": "CephCluster",
        "metadata": {"name": "tampered-probe", "namespace": STORAGE_NAMESPACE},
        "spec": {
            "cephVersion": {"image": ceph_image},
            "dashboard": {"enabled": False},
            "network": {"connections": {"encryption": {"enabled": True}, "requireMsgr2": True}},
            "storage": {"useAllNodes": True, "useAllDevices": True, "config": {"encryptedDevice": "false"}},
        },
    }
    res_cr = access.kubectl(
        "create", "--dry-run=server", "-f", "-", input_text=json.dumps(tampered_cluster), check=False
    )
    if not res_cr.returncode or STORAGE_INPUT_POLICY_NAME not in res_cr.stderr:
        raise DeploymentInputError("storage CR input admission denial was not established")

    identity = f"system:serviceaccount:{APPLICATION_NAMESPACES[0]}:default"
    for verb, resource, ns in (
        ("get", "secrets", STORAGE_NAMESPACE),
        ("create", "pods", STORAGE_NAMESPACE),
        ("patch", "cephclusters.ceph.rook.io", STORAGE_NAMESPACE),
        ("delete", "validatingadmissionpolicies", ""),
    ):
        can_i = access.kubectl(
            "auth",
            "can-i",
            verb,
            resource,
            "--namespace=" + ns,
            "--as=" + identity,
            "--as-group=system:authenticated",
            "--as-group=system:serviceaccounts",
            check=False,
        )
        if can_i.stdout.strip() != "no":
            raise DeploymentInputError("an application identity can read or mutate the storage boundary")

    # Unlabeled namespace must be blocked by allow-rgw-consumers NetworkPolicy on TCP 8443.
    unlabeled_ns = "bigrae-rgw-deny-" + uuid.uuid4().hex[:10]
    egress_only: JsonObject = {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "allow-egress-attempt", "namespace": unlabeled_ns},
        "spec": {
            "podSelector": {},
            "policyTypes": ["Egress"],
            "egress": [
                {
                    "to": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}}}],
                    "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
                },
                {
                    "to": [
                        {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": STORAGE_NAMESPACE}}},
                        {"ipBlock": {"cidr": str(settings.network.service_cidr)}},
                    ],
                    "ports": [{"protocol": "TCP", "port": 8443}],
                },
            ],
        },
    }
    apply(access, [namespace(unlabeled_ns), default_deny(unlabeled_ns), egress_only])
    try:
        denied_client = copy.deepcopy(restricted_pod("unlabeled-client", unlabeled_ns, probe_image))
        apply(access, [denied_client])
        access.kubectl("wait", "pod/unlabeled-client", "-n", unlabeled_ns, "--for=condition=Ready", "--timeout=180s")
        attempt = access.kubectl(
            "exec",
            "-n",
            unlabeled_ns,
            "unlabeled-client",
            "--",
            "/bin/nc",
            "-z",
            "-w",
            "3",
            INTERNAL_RGW_SERVICE,
            "8443",
            check=False,
        )
        if attempt.returncode == 0:
            raise DeploymentInputError("unlabeled namespace reached RGW HTTPS across the storage NetworkPolicy")
    finally:
        access.kubectl("delete", "namespace", unlabeled_ns, "--wait=true", "--timeout=120s")
