"""Compile and enforce exact system Pod policy on the real local API harness."""

from __future__ import annotations

import copy
import gzip
import json
import os
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from onprem_policy import system_pod_policy

pytestmark = pytest.mark.integration


@pytest.fixture
def api():
    kubeconfig = os.environ.get("ADMISSION_KUBECONFIG")
    if not kubeconfig:
        pytest.skip("requires the repository's isolated admission API-server harness")

    def invoke(*args, body=None, check=True, caller=None):
        argv = ["kubectl", "--kubeconfig", kubeconfig]
        if caller:
            argv += ["--as=" + caller, "--as-group=system:authenticated", "--as-group=system:serviceaccounts"]
        result = subprocess.run(
            argv + list(args), input=json.dumps(body) if body else None, capture_output=True, text=True, timeout=30
        )
        if check:
            assert result.returncode == 0, result.stderr
        return result

    context = json.loads(invoke("config", "view", "--minify", "-o", "json").stdout)
    assert context["clusters"][0]["cluster"]["server"] == "https://127.0.0.1:6443", (
        "use only the isolated local harness"
    )
    yield invoke
    for policy_name in (
        "dedicated-foundation-system-pods",
        "dedicated-storage-system-pods",
        "dedicated-storage-operator-inputs",
    ):
        invoke("delete", "validatingadmissionpolicybinding", policy_name, "--ignore-not-found")
        invoke("delete", "validatingadmissionpolicy", policy_name, "--ignore-not-found")
    invoke("delete", "namespace", "bigrae-system", "--wait=false", "--ignore-not-found")


def test_actual_api_compiles_and_denies_spec_and_caller_tampering(api):
    ns = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": "bigrae-system", "labels": {"pod-security.kubernetes.io/enforce": "privileged"}},
    }
    api("create", "-f", "-", body=ns)
    for name in ("kube-vip", "default"):
        api("create", "serviceaccount", name, "-n", "bigrae-system")
    caller = "system:serviceaccount:kube-system:daemon-set-controller"
    role = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "Role",
        "metadata": {"name": "test-controller", "namespace": "bigrae-system"},
        "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["create"]}],
    }
    binding = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "RoleBinding",
        "metadata": role["metadata"],
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "test-controller"},
        "subjects": [{"kind": "ServiceAccount", "name": "daemon-set-controller", "namespace": "kube-system"}],
    }
    for item in (role, binding):
        api("create", "-f", "-", body=item)
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "exact-probe", "namespace": "bigrae-system"},
        "spec": {
            "serviceAccountName": "kube-vip",
            "automountServiceAccountToken": False,
            "hostNetwork": True,
            "containers": [{"name": "kube-vip", "image": "registry.example.invalid/kube-vip@sha256:" + "a" * 64}],
        },
    }
    normalized = json.loads(api("create", "--dry-run=server", "-f", "-", "-o", "json", body=pod).stdout)["spec"]
    policy, policy_binding = system_pod_policy(
        [
            {
                "component": "kube-vip",
                "namespace": "bigrae-system",
                "controller": "daemon-set-controller",
                "spec": normalized,
            }
        ]
    )
    for item in (policy, policy_binding):
        api("create", "-f", "-", body=item)
    for _ in range(30):
        denial = api("create", "--dry-run=server", "-f", "-", body=pod, check=False)
        if denial.returncode and "dedicated-foundation-system-pods" in denial.stderr:
            break
        time.sleep(0.1)
    else:
        pytest.fail("system policy did not enforce Deny")
    api("create", "--dry-run=server", "-f", "-", body=pod, caller=caller)
    for field in ("image", "command", "privileged", "sidecar", "init", "hostPath", "account"):
        tampered = copy.deepcopy(pod)
        if field == "image":
            tampered["spec"]["containers"][0]["image"] = "registry.example.invalid/kube-vip@sha256:" + "b" * 64
        elif field == "command":
            tampered["spec"]["containers"][0]["command"] = ["/bin/sh"]
        elif field == "privileged":
            tampered["spec"]["containers"][0]["securityContext"] = {"privileged": True}
        elif field == "sidecar":
            tampered["spec"]["containers"].append({"name": "extra", "image": pod["spec"]["containers"][0]["image"]})
        elif field == "init":
            tampered["spec"]["initContainers"] = [{"name": "extra", "image": pod["spec"]["containers"][0]["image"]}]
        elif field == "hostPath":
            tampered["spec"]["volumes"] = [{"name": "host", "hostPath": {"path": "/etc"}}]
        else:
            tampered["spec"]["serviceAccountName"] = "default"
        result = api("create", "--dry-run=server", "-f", "-", body=tampered, caller=caller, check=False)
        assert result.returncode != 0 and "dedicated-foundation-system-pods" in result.stderr, (field, result.stderr)
    installed = json.loads(api("get", "validatingadmissionpolicy", policy["metadata"]["name"], "-o", "json").stdout)
    assert not installed.get("status", {}).get("typeChecking", {}).get("expressionWarnings")
    _admits_a_contract_set_larger_than_one_expression(api, pod, normalized, caller)


