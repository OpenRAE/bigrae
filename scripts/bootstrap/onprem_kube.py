"""Foundation admission, ARP VIP, and restricted namespace installation."""

from __future__ import annotations

import copy
import json
from typing import TYPE_CHECKING

from installation.onprem_inventory import PlatformHost
from installation.onprem_release import OnpremReleaseManifest
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_policy import system_pod_policy
from onprem_types import JsonObject

if TYPE_CHECKING:
    from onprem_contract_custody import ContractCustody
    from onprem_state import FoundationState

APPLICATION_NAMESPACES = ("shifter-platform", "shifter-jobs", "shifter-plugins", "shifter-acquisition")
CANONICAL_NAMESPACE = "bigrae-foundation-canonical"
# Each foundation wait has the same bound.
ROLLOUT_TIMEOUT = "--timeout=600s"


def namespace(name: str, level: str = "restricted") -> JsonObject:
    """Declare a namespace that enforces one Pod Security level and audits restricted."""
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": name,
            "labels": {
                "pod-security.kubernetes.io/" + key: value
                for key, value in (
                    ("enforce", level),
                    ("enforce-version", "latest"),
                    ("audit", "restricted"),
                    ("warn", "restricted"),
                )
            },
        },
    }


def apply(access: HostAccess, objects: list[JsonObject]) -> None:
    """Apply the objects as one list through the host administrator configuration."""
    access.kubectl("apply", "-f", "-", input_text=json.dumps({"apiVersion": "v1", "kind": "List", "items": objects}))


def default_deny(name: str) -> JsonObject:
    """Deny all ingress and egress for every Pod in the namespace."""
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {
            "name": "foundation-default-deny",
            "namespace": name,
        },
        "spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"], "ingress": [], "egress": []},
    }


def _vip_authority() -> list[JsonObject]:
    """Grant kube-vip only its own leader-election lease in bigrae-system."""
    return [
        {
            "apiVersion": "v1",
            "kind": "ServiceAccount",
            "metadata": {"name": "kube-vip", "namespace": "bigrae-system"},
            "automountServiceAccountToken": False,
        },
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "Role",
            "metadata": {"name": "kube-vip", "namespace": "bigrae-system"},
            "rules": [
                {"apiGroups": ["coordination.k8s.io"], "resources": ["leases"], "verbs": ["create"]},
                {
                    "apiGroups": ["coordination.k8s.io"],
                    "resources": ["leases"],
                    "resourceNames": ["plndr-cp-lock"],
                    "verbs": ["get", "update"],
                },
            ],
        },
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "RoleBinding",
            "metadata": {"name": "kube-vip", "namespace": "bigrae-system"},
            "roleRef": {
                "apiGroup": "rbac.authorization.k8s.io",
                "kind": "Role",
                "name": "kube-vip",
            },
            "subjects": [{"kind": "ServiceAccount", "name": "kube-vip", "namespace": "bigrae-system"}],
        },
    ]


def _vip_api_identity() -> JsonObject:
    """Project a short-lived API token, the cluster CA, and the namespace for kube-vip."""
    return {
        "name": "api-identity",
        "projected": {
            "defaultMode": 420,
            "sources": [
                {"serviceAccountToken": {"path": "token", "expirationSeconds": 3600}},
                {"configMap": {"name": "kube-root-ca.crt", "items": [{"key": "ca.crt", "path": "ca.crt"}]}},
                {
                    "downwardAPI": {
                        "items": [
                            {
                                "path": "namespace",
                                "fieldRef": {"apiVersion": "v1", "fieldPath": "metadata.namespace"},
                            }
                        ]
                    }
                },
            ],
        },
    }


