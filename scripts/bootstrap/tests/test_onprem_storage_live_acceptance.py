"""Opt-in service-backed 3-VM KVM acceptance tests for dedicated P03 Ceph storage.

Destructive host-loss (virsh destroy) and OSD full-ratio tests stay separate from
routine deploy.py onprem-storage execution and standard unit suites. Set
BIGRAE_ONPREM_LIVE_ACCEPTANCE_ROOT to an operator directory containing inputs/,
release/, state/, and virsh_domains.json to execute against a live 3-VM harness.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from installation.loader import load_root_config
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError, private_workdir
from gcp_process import ProcessRunner
from onprem_access import authenticated_access, reference_value
from onprem_kube import apply, default_deny, namespace
from onprem_probes import restricted_pod
from onprem_state import foundation_state
from onprem_storage import run_storage
from onprem_storage_custody import StorageContractCustody, StorageCustody, read_storage_recovery
from onprem_storage_manifests import RGW_CONSUMER_LABEL
from onprem_storage_probes import (
    _RGW_S3_PROBE_SCRIPT,
    _host_separated_osd_map,
    _self_signed_wrong_ca_pem,
    ceph_exec,
    parse_storage_health,
)
from onprem_storage_tls import INTERNAL_RGW_SERVICE, OBJECT_STORE_NAME, STORAGE_NAMESPACE

pytestmark = pytest.mark.integration

_S3_CLIENT_HELPER = """
import datetime, hashlib, hmac, json, ssl, sys, urllib.error, urllib.parse, urllib.request

req_in = json.loads(sys.stdin.read())
host = req_in["host"]
port = 8443
ctx = ssl.create_default_context(cadata=req_in["ca_pem"])
ak, sk = req_in["ak"], req_in["sk"]

def s3(method, path, query="", body=b""):
    headers = {}
    url = f"https://{host}:{port}{path}" + (f"?{query}" if query else "")
    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    datestamp = now.strftime("%Y%m%d")
    phash = hashlib.sha256(body).hexdigest()
    headers["host"] = f"{host}:{port}"
    headers["x-amz-date"] = amz_date
    headers["x-amz-content-sha256"] = phash
    skeys = sorted(k.lower() for k in headers)
    cheaders = "".join(f"{k}:{headers[k].strip()}\\n" for k in skeys)
    sstr = ";".join(skeys)
    creq = "\\n".join([method, path, query, cheaders, sstr, phash])
    scope = f"{datestamp}/us-east-1/s3/aws4_request"
    sts = "\\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(creq.encode()).hexdigest()])
    def sign(k, m):
        return hmac.new(k, m.encode(), hashlib.sha256).digest()
    ksig = sign(sign(sign(sign(("AWS4" + sk).encode(), datestamp), "us-east-1"), "s3"), "aws4_request")
    sig = hmac.new(ksig, sts.encode(), hashlib.sha256).hexdigest()
    headers["Authorization"] = f"AWS4-HMAC-SHA256 Credential={ak}/{scope}, SignedHeaders={sstr}, Signature={sig}"
    data_payload = body if method in {"PUT", "POST"} else None
    req = urllib.request.Request(url, data=data_payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=float(req_in.get("timeout", 15))) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read().decode("utf-8", errors="replace")
    except (TimeoutError, urllib.error.URLError, OSError) as err:
        return 0, {}, f"transport_blocked:{type(err).__name__}:{err}"

if req_in["op"] == "put":
    code, hdrs, body = s3("PUT", req_in["path"], body=req_in["body"].encode())
    vid = hdrs.get("x-amz-version-id") or hdrs.get("X-Amz-Version-Id") or ""
    print(json.dumps({"code": code, "version_id": vid, "body": body[:240]}))
else:
    query = urllib.parse.urlencode({"versionId": req_in["version_id"]}) if req_in.get("version_id") else ""
    code, _, body = s3("GET", req_in["path"], query=query)
    print(json.dumps({"code": code, "body": body}))