def _admits_a_contract_set_larger_than_one_expression(api, pod, normalized, caller):
    """Each contract has its own policy variable; one validation ORs them."""
    decoys = []
    for index in range(40):
        spec = copy.deepcopy(normalized)
        spec["containers"][0]["env"] = [{"name": f"DECOY_{index}_{item}", "value": "x" * 40} for item in range(40)]
        decoys.append(
            {"component": "kube-vip", "namespace": "bigrae-system", "controller": "daemon-set-controller", "spec": spec}
        )
    exact = {"component": "kube-vip", "namespace": "bigrae-system", "controller": "daemon-set-controller"}
    large, _ = system_pod_policy([*decoys, {**exact, "spec": normalized}])
    assert sum(len(item["expression"]) for item in large["spec"]["variables"]) > 100_000
    api("apply", "-f", "-", body=large)
    decoy_pod = copy.deepcopy(pod)
    decoy_pod["spec"]["containers"][0]["env"] = decoys[7]["spec"]["containers"][0]["env"]
    for _ in range(50):
        if all(
            api("create", "--dry-run=server", "-f", "-", body=item, caller=caller, check=False).returncode == 0
            for item in (pod, decoy_pod)
        ):
            break
        time.sleep(0.1)
    else:
        pytest.fail("the large contract set did not admit its exact specifications")
    tampered = copy.deepcopy(decoy_pod)
    tampered["spec"]["containers"][0]["env"][0]["value"] = "changed"
    result = api("create", "--dry-run=server", "-f", "-", body=tampered, caller=caller, check=False)
    assert result.returncode != 0 and "dedicated-foundation-system-pods" in result.stderr, result.stderr
    installed = json.loads(api("get", "validatingadmissionpolicy", large["metadata"]["name"], "-o", "json").stdout)
    assert not installed.get("status", {}).get("typeChecking", {}).get("expressionWarnings")


def test_actual_api_denies_restricted_violations_in_application_namespaces(api):
    """Each probe must reach Pod Security; an API validation error is not a denial."""
    from onprem_kube import APPLICATION_NAMESPACES, namespace
    from onprem_probes import verify_admission

    for name in APPLICATION_NAMESPACES:
        api("apply", "-f", "-", body=namespace(name))
        # The harness has no service-account controller.
        account = {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "default", "namespace": name}}
        api("apply", "-f", "-", body=account)

    class LocalAccess:
        def kubectl(self, *argv, input_text=None, check=True):
            body = json.loads(input_text) if input_text else None
            return api(*argv, body=body, check=check)

    verify_admission(LocalAccess())


def test_actual_api_leaves_only_node_mirror_records_outside_the_policy(api):
    """A kubelet mirror Pod records a host-checked static Pod; NodeRestriction bounds it."""
    exact = {
        "serviceAccountName": "kube-vip",
        "automountServiceAccountToken": False,
        "containers": [{"name": "kube-vip", "image": "registry.example.invalid/kube-vip@sha256:" + "a" * 64}],
    }
    profile = {"component": "kube-vip", "namespace": "bigrae-system", "controller": "daemon-set-controller"}
    policy, policy_binding = system_pod_policy([{**profile, "spec": exact}])
    for item in (policy, policy_binding):
        api("apply", "-f", "-", body=item)
    role = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "Role",
        "metadata": {"name": "test-node-mirror", "namespace": "kube-system"},
        "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["create"]}],
    }
    binding = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "RoleBinding",
        "metadata": role["metadata"],
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "test-node-mirror"},
        "subjects": [{"kind": "Group", "name": "system:nodes", "apiGroup": "rbac.authorization.k8s.io"}],
    }
    # The harness has no service-account controller.
    account = {
        "apiVersion": "v1",
        "kind": "ServiceAccount",
        "metadata": {"name": "default", "namespace": "kube-system"},
    }
    for item in (role, binding, account):
        api("apply", "-f", "-", body=item)
    node = ["--as=system:node:platform-1", "--as-group=system:nodes", "--as-group=system:authenticated"]
    mirror = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "name": "kube-proxy-platform-1",
            "namespace": "kube-system",
            "annotations": {"kubernetes.io/config.mirror": "0123456789abcdef"},
        },
        "spec": {
            "nodeName": "platform-1",
            "containers": [{"name": "kube-proxy", "image": "registry.example.invalid/kube-proxy@sha256:" + "c" * 64}],
        },
    }
    plain = copy.deepcopy(mirror)
    del plain["metadata"]["annotations"]
    try:
        for _ in range(50):
            denied = api("create", "--dry-run=server", "-f", "-", *node, body=plain, check=False)
            if denied.returncode and "dedicated-foundation-system-pods" in denied.stderr:
                break
            time.sleep(0.1)
        else:
            pytest.fail("a node Pod without the mirror annotation was not denied: " + denied.stderr)
        api("create", "--dry-run=server", "-f", "-", *node, body=mirror)
        forged = api("create", "--dry-run=server", "-f", "-", body=mirror, check=False)
        assert forged.returncode and "dedicated-foundation-system-pods" in forged.stderr, forged.stderr
    finally:
        for item in (binding, role):
            api("delete", item["kind"], item["metadata"]["name"], "-n", "kube-system", "--ignore-not-found")