def _vip_environment(settings: OnpremSettings, host: PlatformHost) -> list[JsonObject]:
    """Configure ARP leader election for the declared VIP on the declared host interface."""
    values = {
        "vip_arp": "true",
        "vip_interface": host.platform_interface,
        "address": str(settings.network.platform_vip),
        "port": "6443",
        "vip_cidr": "32",
        "cp_enable": "true",
        "svc_enable": "false",
        "vip_leaderelection": "true",
        "vip_leaseduration": "15",
        "vip_renewdeadline": "10",
        "vip_retryperiod": "2",
        "cp_namespace": "bigrae-system",
        "vip_leasename": "plndr-cp-lock",
        "KUBERNETES_SERVICE_HOST": "127.0.0.1",
        "KUBERNETES_SERVICE_PORT": "6443",
    }
    return [{"name": key, "value": value} for key, value in values.items()]


def _vip_pod_spec(settings: OnpremSettings, host: PlatformHost, image: str) -> JsonObject:
    """Run kube-vip on one host with only the network capabilities that ARP needs."""
    return {
        "serviceAccountName": "kube-vip",
        "automountServiceAccountToken": False,
        "hostNetwork": True,
        "enableServiceLinks": False,
        "dnsPolicy": "ClusterFirstWithHostNet",
        "nodeSelector": {"kubernetes.io/hostname": host.name},
        "securityContext": {"seccompProfile": {"type": "RuntimeDefault"}},
        "containers": [
            {
                "name": "kube-vip",
                "image": image,
                "imagePullPolicy": "IfNotPresent",
                "args": ["manager"],
                "securityContext": {
                    "runAsUser": 0,
                    "readOnlyRootFilesystem": True,
                    "allowPrivilegeEscalation": False,
                    "capabilities": {"drop": ["ALL"], "add": ["NET_ADMIN", "NET_RAW"]},
                },
                "env": _vip_environment(settings, host),
                "volumeMounts": [
                    {
                        "name": "api-identity",
                        "mountPath": "/var/run/secrets/kubernetes.io/serviceaccount",
                        "readOnly": True,
                    }
                ],
                "resources": {
                    "requests": {"cpu": "100m", "memory": "64Mi"},
                    "limits": {"cpu": "500m", "memory": "256Mi"},
                },
            }
        ],
        "volumes": [_vip_api_identity()],
    }


def vip_objects(settings: OnpremSettings, manifest: OnpremReleaseManifest) -> list[JsonObject]:
    """One declared VIP, explicit per-host NICs, and namespaced lease authority."""
    pin = manifest.components.kube_vip
    if not pin.origin.startswith("oci://"):
        raise DeploymentInputError("kube-vip requires an exact OCI image origin")
    image = pin.origin.removeprefix("oci://") + "@" + pin.digest
    objects = _vip_authority()
    for host in settings.inventory.platform_hosts:
        name = "kube-vip-" + host.name
        objects.append(
            {
                "apiVersion": "apps/v1",
                "kind": "DaemonSet",
                "metadata": {"name": name, "namespace": "bigrae-system"},
                "spec": {
                    "selector": {"matchLabels": {"app": name}},
                    "template": {"metadata": {"labels": {"app": name}}, "spec": _vip_pod_spec(settings, host, image)},
                },
            }
        )
    return objects


def daemonset_spec(spec: JsonObject, node: str) -> JsonObject:
    """Apply the native DaemonSet controller's documented Pod transformations."""
    spec = copy.deepcopy(spec)
    affinity = spec.setdefault("affinity", {})
    affinity["nodeAffinity"] = {
        "requiredDuringSchedulingIgnoredDuringExecution": {
            "nodeSelectorTerms": [
                {"matchFields": [{"key": "metadata.name", "operator": "In", "values": [node]}]},
            ]
        }
    }
    tolerations = spec.setdefault("tolerations", [])
    keys = [
        ("not-ready", "NoExecute"),
        ("unreachable", "NoExecute"),
        ("disk-pressure", "NoSchedule"),
        ("memory-pressure", "NoSchedule"),
        ("pid-pressure", "NoSchedule"),
        ("unschedulable", "NoSchedule"),
    ]
    if spec.get("hostNetwork"):
        keys.append(("network-unavailable", "NoSchedule"))
    for key, effect in keys:
        value = {"key": "node.kubernetes.io/" + key, "operator": "Exists", "effect": effect}
        if value not in tolerations:
            tolerations.append(value)
    return spec