"""


@pytest.fixture
def live_harness():
    raw_root = os.environ.get("BIGRAE_ONPREM_LIVE_ACCEPTANCE_ROOT")
    if not raw_root:
        pytest.skip("requires BIGRAE_ONPREM_LIVE_ACCEPTANCE_ROOT pointing to an isolated 3-VM KVM harness")
    root = Path(raw_root)
    domains = json.loads((root / "virsh_domains.json").read_text(encoding="utf-8"))
    virsh_uri = str(domains.get("uri", "qemu:///system"))
    host_domains: dict[str, str] = dict(domains["hosts"])
    stub_release_trust = bool(domains.get("stub_p16_release_trust", False))
    return root, virsh_uri, host_domains, stub_release_trust


def _virsh(uri: str, *args: str) -> None:
    subprocess.run(["virsh", "-c", uri, *args], check=True, timeout=60)


def _health_snapshot(primary, expected_hosts: set[str]):
    status = json.loads(ceph_exec(primary, "ceph", "status", "-f", "json"))
    osd_dump = json.loads(ceph_exec(primary, "ceph", "osd", "dump", "-f", "json"))
    osd_tree = json.loads(ceph_exec(primary, "ceph", "osd", "tree", "-f", "json"))
    separated = bool(_host_separated_osd_map(osd_tree, expected_hosts))
    return parse_storage_health(status, osd_dump, rgw_https_ready=True, host_separated=separated)


def _read_bucket_creds(primary, duty: str) -> tuple[str, str]:
    secret_name = f"rook-ceph-object-user-{OBJECT_STORE_NAME}-dedicated-bucket-{duty}"
    data = json.loads(primary.kubectl("get", "secret", secret_name, "-n", STORAGE_NAMESPACE, "-o", "json").stdout)[
        "data"
    ]
    return base64.b64decode(data["AccessKey"]).decode(), base64.b64decode(data["SecretKey"]).decode()


def _wait_for_health(primary, expected_hosts: set[str], predicate, *, retries: int, delay: int):
    for _ in range(retries):
        try:
            obs = _health_snapshot(primary, expected_hosts)
        except DeploymentInputError:
            time.sleep(delay)
            continue
        if predicate(obs):
            return obs
        time.sleep(delay)
    pytest.fail("Ceph cluster did not reach the expected health predicate within bound")


def _exercise_bucket_quota(primary, primary_bucket, s3_call, preserved_version_id: str) -> None:
    ceph_exec(
        primary,
        "radosgw-admin",
        "quota",
        "set",
        "--quota-scope=bucket",
        f"--bucket={primary_bucket.name}",
        "--max-size=1024",
        "--max-objects=2",
    )
    ceph_exec(primary, "radosgw-admin", "quota", "enable", "--quota-scope=bucket", f"--bucket={primary_bucket.name}")
    time.sleep(3)
    quota_blocked = any(
        (
            (res := s3_call("put", f"/{primary_bucket.name}/quota-fill-{idx}.bin", body="Q" * 4096))["code"] == 403
            and "QuotaExceeded" in res["body"]
        )
        or (time.sleep(1) and False)
        for idx in range(10)
    )
    assert quota_blocked is True
    assert (
        s3_call("get", f"/{primary_bucket.name}/ha-record.txt", version_id=preserved_version_id)["body"]
        == "s3-during-outage-v3"
    )
    ceph_exec(
        primary,
        "radosgw-admin",
        "quota",
        "set",
        "--quota-scope=bucket",
        f"--bucket={primary_bucket.name}",
        f"--max-size={primary_bucket.max_size_gib * 1024**3}",
        f"--max-objects={primary_bucket.max_objects}",
    )
    time.sleep(3)
    restored = any(
        s3_call("put", f"/{primary_bucket.name}/after-quota.txt", body="quota-restored")["code"] == 200
        or (time.sleep(2) and False)
        for _ in range(15)
    )
    assert restored is True


def _exercise_osd_full_ratio(
    primary, settings: OnpremSettings, expected_hosts: set[str], test_ns: str, primary_bucket, s3_call, v2_id: str
):
    assert settings.storage is not None
    primary.kubectl(
        "exec",
        "-n",
        test_ns,
        "rbd-survivor",
        "--",
        "dd",
        "if=/dev/urandom",
        "of=/data/pad.bin",
        "bs=1M",
        "count=192",
        "conv=fsync",
    )
    time.sleep(5)
    osd_df = json.loads(ceph_exec(primary, "ceph", "osd", "df", "-f", "json"))
    min_util = min(float(node["utilization"]) for node in osd_df["nodes"])
    low_full = max(0.002, round((min_util / 100.0) * 0.5, 4))
    low_back = max(0.0015, round(low_full * 0.85, 4))
    low_near = max(0.001, round(low_full * 0.7, 4))
    primary.kubectl("exec", "-n", test_ns, "rbd-survivor", "--", "rm", "-f", "/data/while-full.bin")
    ceph_exec(primary, "ceph", "osd", "set-nearfull-ratio", f"{low_near:.4f}")
    ceph_exec(primary, "ceph", "osd", "set-backfillfull-ratio", f"{low_back:.4f}")
    ceph_exec(primary, "ceph", "osd", "set-full-ratio", f"{low_full:.4f}")
    try:
        full_obs = _wait_for_health(primary, expected_hosts, lambda obs: obs.full is True, retries=30, delay=2)
        assert primary.kubectl(
            "exec", "-n", test_ns, "rbd-survivor", "--", "cat", "/data/log.txt"
        ).stdout.strip().splitlines() == [
            "pre-outage-ok",
            "during-outage-ok",
        ]
        assert s3_call("get", f"/{primary_bucket.name}/ha-record.txt", version_id=v2_id)["body"] == "s3-v2"

        rgw_full_put = s3_call(
            "put",
            f"/{primary_bucket.name}/while-full-probe.txt",
            body="W" * 8192,
            timeout=8,
        )
        assert rgw_full_put["code"] != 200, f"Expected RGW write refusal while OSD_FULL, got {rgw_full_put}"

        rbd_full_probe = primary.kubectl(
            "exec",
            "-n",
            test_ns,
            "rbd-survivor",
            "--",
            "/bin/sh",
            "-c",
            "dd if=/dev/zero of=/data/while-full.bin bs=4K count=1 oflag=direct </dev/null >/dev/null 2>&1 & "
            "dd_pid=$!; sleep 6; "
            'if kill -0 "$dd_pid" 2>/dev/null; then echo WRITE_BLOCKED_BY_OSD_FULL; '
            'elif wait "$dd_pid"; then echo WRITE_COMPLETED; else echo WRITE_BLOCKED_BY_OSD_FULL; fi',
        ).stdout.strip()
        assert rbd_full_probe == "WRITE_BLOCKED_BY_OSD_FULL", (
            f"Expected RBD write block while OSD_FULL, got {rbd_full_probe}"
        )
    finally:
        ceph_exec(primary, "ceph", "osd", "set-full-ratio", f"{settings.storage.full_percent / 100:.2f}")
        ceph_exec(
            primary, "ceph", "osd", "set-backfillfull-ratio", f"{settings.storage.backfillfull_percent / 100:.2f}"
        )
        ceph_exec(primary, "ceph", "osd", "set-nearfull-ratio", f"{settings.storage.nearfull_percent / 100:.2f}")

    cleared = _wait_for_health(
        primary,
        expected_hosts,
        lambda obs: not obs.full and not obs.nearfull and obs.health_status == "HEALTH_OK",
        retries=30,
        delay=2,
    )
    time.sleep(2)
    primary.kubectl(
        "exec",
        "-n",
        test_ns,
        "rbd-survivor",
        "--",
        "/bin/sh",
        "-c",
        "rm -f /data/pad.bin /data/while-full.bin "
        "&& dd if=/dev/zero of=/data/post-full-direct.bin bs=4K count=1 oflag=direct >/dev/null 2>&1 "
        "&& rm -f /data/post-full-direct.bin "
        "&& echo post-full-ok >> /data/log.txt && sync",
    )
    assert primary.kubectl(
        "exec", "-n", test_ns, "rbd-survivor", "--", "cat", "/data/log.txt"
    ).stdout.strip().splitlines() == [
        "pre-outage-ok",
        "during-outage-ok",
        "post-full-ok",
    ]
    assert s3_call("put", f"/{primary_bucket.name}/post-full.txt", body="s3-post-full-ok")["code"] == 200
    return full_obs, cleared, rgw_full_put, rbd_full_probe


def test_live_storage_deny_admission_host_loss_recovery_and_full_disk_behavior(live_harness, monkeypatch):
    root, virsh_uri, host_domains, stub_release_trust = live_harness
    if stub_release_trust:
        from installation.onprem_release import parse_release_manifest

        import gcp_deploy
        import onprem_storage
        from onprem_artifacts import copy_verified

        def _digest_verified_manifest(source: Path, workdir: Path, s, *, verifier=None):
            staged = copy_verified(
                source / "onprem-release.json", workdir / "onprem-release.json", s.release_manifest_digest
            )
            return parse_release_manifest(staged.read_text(encoding="utf-8"))

        monkeypatch.setattr(onprem_storage, "verified_manifest", _digest_verified_manifest)
        monkeypatch.setattr(gcp_deploy, "check_tooling_revision", lambda *a, **kw: None)
    inputs_dir = root / "inputs"
    release_dir = root / "release"
    state_root = root / "state"

    cfg = load_root_config(inputs_dir / "bigrae.yaml")
    settings = OnpremSettings.model_validate(cfg.settings)
    assert settings.storage is not None
    ca_pem = reference_value(settings.ca_bundle_ref, inputs_dir)
    rec_secret = reference_value(cfg.secrets["recovery_material"], inputs_dir)
    release_doc = json.loads((release_dir / "onprem-release.json").read_text(encoding="utf-8"))
    ceph_pin = release_doc["components"]["ceph"]
    ceph_image = ceph_pin["origin"].removeprefix("oci://") + "@" + ceph_pin["digest"]
    probe_pin = release_doc["foundation"]["probe_image"]
    busybox_image = probe_pin["origin"].removeprefix("oci://") + "@" + probe_pin["digest"]

    journal = json.loads((state_root / "journal.json").read_text(encoding="utf-8"))
    assert journal["stage"] == "ready"
    with foundation_state(state_root, binding=journal["binding"]) as state:
        custody = StorageCustody(state)
        contracts = StorageContractCustody(state)
        assert contracts.value["complete"] is True
        assert len(custody.retained_disks()) == 3
        recovered_keys = read_storage_recovery(
            state_root,
            installation_id=state.installation_id,
            fsid=str(custody.value["fsid"]),
            recovery_material=rec_secret,
        )
        assert set(recovered_keys) == {"0", "1", "2"}

    hosts = sorted(settings.inventory.platform_hosts, key=lambda h: h.name)
    expected_hosts = {h.name for h in hosts}
    surviving_host = hosts[0].name
    victim_host = hosts[-1].name

    with tempfile.TemporaryDirectory(dir=state_root) as temporary:
        workdir = private_workdir(Path(temporary))
        access = authenticated_access(settings, inputs_dir, workdir, cfg.secrets["operator_ssh_key"], ProcessRunner())
        primary = access[surviving_host]
        for policy_name in ("dedicated-storage-system-pods", "dedicated-storage-operator-inputs"):
            bind_doc = json.loads(
                primary.kubectl("get", "validatingadmissionpolicybinding", policy_name, "-o", "json").stdout
            )
            assert bind_doc["spec"]["validationActions"] == ["Deny"]

        buckets_payload = []
        for bucket in settings.storage.buckets:
            b_ak, b_sk = _read_bucket_creds(primary, bucket.duty)
            buckets_payload.append({"duty": bucket.duty, "name": bucket.name, "access_key": b_ak, "secret_key": b_sk})
        primary_bucket = settings.storage.buckets[0]
        ak, sk = buckets_payload[0]["access_key"], buckets_payload[0]["secret_key"]

        test_ns = "bigrae-live-storage-acceptance"
        ns_obj = namespace(test_ns)
        ns_obj["metadata"]["labels"][RGW_CONSUMER_LABEL] = "true"
        egress = {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "allow-rgw-egress", "namespace": test_ns},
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
                            {"ipBlock": {"cidr": str(settings.network.pod_cidr)}},
                        ],
                        "ports": [
                            {"protocol": "TCP", "port": 8443},
                            {"protocol": "TCP", "port": 80},
                            {"protocol": "TCP", "port": 3300},
                        ],
                    },
                ],
            },
        }
        pvc = {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {"name": "acceptance-rbd-pvc", "namespace": test_ns},
            "spec": {
                "accessModes": ["ReadWriteOnce"],
                "storageClassName": "dedicated-ceph-block",
                "resources": {"requests": {"storage": "1Gi"}},
            },
        }

        def rbd_pod(pod_name: str, target_host: str) -> dict:
            pod = restricted_pod(pod_name, test_ns, busybox_image)
            pod["spec"]["nodeSelector"] = {"kubernetes.io/hostname": target_host}
            pod["spec"]["securityContext"]["fsGroup"] = 65532
            pod["spec"]["containers"][0]["volumeMounts"] = [{"name": "data", "mountPath": "/data"}]
            pod["spec"]["volumes"] = [{"name": "data", "persistentVolumeClaim": {"claimName": "acceptance-rbd-pvc"}}]
            return pod

        s3_pod = restricted_pod("s3-client", test_ns, ceph_image)
        s3_pod["spec"]["nodeSelector"] = {"kubernetes.io/hostname": surviving_host}

        def s3_call(op: str, path: str, body: str = "", version_id: str = "", timeout: int = 15) -> dict:
            req_json = json.dumps(
                {
                    "host": INTERNAL_RGW_SERVICE,
                    "ca_pem": ca_pem,
                    "ak": ak,
                    "sk": sk,
                    "op": op,
                    "path": path,
                    "body": body,
                    "version_id": version_id,
                    "timeout": timeout,
                }
            )
            out = primary.kubectl(
                "exec", "-i", "-n", test_ns, "s3-client", "--", "python3", "-c", _S3_CLIENT_HELPER, input_text=req_json
            ).stdout
            return json.loads(out.strip())

        ceph_exec(primary, "ceph", "config", "set", "global", "rgw_bucket_quota_ttl", "1")
        primary.kubectl("delete", "pods", "-n", STORAGE_NAMESPACE, "-l", "app=rook-ceph-rgw", "--wait=true")
        primary.kubectl(
            "rollout",
            "status",
            f"deploy/rook-ceph-rgw-{OBJECT_STORE_NAME}-a",
            "-n",
            STORAGE_NAMESPACE,
            "--timeout=180s",
        )
        primary.kubectl("delete", "namespace", test_ns, "--ignore-not-found", "--wait=true", check=False)
        apply(primary, [ns_obj, default_deny(test_ns), egress, pvc, rbd_pod("rbd-victim", victim_host), s3_pod])
        try:
            primary.kubectl("wait", "pod/rbd-victim", "-n", test_ns, "--for=condition=Ready", "--timeout=240s")
            primary.kubectl("wait", "pod/s3-client", "-n", test_ns, "--for=condition=Ready", "--timeout=240s")

            probe_in = json.dumps(
                {
                    "endpoint": f"https://{INTERNAL_RGW_SERVICE}:8443",
                    "ca_pem": ca_pem,
                    "wrong_ca_pem": _self_signed_wrong_ca_pem(),
                    "buckets": buckets_payload,
                }
            )
            probe_out = primary.kubectl(
                "exec",
                "-i",
                "-n",
                test_ns,
                "s3-client",
                "--",
                "python3",
                "-c",
                _RGW_S3_PROBE_SCRIPT,
                input_text=probe_in,
            ).stdout
            assert probe_out.strip() == "rgw-ok"

            mon_ingress_blocked = primary.kubectl(
                "exec",
                "-n",
                test_ns,
                "s3-client",
                "--",
                "python3",
                "-c",
                "import socket, sys\n"
                "try:\n"
                "    with socket.create_connection(('rook-ceph-mon-a.rook-ceph.svc', 3300), timeout=4):\n"
                "        sys.exit(1)\n"
                "except OSError:\n"
                "    print('mon-3300-blocked')\n",
            ).stdout.strip()
            assert mon_ingress_blocked == "mon-3300-blocked"

            mounts = access[victim_host].run(["findmnt", "-rn", "-o", "SOURCE,TARGET,FSTYPE"]).stdout
            assert "/dev/rbd" in mounts
            primary.kubectl(
                "exec", "-n", test_ns, "rbd-victim", "--", "/bin/sh", "-c", "echo pre-outage-ok > /data/log.txt && sync"
            )
            v1 = s3_call("put", f"/{primary_bucket.name}/ha-record.txt", body="s3-v1")
            v2 = s3_call("put", f"/{primary_bucket.name}/ha-record.txt", body="s3-v2")
            assert v1["code"] == 200 and v2["code"] == 200 and v1["version_id"] != v2["version_id"]

            # Abrupt 1-of-3 host failure
            victim_down = True
            _virsh(virsh_uri, "destroy", host_domains[victim_host])
            op_pods = json.loads(primary.kubectl("get", "pods", "-n", STORAGE_NAMESPACE, "-o", "json").stdout)["items"]
            for op_pod in op_pods:
                app_label = op_pod.get("metadata", {}).get("labels", {}).get("app", "")
                if op_pod.get("spec", {}).get("nodeName") == victim_host and app_label in {
                    "rook-ceph-operator",
                    "csi-rbdplugin-provisioner",
                    "rook-ceph-rgw",
                }:
                    primary.kubectl(
                        "delete",
                        "pod",
                        op_pod["metadata"]["name"],
                        "-n",
                        STORAGE_NAMESPACE,
                        "--grace-period=0",
                        "--force",
                        check=False,
                    )
            degraded = _wait_for_health(
                primary,
                expected_hosts,
                lambda obs: obs.quorum_count == 2 and obs.active_osds == 2 and obs.degraded_redundancy is True,
                retries=60,
                delay=3,
            )

            assert (
                s3_call("get", f"/{primary_bucket.name}/ha-record.txt", version_id=v1["version_id"])["body"] == "s3-v1"
            )
            assert (
                s3_call("get", f"/{primary_bucket.name}/ha-record.txt", version_id=v2["version_id"])["body"] == "s3-v2"
            )
            v3 = s3_call("put", f"/{primary_bucket.name}/ha-record.txt", body="s3-during-outage-v3")
            assert v3["code"] == 200 and v3["version_id"]

            primary.kubectl("delete", "pod", "rbd-victim", "-n", test_ns, "--grace-period=0", "--force", check=False)
            attachments = json.loads(primary.kubectl("get", "volumeattachments", "-o", "json").stdout)["items"]
            for att in attachments:
                if att.get("spec", {}).get("nodeName") == victim_host:
                    primary.kubectl("delete", "volumeattachment", att["metadata"]["name"], "--wait=true")
            apply(primary, [rbd_pod("rbd-survivor", surviving_host)])
            primary.kubectl("wait", "pod/rbd-survivor", "-n", test_ns, "--for=condition=Ready", "--timeout=240s")
            assert (
                primary.kubectl("exec", "-n", test_ns, "rbd-survivor", "--", "cat", "/data/log.txt").stdout.strip()
                == "pre-outage-ok"
            )
            primary.kubectl(
                "exec",
                "-n",
                test_ns,
                "rbd-survivor",
                "--",
                "/bin/sh",
                "-c",
                "echo during-outage-ok >> /data/log.txt && sync",
            )

            # Host recovery and rejoin
            _virsh(virsh_uri, "start", host_domains[victim_host])
            victim_down = False
            primary.kubectl("wait", f"node/{victim_host}", "--for=condition=Ready", "--timeout=300s")
            recovered = _wait_for_health(
                primary,
                expected_hosts,
                lambda obs: not obs.degraded_redundancy and obs.health_status == "HEALTH_OK" and obs.active_osds == 3,
                retries=90,
                delay=4,
            )
            assert primary.kubectl(
                "exec", "-n", test_ns, "rbd-survivor", "--", "cat", "/data/log.txt"
            ).stdout.strip().splitlines() == ["pre-outage-ok", "during-outage-ok"]
            for ver_id, expected_body in (
                (v1["version_id"], "s3-v1"),
                (v2["version_id"], "s3-v2"),
                (v3["version_id"], "s3-during-outage-v3"),
            ):
                assert (
                    s3_call("get", f"/{primary_bucket.name}/ha-record.txt", version_id=ver_id)["body"] == expected_body
                )

            run_storage(inputs_dir, release_dir, state_root)
            _exercise_bucket_quota(primary, primary_bucket, s3_call, v3["version_id"])
            full_obs, cleared, rgw_full_put, rbd_full_probe = _exercise_osd_full_ratio(
                primary, settings, expected_hosts, test_ns, primary_bucket, s3_call, v2["version_id"]
            )
        finally:
            if locals().get("victim_down"):
                _virsh(virsh_uri, "start", host_domains[victim_host])
                primary.kubectl("wait", f"node/{victim_host}", "--for=condition=Ready", "--timeout=300s", check=False)
            primary.kubectl(
                "rollout", "status", "deploy/rook-ceph-operator", "-n", STORAGE_NAMESPACE, "--timeout=180s", check=False
            )
            ceph_exec(primary, "ceph", "config", "rm", "global", "rgw_bucket_quota_ttl")
            primary.kubectl("delete", "namespace", test_ns, "--wait=true", "--timeout=180s", check=False)

    receipt = {
        "deny_bindings_verified": True,
        "non_storage_pod_mon_3300_blocked": mon_ingress_blocked == "mon-3300-blocked",
        "one_host_down": {
            "health_status": degraded.health_status,
            "quorum_count": degraded.quorum_count,
            "active_osds": degraded.active_osds,
            "degraded_redundancy": degraded.degraded_redundancy,
        },
        "one_host_recovered": {
            "health_status": recovered.health_status,
            "quorum_count": recovered.quorum_count,
            "active_osds": recovered.active_osds,
            "degraded_redundancy": recovered.degraded_redundancy,
        },
        "full_disk_and_quota": {
            "bucket_quota_denied_403": True,
            "osd_full_observed": full_obs.full,
            "rgw_write_while_full": rgw_full_put,
            "rbd_direct_write_while_full": rbd_full_probe,
            "restored_health_status": cleared.health_status,
        },
    }
    (root / "live-acceptance-evidence.json").write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