def test_actual_api_enforces_storage_pod_contracts_and_denies_tampering(api):
    """ADR-006-R6 storage Pod policy compiles on real kube-apiserver and denies tampered specs and callers."""
    from onprem_storage_policy import storage_pod_policy

    ns = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": "rook-ceph", "labels": {"pod-security.kubernetes.io/enforce": "privileged"}},
    }
    api("apply", "-f", "-", body=ns)
    for sa in ("rook-ceph-osd", "default"):
        api(
            "apply",
            "-f",
            "-",
            body={"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": sa, "namespace": "rook-ceph"}},
        )
    caller = "system:serviceaccount:kube-system:replicaset-controller"
    gc_caller = "system:serviceaccount:kube-system:generic-garbage-collector"
    role = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "Role",
        "metadata": {"name": "test-rs-controller", "namespace": "rook-ceph"},
        "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["create", "get", "update"]}],
    }
    binding = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "metadata": role["metadata"],
        "kind": "RoleBinding",
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "test-rs-controller"},
        "subjects": [
            {"kind": "ServiceAccount", "name": "replicaset-controller", "namespace": "kube-system"},
            {"kind": "ServiceAccount", "name": "generic-garbage-collector", "namespace": "kube-system"},
        ],
    }
    for item in (role, binding):
        api("apply", "-f", "-", body=item)
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "rook-ceph-osd-0", "namespace": "rook-ceph"},
        "spec": {
            "serviceAccountName": "rook-ceph-osd",
            "automountServiceAccountToken": False,
            "containers": [{"name": "osd", "image": "registry.example.invalid/ceph@sha256:" + "d" * 64}],
            "volumes": [{"name": "rook-data", "hostPath": {"path": "/var/lib/rook"}}],
        },
    }
    normalized = json.loads(api("create", "--dry-run=server", "-f", "-", "-o", "json", body=pod).stdout)["spec"]
    policy, policy_binding = storage_pod_policy(
        [
            {
                "component": "rook-ceph-osd",
                "namespace": "rook-ceph",
                "controller": "replicaset-controller",
                "spec": normalized,
            }
        ]
    )
    for item in (policy, policy_binding):
        api("apply", "-f", "-", body=item)
    for _ in range(30):
        denial = api("create", "--dry-run=server", "-f", "-", body=pod, check=False)
        if denial.returncode and "dedicated-storage-system-pods" in denial.stderr:
            break
        time.sleep(0.1)
    else:
        pytest.fail("storage pod policy did not enforce Deny")
    api("create", "--dry-run=server", "-f", "-", body=pod, caller=caller)
    for mutation in (
        lambda p: p["spec"]["containers"][0].update(image="registry.example.invalid/ceph@sha256:" + "e" * 64),
        lambda p: p["spec"]["containers"][0].update(command=["/bin/sh"]),
        lambda p: p["spec"]["volumes"].append({"name": "etc", "hostPath": {"path": "/etc"}}),
        lambda p: p["spec"].update(serviceAccountName="default"),
    ):
        tampered = copy.deepcopy(pod)
        mutation(tampered)
        result = api("create", "--dry-run=server", "-f", "-", body=tampered, caller=caller, check=False)
        assert result.returncode != 0 and "dedicated-storage-system-pods" in result.stderr, result.stderr

    created = json.loads(api("create", "-f", "-", "-o", "json", body=pod, caller=caller).stdout)
    gc_meta_only = copy.deepcopy(created)
    gc_meta_only["metadata"]["labels"] = {"gc-check": "true"}
    api("replace", "--dry-run=server", "-f", "-", body=gc_meta_only, caller=gc_caller)
    gc_tampered = copy.deepcopy(created)
    gc_tampered["spec"]["activeDeadlineSeconds"] = 10
    gc_denied = api("replace", "--dry-run=server", "-f", "-", body=gc_tampered, caller=gc_caller, check=False)
    assert gc_denied.returncode != 0 and "dedicated-storage-system-pods" in gc_denied.stderr, gc_denied.stderr
    api("delete", "pod", "rook-ceph-osd-0", "-n", "rook-ceph", "--wait=false", "--ignore-not-found")

    installed = json.loads(api("get", "validatingadmissionpolicy", policy["metadata"]["name"], "-o", "json").stdout)
    assert not installed.get("status", {}).get("typeChecking", {}).get("expressionWarnings")