def canonical_profile(access: HostAccess, profile: JsonObject) -> JsonObject:
    """API defaults operate on trusted release templates, never submitted work."""
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "canonical-probe", "namespace": CANONICAL_NAMESPACE},
        "spec": profile["spec"],
    }
    spec = json.loads(
        access.kubectl("create", "--dry-run=server", "-f", "-", "-o", "json", input_text=json.dumps(pod)).stdout
    )["spec"]
    generated = {volume["name"] for volume in spec.get("volumes", []) if volume["name"].startswith("kube-api-access-")}
    mounts = [
        mount
        for container in [*spec.get("containers", []), *spec.get("initContainers", [])]
        for mount in container.get("volumeMounts", [])
    ]
    for item in [*spec.get("volumes", []), *mounts]:
        if item["name"] in generated:
            item["name"] = "__KUBE_API_ACCESS__"
    return {**profile, "spec": spec}


def _canonical_variants(access: HostAccess, profiles: list[JsonObject], settings: OnpremSettings) -> list[JsonObject]:
    """Canonicalize each profile once unassigned and once for each node that can run it."""
    accounts = {profile["spec"]["serviceAccountName"] for profile in profiles} | {"default"}
    apply(
        access,
        [
            {
                "apiVersion": "v1",
                "kind": "ServiceAccount",
                "metadata": {
                    "name": name,
                    "namespace": CANONICAL_NAMESPACE,
                },
            }
            for name in sorted(accounts)
        ],
    )
    result = []
    for profile in profiles:
        canonical = canonical_profile(access, profile)
        result.append(canonical)
        if "nodeName" in canonical["spec"]:
            continue
        if profile["controller"] == "daemon-set-controller":
            nodes = canonical["spec"]["affinity"]["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][
                "nodeSelectorTerms"
            ][0]["matchFields"][0]["values"]
        else:
            nodes = [host.name for host in settings.inventory.platform_hosts]
        for node in nodes:
            assigned = copy.deepcopy(canonical)
            assigned["spec"]["nodeName"] = node
            result.append(assigned)
    return result


def _canonical_object_spec(access: HostAccess, item: JsonObject) -> JsonObject:
    """Read the API server defaults for an object without creating it."""
    item = copy.deepcopy(item)
    item["metadata"]["name"] += "-expected"
    return json.loads(
        access.kubectl("create", "--dry-run=server", "-f", "-", "-o", "json", input_text=json.dumps(item)).stdout
    )["spec"]


def _publish_contract_policy(
    access: HostAccess, custody: ContractCustody, *, control_namespace: str = CANONICAL_NAMESPACE
) -> None:
    """Replace admission only from its retained predecessor, then wait for enforcement."""
    digest = custody.state.value["contracts_sha256"]
    policy, binding = system_pod_policy(custody.profiles)
    for item in (policy, binding):
        item["metadata"]["annotations"] = {
            "bigrae.io/installation": custody.state.installation_id,
            "bigrae.io/foundation-contract": digest,
        }
        found = access.kubectl("get", item["kind"], item["metadata"]["name"], "-o", "json", check=False)
        if found.returncode:
            if "NotFound" not in found.stderr:
                raise DeploymentInputError("foundation admission readback failed")
            continue
        existing = json.loads(found.stdout)
        annotations = existing["metadata"].get("annotations", {})
        if annotations.get("bigrae.io/installation") != custody.state.installation_id:
            raise DeploymentInputError("foundation admission belongs to another installation")
        previous = custody.read(annotations.get("bigrae.io/foundation-contract"), allow_retained_predecessor=True)
        if any(custody.value["components"].get(key) != value for key, value in previous["components"].items()):
            raise DeploymentInputError("foundation admission is not a retained bootstrap predecessor")
        old_profiles = [profile for key in sorted(previous["components"]) for profile in previous["components"][key]]
        expected = system_pod_policy(old_profiles)[0 if item["kind"] == "ValidatingAdmissionPolicy" else 1]
        if existing["spec"] != _canonical_object_spec(access, expected):
            raise DeploymentInputError("installed foundation admission drifted from retained contracts")
    apply(access, [policy, binding])
    from onprem_probes import wait_for_system_policy

    wait_for_system_policy(access, control_namespace=control_namespace)


