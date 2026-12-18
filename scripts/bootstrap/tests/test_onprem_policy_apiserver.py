"""Compile and enforce exact system Pod policy on the real local API harness."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import time

import pytest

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
    invoke("delete", "validatingadmissionpolicybinding", "dedicated-foundation-system-pods", "--ignore-not-found")
    invoke("delete", "validatingadmissionpolicy", "dedicated-foundation-system-pods", "--ignore-not-found")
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