def _install_rook_test_crds(api) -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "rook_v1_16_4_crds.yaml.gz"
    with gzip.open(fixture, "rt", encoding="utf-8") as handle:
        crds = [doc for doc in yaml.safe_load_all(handle) if isinstance(doc, dict)]
    assert {crd["metadata"]["name"] for crd in crds} == {
        "cephclusters.ceph.rook.io",
        "cephblockpools.ceph.rook.io",
        "cephobjectstores.ceph.rook.io",
        "cephobjectstoreusers.ceph.rook.io",
    }
    for crd in crds:
        api("apply", "--server-side", "--force-conflicts", "-f", "-", body=crd)
        api("wait", "--for=condition=Established", f"crd/{crd['metadata']['name']}", "--timeout=30s")


def test_actual_api_enforces_storage_operator_input_constraints(api):
    """ADR-006-R6 CR and StorageClass policy denies unsafe disk, replica, TLS, quota, and reclaim settings."""
    from onprem_storage_policy import storage_input_policy

    _install_rook_test_crds(api)
    api("apply", "-f", "-", body={"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "rook-ceph"}})
    ceph_image = "registry.example.invalid/ceph@sha256:" + "c" * 64
    policy, policy_binding = storage_input_policy(ceph_image)
    for item in (policy, policy_binding):
        api("apply", "-f", "-", body=item)

    valid_cluster = {
        "apiVersion": "ceph.rook.io/v1",
        "kind": "CephCluster",
        "metadata": {"name": "rook-ceph", "namespace": "rook-ceph"},
        "spec": {
            "cephVersion": {"image": ceph_image, "allowUnsupported": False},
            "dashboard": {"enabled": False},
            "network": {"connections": {"encryption": {"enabled": True}, "requireMsgr2": True}},
            "storage": {
                "useAllNodes": False,
                "useAllDevices": False,
                "config": {"encryptedDevice": "true"},
                "nodes": [
                    {"name": f"platform-{i}", "devices": [{"name": f"/dev/disk/by-id/scsi-platform-{i}-data"}]}
                    for i in range(1, 4)
                ],
            },
        },
    }
    bad_image = copy.deepcopy(valid_cluster)
    bad_image["spec"]["cephVersion"]["image"] = "registry.example.invalid/ceph@sha256:" + "f" * 64
    for _ in range(100):
        denial = api("create", "--dry-run=server", "-f", "-", body=bad_image, check=False)
        if denial.returncode and "dedicated-storage-operator-inputs" in denial.stderr:
            break
        time.sleep(0.1)
    else:
        pytest.fail("storage input policy did not enforce Deny: " + denial.stderr)

    api("create", "--dry-run=server", "-f", "-", body=valid_cluster)
    omitempty_cluster = copy.deepcopy(valid_cluster)
    omitempty_cluster["spec"]["dashboard"] = {}
    omitempty_cluster["spec"]["storage"].pop("useAllNodes")
    omitempty_cluster["spec"]["storage"].pop("useAllDevices")
    api("create", "--dry-run=server", "-f", "-", body=omitempty_cluster)
    for mutate in (
        lambda c: c["spec"]["storage"].update(useAllDevices=True),
        lambda c: c["spec"]["storage"].update(useAllNodes=True),
        lambda c: c["spec"]["storage"].update(deviceFilter="^sd."),
        lambda c: c["spec"]["storage"]["config"].update(encryptedDevice="false"),
        lambda c: c["spec"]["storage"]["config"].update(extraKey="1"),
        lambda c: c["spec"]["storage"]["nodes"][0].update(config={"encryptedDevice": "false"}),
        lambda c: c["spec"]["storage"]["nodes"][0]["devices"][0].update(config={"encryptedDevice": "false"}),
        lambda c: c["spec"]["network"]["connections"].update(requireMsgr2=False),
        lambda c: c["spec"]["network"]["connections"]["encryption"].update(enabled=False),
        lambda c: c["spec"]["dashboard"].update(enabled=True),
        lambda c: c["spec"].update(external={"enable": True}),
        lambda c: c["spec"].update(
            cephConfig={
                "global": {
                    "auth_cluster_required": "none",
                    "auth_service_required": "none",
                    "auth_client_required": "none",
                }
            }
        ),
        lambda c: c["spec"].update(cleanupPolicy={"confirmation": "yes-really-destroy-data"}),
    ):
        tampered = copy.deepcopy(valid_cluster)
        mutate(tampered)
        res = api("create", "--dry-run=server", "-f", "-", body=tampered, check=False)
        assert res.returncode != 0 and "dedicated-storage-operator-inputs" in res.stderr, res.stderr

    op_sa = "system:serviceaccount:rook-ceph:rook-ceph-system"
    op_role = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "Role",
        "metadata": {"name": "test-rook-op-cr", "namespace": "rook-ceph"},
        "rules": [
            {
                "apiGroups": ["ceph.rook.io"],
                "resources": ["cephclusters", "cephblockpools", "cephobjectstores", "cephobjectstoreusers"],
                "verbs": ["create", "get", "update", "delete"],
            }
        ],
    }
    op_bind = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "RoleBinding",
        "metadata": op_role["metadata"],
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "test-rook-op-cr"},
        "subjects": [{"kind": "ServiceAccount", "name": "rook-ceph-system", "namespace": "rook-ceph"}],
    }
    op_sc_crole = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "ClusterRole",
        "metadata": {"name": "test-rook-op-sc"},
        "rules": [{"apiGroups": ["storage.k8s.io"], "resources": ["storageclasses"], "verbs": ["get", "delete"]}],
    }
    op_sc_cbind = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "ClusterRoleBinding",
        "metadata": op_sc_crole["metadata"],
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "test-rook-op-sc"},
        "subjects": [{"kind": "ServiceAccount", "name": "rook-ceph-system", "namespace": "rook-ceph"}],
    }

    valid_pool = {
        "apiVersion": "ceph.rook.io/v1",
        "kind": "CephBlockPool",
        "metadata": {"name": "dedicated-rbd", "namespace": "rook-ceph"},
        "spec": {
            "failureDomain": "host",
            "replicated": {"size": 3, "requireSafeReplicaSize": True},
            "parameters": {"min_size": "2"},
        },
    }
    api("create", "--dry-run=server", "-f", "-", body=valid_pool)
    bad_pool = copy.deepcopy(valid_pool)
    bad_pool["spec"]["replicated"]["size"] = 2
    assert api("create", "--dry-run=server", "-f", "-", body=bad_pool, check=False).returncode != 0

    valid_store = {
        "apiVersion": "ceph.rook.io/v1",
        "kind": "CephObjectStore",
        "metadata": {"name": "dedicated-store", "namespace": "rook-ceph"},
        "spec": {
            "preservePoolsOnDelete": True,
            "metadataPool": {"failureDomain": "host", "replicated": {"size": 3}},
            "dataPool": {"failureDomain": "host", "replicated": {"size": 3}},
            "gateway": {
                "securePort": 8443,
                "sslCertificateRef": "rook-ceph-rgw-dedicated-store-tls",
                "caBundleRef": "rook-ceph-rgw-dedicated-store-ca",
            },
        },
    }
    api("create", "--dry-run=server", "-f", "-", body=valid_store)
    plaintext_store = copy.deepcopy(valid_store)
    plaintext_store["spec"]["gateway"]["port"] = 80
    assert api("create", "--dry-run=server", "-f", "-", body=plaintext_store, check=False).returncode != 0

    valid_user = {
        "apiVersion": "ceph.rook.io/v1",
        "kind": "CephObjectStoreUser",
        "metadata": {"name": "dedicated-bucket-uploads", "namespace": "rook-ceph"},
        "spec": {"store": "dedicated-store", "quotas": {"maxBuckets": 1}},
    }
    api("create", "--dry-run=server", "-f", "-", body=valid_user)
    admin_user = copy.deepcopy(valid_user)
    admin_user["spec"]["capabilities"] = {"user": "*"}
    assert api("create", "--dry-run=server", "-f", "-", body=admin_user, check=False).returncode != 0
    unlimited_user = copy.deepcopy(valid_user)
    unlimited_user["spec"]["quotas"]["maxBuckets"] = 0
    assert api("create", "--dry-run=server", "-f", "-", body=unlimited_user, check=False).returncode != 0

    valid_sc = {
        "apiVersion": "storage.k8s.io/v1",
        "kind": "StorageClass",
        "metadata": {"name": "dedicated-ceph-block"},
        "provisioner": "rook-ceph.rbd.csi.ceph.com",
        "reclaimPolicy": "Retain",
        "parameters": {"pool": "dedicated-rbd", "mapOptions": "ms_mode=secure"},
    }
    api("create", "--dry-run=server", "-f", "-", body=valid_sc)
    for bad_sc_fn in (
        lambda sc: sc.update(reclaimPolicy="Delete"),
        lambda sc: sc["parameters"].update(mapOptions="ms_mode=crc"),
    ):
        bad_sc = copy.deepcopy(valid_sc)
        bad_sc_fn(bad_sc)
        assert api("create", "--dry-run=server", "-f", "-", body=bad_sc, check=False).returncode != 0

    for item in (op_role, op_bind, op_sc_crole, op_sc_cbind):
        api("apply", "-f", "-", body=item)
    op_create = api("create", "--dry-run=server", "-f", "-", body=valid_cluster, caller=op_sa, check=False)
    assert op_create.returncode != 0 and "dedicated-storage-operator-inputs" in op_create.stderr, op_create.stderr
    created_cluster = json.loads(api("create", "-f", "-", "-o", "json", body=valid_cluster).stdout)
    api("create", "-f", "-", body=valid_pool)
    api("create", "-f", "-", body=valid_store)
    api("create", "-f", "-", body=valid_user)
    api("create", "-f", "-", body=valid_sc)
    try:
        with_finalizer = copy.deepcopy(created_cluster)
        with_finalizer["metadata"]["finalizers"] = ["cephcluster.ceph.rook.io"]
        api("replace", "--dry-run=server", "-f", "-", body=with_finalizer, caller=op_sa)

        mutated_spec = copy.deepcopy(created_cluster)
        mutated_spec["spec"]["mon"] = {"count": 1}
        op_mutate = api("replace", "--dry-run=server", "-f", "-", body=mutated_spec, caller=op_sa, check=False)
        assert op_mutate.returncode != 0 and "dedicated-storage-operator-inputs" in op_mutate.stderr, op_mutate.stderr

        for delete_argv in (
            ("delete", "cephcluster", "rook-ceph", "-n", "rook-ceph"),
            ("delete", "cephblockpool", "dedicated-rbd", "-n", "rook-ceph"),
            ("delete", "cephobjectstore", "dedicated-store", "-n", "rook-ceph"),
            ("delete", "cephobjectstoreuser", "dedicated-bucket-uploads", "-n", "rook-ceph"),
            ("delete", "storageclass", "dedicated-ceph-block"),
        ):
            op_del = api(*delete_argv, caller=op_sa, check=False)
            assert op_del.returncode != 0 and "dedicated-storage-operator-inputs" in op_del.stderr, (
                f"Expected operator DELETE denial for {delete_argv}: {op_del.stderr}"
            )
    finally:
        for cleanup_argv in (
            ("delete", "cephobjectstoreuser", "dedicated-bucket-uploads", "-n", "rook-ceph", "--ignore-not-found"),
            ("delete", "cephobjectstore", "dedicated-store", "-n", "rook-ceph", "--ignore-not-found"),
            ("delete", "cephblockpool", "dedicated-rbd", "-n", "rook-ceph", "--ignore-not-found"),
            ("delete", "cephcluster", "rook-ceph", "-n", "rook-ceph", "--ignore-not-found"),
            ("delete", "storageclass", "dedicated-ceph-block", "--ignore-not-found"),
            ("delete", "rolebinding", "test-rook-op-cr", "-n", "rook-ceph", "--ignore-not-found"),
            ("delete", "role", "test-rook-op-cr", "-n", "rook-ceph", "--ignore-not-found"),
            ("delete", "clusterrolebinding", "test-rook-op-sc", "--ignore-not-found"),
            ("delete", "clusterrole", "test-rook-op-sc", "--ignore-not-found"),
        ):
            api(*cleanup_argv)

    installed = json.loads(api("get", "validatingadmissionpolicy", policy["metadata"]["name"], "-o", "json").stdout)
    assert not installed.get("status", {}).get("typeChecking", {}).get("expressionWarnings")