def _retain_native_component(
    access: HostAccess, custody: ContractCustody, component: str, profiles: list[JsonObject], settings: OnpremSettings
) -> None:
    """Retain a component contract once, then publish the admission policy for it."""
    if component not in custody.value["components"]:
        custody.retain(component, _canonical_variants(access, profiles, settings))
    _publish_contract_policy(access, custody)


def _vip_profiles(objects: list[JsonObject]) -> list[JsonObject]:
    """Derive one kube-vip Pod profile from each per-host DaemonSet."""
    profiles = []
    for item in objects:
        if item["kind"] == "DaemonSet":
            spec = item["spec"]["template"]["spec"]
            profiles.append(
                {
                    "component": "kube-vip",
                    "namespace": "bigrae-system",
                    "controller": "daemon-set-controller",
                    "spec": daemonset_spec(spec, spec["nodeSelector"]["kubernetes.io/hostname"]),
                }
            )
    return profiles


def configure_cluster(
    access: HostAccess,
    settings: OnpremSettings,
    configuration: JsonObject,
    manifest: OnpremReleaseManifest,
    state: FoundationState,
) -> None:
    """Derive native contracts only inside the admitted, closed bootstrap."""
    from onprem_contract_custody import ContractCustody
    from onprem_native import chart_source, cilium_values, job_profile, release_workloads, workload_profiles

    if json.loads(access.kubectl("get", "mutatingwebhookconfigurations", "-o", "json").stdout)["items"]:
        raise DeploymentInputError("foundation canonicalization refuses unexpected mutating webhooks")
    apply(access, [namespace(CANONICAL_NAMESPACE, "privileged"), default_deny(CANONICAL_NAMESPACE)])
    apply(
        access,
        [
            {
                "apiVersion": "v1",
                "kind": "ServiceAccount",
                "metadata": {"name": "default", "namespace": CANONICAL_NAMESPACE},
            }
        ],
    )
    custody = ContractCustody(state)
    charts = {}
    pins = {"cilium": manifest.components.cilium, "coredns": manifest.foundation.coredns_chart}
    values = {"cilium": cilium_values(settings, configuration), "coredns": configuration["coredns_values"]}
    objects = vip_objects(settings, manifest)
    try:
        for name in ("cilium", "coredns"):
            chart, source = chart_source(access, "rke2-" + name, pins[name], values[name])
            custody.source("rke2-" + name, source)
            charts[name] = chart
            component = "helm-" + name
            if component not in custody.value["components"]:
                profile = job_profile(access, chart, component, configuration["images"][component])
                custody.retain(component, _canonical_variants(access, [profile], settings))
        _publish_contract_policy(access, custody)
        apply(access, [namespace("kube-system", "privileged")])
        for name, components in (
            ("cilium", {"cilium", "cilium-operator"}),
            ("coredns", {"coredns", "coredns-autoscaler"}),
        ):
            if not components.issubset(custody.value["components"]):
                access.kubectl(
                    "wait",
                    "job/helm-install-rke2-" + name,
                    "-n",
                    "kube-system",
                    "--for=condition=complete",
                    ROLLOUT_TIMEOUT,
                )
                workloads = release_workloads(access, "rke2-" + name, pins[name], values[name])
                profiles = workload_profiles(workloads, components, settings, configuration)
                for component in sorted(components):
                    _retain_native_component(access, custody, component, profiles[component], settings)
            if name == "cilium":
                access.kubectl("rollout", "status", "daemonset/cilium", "-n", "kube-system", ROLLOUT_TIMEOUT)
        if "kube-vip" not in custody.value["components"]:
            _retain_native_component(access, custody, "kube-vip", _vip_profiles(objects), settings)
        apply(access, [namespace("bigrae-system", "privileged"), default_deny("bigrae-system")])
        apply(access, objects)
        apply(access, [namespace(name) for name in APPLICATION_NAMESPACES])
        apply(access, [default_deny(name) for name in APPLICATION_NAMESPACES])
        primary = min(settings.inventory.platform_hosts, key=lambda host: host.name)
        access.kubectl(
            "rollout", "status", "daemonset/kube-vip-" + primary.name, "-n", "bigrae-system", ROLLOUT_TIMEOUT
        )
        access.kubectl("--server=https://" + str(settings.network.platform_vip) + ":6443", "get", "--raw", "/readyz")
    finally:
        access.kubectl("delete", "namespace", CANONICAL_NAMESPACE, "--wait=false", "--ignore-not-found")


