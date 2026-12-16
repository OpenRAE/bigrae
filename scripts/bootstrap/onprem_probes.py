"""Actual API admission and reachable positive/negative dataplane probes."""

from __future__ import annotations

import copy
import json
import time
import uuid
from ipaddress import IPv4Address

from installation.onprem_release import ArtifactPin
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult
from onprem_access import HostAccess
from onprem_kube import APPLICATION_NAMESPACES, CANONICAL_NAMESPACE, apply, default_deny, namespace
from onprem_types import JsonObject


def restricted_pod(name: str, ns: str, image: str) -> JsonObject:
    """Build a minimal Pod that meets the restricted Pod Security standard."""
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": ns},
        "spec": {
            "automountServiceAccountToken": False,
            "enableServiceLinks": False,
            "restartPolicy": "Never",
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 65532,
                "runAsGroup": 65532,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "probe",
                    "image": image,
                    "imagePullPolicy": "Never",
                    "command": ["/bin/sleep", "3600"],
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "resources": {
                        "requests": {"cpu": "10m", "memory": "16Mi"},
                        "limits": {"cpu": "100m", "memory": "64Mi"},
                    },
                }
            ],
        },
    }


def _dry_run(access: HostAccess, item: JsonObject, *, check: bool = True) -> ProcessResult:
    """Submit one object to API admission without creating it."""
    return access.kubectl("create", "--dry-run=server", "-f", "-", input_text=json.dumps(item), check=check)


def wait_for_system_policy(access: HostAccess, *, control_namespace: str = CANONICAL_NAMESPACE) -> None:
    """The same valid Pod succeeds outside and fails inside the system boundary."""
    image = "registry.example.invalid/admission-probe@sha256:" + "a" * 64
    control = restricted_pod("foundation-activation-probe", control_namespace, image)
    # This account is created only in the private canonicalization namespace.
    control["spec"]["serviceAccountName"] = "default"
    _dry_run(access, control)
    denied = restricted_pod("foundation-activation-probe", "kube-system", image)
    for _ in range(20):
        result = _dry_run(access, denied, check=False)
        if result.returncode and "dedicated-foundation-system-pods" in result.stderr:
            return
        time.sleep(0.5)
    raise DeploymentInputError("foundation system admission has not become effective")


def verify_admission(access: HostAccess) -> None:
    """A different API/RBAC failure does not count as a successful denial test."""
    image = "registry.example.invalid/admission-probe@sha256:" + "a" * 64
    for ns in APPLICATION_NAMESPACES:
        valid = restricted_pod("foundation-admission-probe", ns, image)
        _dry_run(access, valid)
        for field in ("privileged", "hostNetwork", "hostPath"):
            invalid = copy.deepcopy(valid)
            if field == "privileged":
                # API validation rejects privileged with allowPrivilegeEscalation false before Pod Security runs.
                context = invalid["spec"]["containers"][0]["securityContext"]
                context.update(privileged=True, allowPrivilegeEscalation=True)
            elif field == "hostNetwork":
                invalid["spec"][field] = True
            else:
                invalid["spec"]["volumes"] = [{"name": "host", "hostPath": {"path": "/etc"}}]
            result = _dry_run(access, invalid, check=False)
            if not result.returncode or "PodSecurity" not in result.stderr or "restricted" not in result.stderr:
                raise DeploymentInputError("restricted application admission denial was not established")
    identity = "system:serviceaccount:shifter-platform:default"
    for verb, resource, ns in (
        ("create", "pods", "kube-system"),
        ("patch", "namespaces", ""),
        ("delete", "validatingadmissionpolicies", ""),
        ("patch", "validatingadmissionpolicybindings", ""),
    ):
        result = access.kubectl(
            "auth",
            "can-i",
            verb,
            resource,
            "--namespace=" + ns,
            "--as=" + identity,
            "--as-group=system:authenticated",
            "--as-group=system:serviceaccounts",
            "--as-group=system:serviceaccounts:shifter-platform",
            check=False,
        )
        if result.stdout.strip() != "no":
            raise DeploymentInputError("an application identity can mutate the foundation security boundary")