def test_actual_api_admits_openbao_restricted_manifests_and_denies_privilege_escalation(api):
    """OpenBao runs in bigrae-openbao under restricted Pod Security without any ADR-006 exception."""
    from pathlib import Path

    import yaml
    from installation.onprem_release import parse_release_manifest
    from installation.settings_onprem import OnpremSettings

    from onprem_openbao_kube import OPENBAO_NAMESPACE, render_openbao_manifests

    root = Path(__file__).resolve().parents[3]
    raw = yaml.safe_load((root / "shifter/installation/examples/onprem.yaml").read_text())["settings"]
    for index, host in enumerate(raw["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    raw["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    raw["openbao"] = {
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
    manifest_raw = json.loads((root / "shifter/installation/examples/onprem-release.json").read_text())
    manifest_raw["components"]["openbao"] = {
        "version": "2.7.3",
        "origin": "oci://registry.example.invalid/openbao/openbao-ubi",
        "architecture": "amd64",
        "digest": "sha256:" + "d" * 64,
    }
    objects = render_openbao_manifests(
        OnpremSettings.model_validate(raw),
        parse_release_manifest(json.dumps(manifest_raw)),
        tls_bundle={"tls.crt": "CERT", "tls.key": "KEY", "ca.crt": "CA"},
    )
    try:
        for item in objects:
            if item["kind"] in {"Namespace", "ServiceAccount", "ConfigMap", "Secret", "NetworkPolicy", "Service"}:
                api("apply", "-f", "-", body=item)
        sts = next(item for item in objects if item["kind"] == "StatefulSet")
        api("create", "--dry-run=server", "-f", "-", body=sts)

        pod_spec = copy.deepcopy(sts["spec"]["template"]["spec"])
        # Replace PVC references with emptyDir for standalone Pod dry-run against restricted Pod Security.
        pod_spec["volumes"].extend([{"name": "data", "emptyDir": {}}, {"name": "audit", "emptyDir": {}}])
        valid_pod = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "openbao-0", "namespace": OPENBAO_NAMESPACE},
            "spec": pod_spec,
        }
        api("create", "--dry-run=server", "-f", "-", body=valid_pod)

        for mutation in ("ipc_lock", "root_user", "host_network"):
            invalid_pod = copy.deepcopy(valid_pod)
            if mutation == "ipc_lock":
                invalid_pod["spec"]["containers"][0]["securityContext"]["capabilities"]["add"] = ["IPC_LOCK"]
            elif mutation == "root_user":
                invalid_pod["spec"]["securityContext"]["runAsUser"] = 0
                invalid_pod["spec"]["securityContext"]["runAsNonRoot"] = False
            else:
                invalid_pod["spec"]["hostNetwork"] = True
            denied = api("create", "--dry-run=server", "-f", "-", body=invalid_pod, check=False)
            assert denied.returncode != 0 and "PodSecurity" in denied.stderr and "restricted" in denied.stderr, (
                mutation,
                denied.stderr,
            )
    finally:
        api("delete", "namespace", OPENBAO_NAMESPACE, "--wait=false", "--ignore-not-found")


def _pod_from(workload: dict[str, object], name: str) -> dict[str, object]:
    """Render the Pod that a workload controller creates from its template."""
    template = copy.deepcopy(workload["spec"]["template"])
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {**template.get("metadata", {}), "name": name, "namespace": "bigrae-identity"},
        "spec": template["spec"],
    }