def foundation_workloads(settings: OnpremSettings) -> list[tuple[str, str]]:
    """Every foundation workload that must be available before readiness."""
    return [
        ("daemonset/cilium", "kube-system"),
        ("deployment/cilium-operator", "kube-system"),
        ("deployment/rke2-coredns-rke2-coredns", "kube-system"),
        ("deployment/rke2-coredns-rke2-coredns-autoscaler", "kube-system"),
        *(("daemonset/kube-vip-" + host.name, "bigrae-system") for host in settings.inventory.platform_hosts),
    ]


def verify_foundation_workloads(access: HostAccess, settings: OnpremSettings) -> None:
    """Require every foundation workload to be available and Cilium to drop unencrypted Pod traffic."""
    for workload, namespace in foundation_workloads(settings):
        result = access.kubectl("rollout", "status", workload, "-n", namespace, ROLLOUT_TIMEOUT, check=False)
        if result.returncode:
            raise DeploymentInputError("a foundation workload did not become available")
    config = json.loads(access.kubectl("get", "configmap", "cilium-config", "-n", "kube-system", "-o", "json").stdout)
    if config.get("data", {}).get("enable-encryption-strict-mode-ingress") != "true":
        raise DeploymentInputError("Cilium does not drop pod traffic that is not encrypted")


def verify_cluster(access: HostAccess, settings: OnpremSettings, manifest: OnpremReleaseManifest) -> None:
    """Readiness needs the complete declared topology and installed controls."""
    access.kubectl("wait", "nodes", "--all", "--for=condition=Ready", ROLLOUT_TIMEOUT)
    # The privileged canonicalization namespace must not outlive the closed bootstrap.
    access.kubectl("wait", "--for=delete", "namespace/" + CANONICAL_NAMESPACE, "--timeout=300s")
    nodes = json.loads(access.kubectl("get", "nodes", "-o", "json").stdout)["items"]
    if {item["metadata"]["name"] for item in nodes} != {host.name for host in settings.inventory.platform_hosts}:
        raise DeploymentInputError("observed platform cluster membership does not match")
    for node in nodes:
        if node["status"]["nodeInfo"]["kubeletVersion"].removeprefix("v") != manifest.components.rke2.version:
            raise DeploymentInputError("platform node version does not match the admitted release")
    for name in APPLICATION_NAMESPACES:
        value = json.loads(access.kubectl("get", "namespace", name, "-o", "json").stdout)
        if value["metadata"]["labels"].get("pod-security.kubernetes.io/enforce") != "restricted":
            raise DeploymentInputError("application namespace does not enforce restricted Pod Security")
    verify_foundation_workloads(access, settings)
    from onprem_static import verify_etcd_members

    verify_etcd_members(access, settings)
    from onprem_probes import verify_admission, verify_network

    verify_admission(access)
    verify_network(access, settings, manifest.foundation.probe_image)