def _allow_traffic(ns: str) -> list[JsonObject]:
    """Allow client egress to servers and server ingress from clients on TCP 8080 only."""
    result = []
    for role, direction, peer in (("server", "Ingress", "client"), ("client", "Egress", "server")):
        ingress = direction == "Ingress"
        result.append(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": {
                    "name": "allow-" + role,
                    "namespace": ns,
                },
                "spec": {
                    "podSelector": {"matchLabels": {"role": role}},
                    "policyTypes": [direction],
                    "ingress" if ingress else "egress": [
                        {
                            "from" if ingress else "to": [{"podSelector": {"matchLabels": {"role": peer}}}],
                            "ports": [{"protocol": "TCP", "port": 8080}],
                        }
                    ],
                },
            }
        )
    return result


def _probe_pods(settings: OnpremSettings, ns: str, image: str) -> list[JsonObject]:
    """Place one client and one server probe Pod on each platform host."""
    pods = []
    for index, host in enumerate(settings.inventory.platform_hosts):
        for role in ("client", "server"):
            pod = restricted_pod(f"{role}-{index}", ns, image)
            pod["metadata"]["labels"] = {"role": role}
            pod["spec"]["nodeSelector"] = {"kubernetes.io/hostname": host.name}
            if role == "server":
                pod["spec"]["containers"][0].update(
                    command=[
                        "/bin/sh",
                        "-c",
                        "mkdir -p /work/www; echo foundation-ok > /work/www/index.html; "
                        "exec httpd -f -p 8080 -h /work/www",
                    ],
                    volumeMounts=[{"name": "work", "mountPath": "/work"}],
                )
                pod["spec"]["volumes"] = [{"name": "work", "emptyDir": {"sizeLimit": "1Mi"}}]
            pods.append(pod)
    return pods


def verify_network(access: HostAccess, settings: OnpremSettings, pin: ArtifactPin | None) -> None:
    """Check every same-node/cross-node pair with allow/deny/allow controls."""
    if pin is None or not pin.origin.startswith("oci://"):
        raise DeploymentInputError("network verification requires an approved immutable probe image")
    image = pin.origin.removeprefix("oci://") + "@" + pin.digest
    ns = "bigrae-probe-" + uuid.uuid4().hex[:12]
    apply(access, [namespace(ns), default_deny(ns)])
    try:
        apply(access, _probe_pods(settings, ns, image))
        access.kubectl("wait", "pods", "--all", "-n", ns, "--for=condition=Ready", "--timeout=300s")
        addresses = []
        for index in range(3):
            value = json.loads(access.kubectl("get", "pod", f"server-{index}", "-n", ns, "-o", "json").stdout)
            address = IPv4Address(value["status"]["podIP"])
            if address not in settings.network.pod_cidr:
                raise DeploymentInputError("network probe destination is outside the declared Pod network")
            addresses.append(str(address))
        allowed = _allow_traffic(ns)
        # Isolate each direction: otherwise a working ingress implementation could
        # hide a broken egress implementation (or the reverse).
        apply(access, allowed)
        for removed in (None, "allow-server", None, "allow-client", None):
            expected = removed is None
            if removed:
                access.kubectl("delete", "networkpolicy", removed, "-n", ns)
            else:
                apply(access, allowed)
            for index in range(3):
                for address in addresses:
                    _traffic_probe(access, ns, index, address, expected)
    finally:
        access.kubectl("delete", "namespace", ns, "--wait=true", "--timeout=120s")


def _traffic_probe(access: HostAccess, ns: str, index: int, address: str, expected: bool) -> None:
    """Wait boundedly for dataplane convergence, preserving positive controls."""
    for _ in range(10):
        result = access.kubectl(
            "exec",
            "-n",
            ns,
            f"client-{index}",
            "--",
            "/bin/wget",
            "-qO-",
            "-T",
            "3",
            # The probe stays on the Pod network, where strict WireGuard ingress drops clear text.
            f"http://{address}:8080/",  # NOSONAR - encrypted overlay path; the body is a fixed marker
            check=False,
        )
        if expected and result.returncode == 0 and result.stdout.strip() == "foundation-ok":
            return
        if not expected and result.returncode != 0 and "command terminated with exit code" in result.stderr:
            return
        time.sleep(0.5)
    raise DeploymentInputError("foundation network-policy enforcement was not established")