@pytest.fixture
def identity_api(api):
    yield api
    api("delete", "validatingadmissionpolicybinding", "dedicated-identity-pods-binding", "--ignore-not-found")
    api("delete", "validatingadmissionpolicy", "dedicated-identity-pods", "--ignore-not-found")
    api("delete", "namespace", "bigrae-identity", "--wait=false", "--ignore-not-found")


def test_actual_api_enforces_identity_pods_and_separates_credentials(identity_api):
    """The rendered server and migration Pods are admitted, and each changed duty is refused."""
    from onprem_keycloak_kube import (
        identity_namespace,
        migration_job,
        network_policies,
        pod_policy,
        server_objects,
        service_accounts,
    )
    from tests.test_onprem_keycloak import identity_settings

    api = identity_api
    image = "registry.example.invalid/keycloak@sha256:" + "a" * 64
    settings = identity_settings()
    api("apply", "-f", "-", body=identity_namespace("synthetic"))
    # This harness runs no controller manager, so it has no default service account.
    default = {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "default"}}
    api("apply", "-n", "bigrae-identity", "-f", "-", body=default)
    for item in (*service_accounts(settings), *network_policies(), *pod_policy(settings, image)):
        api("apply", "-f", "-", body=item)
    workloads = server_objects(settings, "synthetic", image)
    for item in (*workloads, migration_job(settings, "synthetic", image, "bigrae-install-x")):
        api("apply", "--dry-run=server", "-f", "-", body=item)
    server = _pod_from(workloads[-1], "keycloak-0")
    migration = _pod_from(migration_job(settings, "synthetic", image, "bigrae-install-x"), "migration-0")

    callers = {
        name: f"system:serviceaccount:kube-system:{name}"
        for name in ("replicaset-controller", "job-controller", "generic-garbage-collector")
    }
    metadata = {"name": "test-identity-controllers", "namespace": "bigrae-identity"}
    group = "rbac.authorization.k8s.io"
    rules = [{"apiGroups": [""], "resources": ["pods"], "verbs": ["create", "get", "update"]}]
    subjects = [{"kind": "ServiceAccount", "name": name, "namespace": "kube-system"} for name in callers]
    reference = {"apiGroup": group, "kind": "Role", "name": metadata["name"]}
    for item in (
        {"apiVersion": f"{group}/v1", "kind": "Role", "metadata": metadata, "rules": rules},
        {
            "apiVersion": f"{group}/v1",
            "kind": "RoleBinding",
            "metadata": metadata,
            "roleRef": reference,
            "subjects": subjects,
        },
    ):
        api("apply", "-f", "-", body=item)

    def denied(pod, caller=None) -> str:
        account = pod["spec"]["serviceAccountName"]
        caller = caller or ("job-controller" if account == "keycloak-migrator" else "replicaset-controller")
        result = api("create", "--dry-run=server", "-f", "-", body=pod, caller=callers[caller], check=False)
        return result.stderr if result.returncode else ""

    changed = copy.deepcopy(server)
    changed["spec"]["containers"][0]["image"] = "registry.example.invalid/other@sha256:" + "b" * 64
    for _ in range(50):
        if "dedicated-identity-pods" in denied(changed):
            break
        time.sleep(0.1)
    else:
        pytest.fail("identity pod policy did not enforce Deny")
    assert denied(server) == ""
    assert denied(migration) == ""
    assert "dedicated-identity-pods" in denied(server, "job-controller")
    assert "dedicated-identity-pods" in denied(migration, "replicaset-controller")

    def secret_of(pod, name):
        for item in pod["spec"]["containers"][0]["env"]:
            if "valueFrom" in item:
                item["valueFrom"]["secretKeyRef"]["name"] = name

    for pod, mutation in (
        (server, lambda p: secret_of(p, "keycloak-migration")),
        (migration, lambda p: secret_of(p, "keycloak-runtime-database")),
        (server, lambda p: p["spec"].update(serviceAccountName="default")),
        (server, lambda p: p["spec"].update(automountServiceAccountToken=True)),
        (server, lambda p: p["spec"]["containers"][0].update(command=["/bin/sh"])),
        (server, lambda p: p["spec"]["containers"][0]["securityContext"].update(readOnlyRootFilesystem=False)),
        (
            server,
            lambda p: p["spec"].update(
                initContainers=[
                    {k: p["spec"]["containers"][0][k] for k in ("image", "securityContext")} | {"name": "extra"}
                ]
            ),
        ),
        (
            server,
            lambda p: p["spec"]["volumes"].append({"name": "x", "secret": {"secretName": "keycloak-migration"}}),
        ),
    ):
        tampered = copy.deepcopy(pod)
        mutation(tampered)
        assert "dedicated-identity-pods" in denied(tampered)
    installed = json.loads(api("get", "validatingadmissionpolicy", "dedicated-identity-pods", "-o", "json").stdout)
    assert not installed.get("status", {}).get("typeChecking", {}).get("expressionWarnings")

    # After an upgrade, a controller can still finish an old Pod but cannot change its containers.
    created = json.loads(
        api("create", "-f", "-", "-o", "json", body=server, caller=callers["replicaset-controller"]).stdout
    )
    newer = "registry.example.invalid/keycloak@sha256:" + "c" * 64
    for item in pod_policy(settings, newer):
        api("apply", "-f", "-", body=item)
    for _ in range(50):
        if "dedicated-identity-pods" in denied(server):
            break
        time.sleep(0.1)
    else:
        pytest.fail("the replaced identity pod policy did not take effect")
    finished = copy.deepcopy(created)
    finished["metadata"]["labels"]["finished"] = "true"
    collector = callers["generic-garbage-collector"]
    api("replace", "--dry-run=server", "-f", "-", body=finished, caller=collector)
    finished["spec"]["containers"][0]["image"] = "registry.example.invalid/other@sha256:" + "b" * 64
    refused = api("replace", "--dry-run=server", "-f", "-", body=finished, caller=collector, check=False)
    assert "dedicated-identity-pods" in refused.stderr
    api("delete", "pod", "keycloak-0", "-n", "bigrae-identity", "--wait=false", "--ignore-not-found")
