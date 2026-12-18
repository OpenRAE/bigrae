"""Scoped ADR-006-R6 CEL admission policies for Rook/Ceph Pods, CRs, and StorageClasses."""

from __future__ import annotations

import json

from gcp_inputs import DeploymentInputError
from onprem_policy import _IMAGE, CEL_EXPRESSION_LIMIT, _pinned_containers, cel_literal
from onprem_storage_tls import STORAGE_NAMESPACE
from onprem_types import JsonObject

# Closed reviewed storage duties in rook-ceph: (namespace, serviceAccountName, controller).
STORAGE_DUTIES: dict[str, tuple[str, str, str]] = {
    "rook-operator": (STORAGE_NAMESPACE, "rook-ceph-system", "replicaset-controller"),
    "csi-rbdplugin": (STORAGE_NAMESPACE, "rook-csi-rbd-plugin-sa", "daemon-set-controller"),
    "csi-rbdplugin-provisioner": (STORAGE_NAMESPACE, "rook-csi-rbd-provisioner-sa", "replicaset-controller"),
    "rook-ceph-detect-version": (STORAGE_NAMESPACE, "rook-ceph-cmd-reporter", "job-controller"),
    "rook-ceph-mon-canary": (STORAGE_NAMESPACE, "rook-ceph-default", "replicaset-controller"),
    "rook-ceph-mon": (STORAGE_NAMESPACE, "rook-ceph-default", "replicaset-controller"),
    "rook-ceph-mgr": (STORAGE_NAMESPACE, "rook-ceph-mgr", "replicaset-controller"),
    "rook-ceph-osd-prepare": (STORAGE_NAMESPACE, "rook-ceph-osd", "job-controller"),
    "rook-ceph-osd": (STORAGE_NAMESPACE, "rook-ceph-osd", "replicaset-controller"),
    "rook-ceph-rgw": (STORAGE_NAMESPACE, "rook-ceph-rgw", "replicaset-controller"),
}
TRANSIENT_BOOTSTRAP_DUTIES = frozenset({"rook-ceph-mon-canary"})
STEADY_STORAGE_DUTIES = frozenset(set(STORAGE_DUTIES) - TRANSIENT_BOOTSTRAP_DUTIES)

_HOST_NETWORK_DUTIES = frozenset({"csi-rbdplugin"})
_HOST_PID_DUTIES = frozenset({"csi-rbdplugin"})
_HOST_IPC_DUTIES = frozenset({"rook-ceph-osd-prepare", "rook-ceph-osd"})
_LIB_MODULES_PATH = "/lib/modules"
_ROOK_VAR_PATH = "/var/lib/rook"
_ADMISSION_API_VERSION = "admissionregistration.k8s.io/v1"
_ALLOWED_HOST_PATHS: dict[str, tuple[str, ...]] = {
    "rook-operator": (),
    "csi-rbdplugin": ("/var/lib/kubelet", "/dev", "/sys", "/run/mount", _LIB_MODULES_PATH, "/etc/selinux"),
    "csi-rbdplugin-provisioner": ("/dev", "/sys", _LIB_MODULES_PATH),
    "rook-ceph-detect-version": (),
    "rook-ceph-mon-canary": (_ROOK_VAR_PATH,),
    "rook-ceph-mon": (_ROOK_VAR_PATH,),
    "rook-ceph-mgr": (_ROOK_VAR_PATH,),
    "rook-ceph-osd-prepare": (_ROOK_VAR_PATH, "/dev", "/run/udev", "/sys", _LIB_MODULES_PATH),
    "rook-ceph-osd": (_ROOK_VAR_PATH, "/dev", "/run/udev", "/sys", _LIB_MODULES_PATH),
    "rook-ceph-rgw": (_ROOK_VAR_PATH,),
}

STORAGE_POD_POLICY_NAME = "dedicated-storage-system-pods"
STORAGE_INPUT_POLICY_NAME = "dedicated-storage-operator-inputs"
MAX_STORAGE_PROFILES = 128


def _allowed_host_path(path: str, prefixes: tuple[str, ...]) -> bool:
    """Return True when path equals or resides strictly inside an allowed hostPath prefix."""
    return any(path == prefix or path.startswith(prefix.rstrip("/") + "/") for prefix in prefixes)


def _read_only_volume_mounts(spec: JsonObject, volume_name: str) -> bool:
    """Verify that volume_name is mounted at least once and exclusively readOnly."""
    mounts = [
        mount
        for container in [*spec.get("containers", []), *spec.get("initContainers", [])]
        if isinstance(container, dict)
        for mount in container.get("volumeMounts", [])
        if isinstance(mount, dict) and mount.get("name") == volume_name
    ]
    return bool(mounts) and all(mount.get("readOnly") is True for mount in mounts)


def _reviewed_storage_volume(component: str, spec: JsonObject, volume: object, prefixes: tuple[str, ...]) -> bool:
    """Verify one Pod volume against reviewed hostPath bounds and traversal checks."""
    if not isinstance(volume, dict) or "hostPath" not in volume:
        return True
    host_path = volume["hostPath"]
    if (
        not isinstance(host_path, dict)
        or not isinstance(host_path.get("path"), str)
        or ".." in host_path["path"].split("/")
    ):
        return False
    path = host_path["path"]
    return (
        isinstance(volume.get("name"), str) and _read_only_volume_mounts(spec, volume["name"])
        if component == "rook-ceph-osd-prepare" and path == "/"
        else _allowed_host_path(path, prefixes)
    )


def _reviewed_storage_bounds(component: str, spec: JsonObject) -> bool:
    """Enforce per-duty host namespace and hostPath ceilings before contract retention."""
    namespaces_ok = (
        (not bool(spec.get("hostIPC")) or component in _HOST_IPC_DUTIES)
        and (not bool(spec.get("hostPID")) or component in _HOST_PID_DUTIES)
        and (not bool(spec.get("hostNetwork")) or component in _HOST_NETWORK_DUTIES)
    )
    prefixes = _ALLOWED_HOST_PATHS[component]
    return namespaces_ok and all(
        _reviewed_storage_volume(component, spec, volume, prefixes) for volume in spec.get("volumes", [])
    )


def _storage_profile_identity_valid(component: str, profile: JsonObject) -> bool:
    """Verify namespace, controller, ServiceAccount, and absence of ephemeralContainers."""
    namespace, account, controller = STORAGE_DUTIES[component]
    spec = profile["spec"]
    if profile["namespace"] != namespace or profile["controller"] != controller or not isinstance(spec, dict):
        return False
    return spec.get("serviceAccountName") == account and not spec.get("ephemeralContainers")


def validate_storage_profile(profile: JsonObject) -> None:
    """Refuse a storage Pod contract outside reviewed duties, pins, host boundaries, or size bounds."""
    if (
        set(profile) != {"component", "namespace", "controller", "spec"}
        or profile.get("component") not in STORAGE_DUTIES
    ):
        raise DeploymentInputError("storage contract contains an unreviewed system duty")
    component = profile["component"]
    if not _storage_profile_identity_valid(component, profile) or not _reviewed_storage_bounds(
        component, profile["spec"]
    ):
        raise DeploymentInputError("storage system identity, host namespace, or mount is not reviewed")
    if not _pinned_containers(profile["spec"]):
        raise DeploymentInputError("every storage container must use an exact image digest")
    if len(json.dumps(profile)) > 65536:
        raise DeploymentInputError("storage system contract exceeds its bound")


def storage_pod_policy(profiles: list[JsonObject]) -> tuple[JsonObject, JsonObject]:
    """Render fail-closed CEL Pod admission for rook-ceph under ADR-006-R6."""
    if not profiles or len(profiles) > MAX_STORAGE_PROFILES:
        raise DeploymentInputError("storage admission requires a bounded nonempty set of reviewed contracts")
    contracts = []
    for index, profile in enumerate(profiles):
        validate_storage_profile(profile)
        caller = "system:serviceaccount:kube-system:" + profile["controller"]
        term = (
            "request.namespace == "
            + json.dumps(profile["namespace"])
            + " && request.userInfo.username == "
            + json.dumps(caller)
            + " && object.spec == dyn("
            + cel_literal(profile["spec"])
            + ")"
        )
        if len(term) > CEL_EXPRESSION_LIMIT:
            raise DeploymentInputError("a storage system contract exceeds the admission expression limit")
        contracts.append({"name": f"contract{index}", "expression": term})
    policy = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicy",
        "metadata": {"name": STORAGE_POD_POLICY_NAME},
        "spec": {
            "failurePolicy": "Fail",
            "matchConstraints": {
                "resourceRules": [
                    {
                        "apiGroups": [""],
                        "apiVersions": ["v1"],
                        "operations": ["CREATE", "UPDATE"],
                        "resources": ["pods", "pods/ephemeralcontainers"],
                    }
                ],
            },
            "matchConditions": [
                {
                    "name": "storage-namespace",
                    "expression": f"request.namespace == {json.dumps(STORAGE_NAMESPACE)}",
                },
                {
                    "name": "not-gc-finalizer-cleanup",
                    "expression": (
                        "!(request.operation == 'UPDATE' && "
                        "(!has(request.subResource) || request.subResource == '') && "
                        "request.userInfo.username == 'system:serviceaccount:kube-system:generic-garbage-collector' && "
                        "oldObject != null && object.spec == oldObject.spec)"
                    ),
                },
            ],
            "variables": [
                {
                    "name": "tokenVolumes",
                    "expression": (
                        "has(object.spec.volumes) ? "
                        "object.spec.volumes.filter(v, v.name.matches('^kube-api-access-[a-z0-9]{5}$')) : []"
                    ),
                },
                {
                    "name": "apiTokenName",
                    "expression": "size(variables.tokenVolumes) == 1 ? variables.tokenVolumes[0].name : ''",
                },
                *contracts,
            ],
            "validations": [
                {
                    "expression": " || ".join("variables." + item["name"] for item in contracts),
                    "message": "Storage Pods require their exact release specification and controller identity.",
                    "reason": "Forbidden",
                }
            ],
        },
    }
    binding = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": {"name": STORAGE_POD_POLICY_NAME},
        "spec": {"policyName": STORAGE_POD_POLICY_NAME, "validationActions": ["Deny"]},
    }
    return policy, binding


def _storage_cluster_input_expr(ns_lit: str, img_lit: str) -> str:
    """Build the CEL invariant expression guarding CephCluster resources."""
    return (
        "request.operation == 'DELETE' || request.resource.resource != 'cephclusters' || ("
        f"request.namespace == {ns_lit} && "
        "'spec' in variables.obj && 'cephVersion' in variables.obj.spec && "
        f"'image' in variables.obj.spec.cephVersion && variables.obj.spec.cephVersion.image == {img_lit} && "
        "(!('allowUnsupported' in variables.obj.spec.cephVersion) || "
        "variables.obj.spec.cephVersion.allowUnsupported == false) && "
        "(!('cephConfig' in variables.obj.spec) || variables.obj.spec.cephConfig == null || "
        "size(variables.obj.spec.cephConfig) == 0) && "
        "(!('external' in variables.obj.spec) || !('enable' in variables.obj.spec.external) || "
        "variables.obj.spec.external.enable == false) && "
        "'network' in variables.obj.spec && "
        "(!('provider' in variables.obj.spec.network) || variables.obj.spec.network.provider == '') && "
        "'connections' in variables.obj.spec.network && "
        "'encryption' in variables.obj.spec.network.connections && "
        "'enabled' in variables.obj.spec.network.connections.encryption && "
        "variables.obj.spec.network.connections.encryption.enabled == true && "
        "'requireMsgr2' in variables.obj.spec.network.connections && "
        "variables.obj.spec.network.connections.requireMsgr2 == true && "
        "(!('dashboard' in variables.obj.spec) || !('enabled' in variables.obj.spec.dashboard) || "
        "variables.obj.spec.dashboard.enabled == false) && "
        "'storage' in variables.obj.spec && "
        "(!('useAllNodes' in variables.obj.spec.storage) || variables.obj.spec.storage.useAllNodes == false) && "
        "(!('useAllDevices' in variables.obj.spec.storage) || variables.obj.spec.storage.useAllDevices == false) && "
        "(!('deviceFilter' in variables.obj.spec.storage) || variables.obj.spec.storage.deviceFilter == '') && "
        "(!('devicePathFilter' in variables.obj.spec.storage) || variables.obj.spec.storage.devicePathFilter == '') && "
        "'config' in variables.obj.spec.storage && size(variables.obj.spec.storage.config) == 1 && "
        "'encryptedDevice' in variables.obj.spec.storage.config && "
        "variables.obj.spec.storage.config['encryptedDevice'] == 'true' && "
        "'nodes' in variables.obj.spec.storage && size(variables.obj.spec.storage.nodes) == 3 && "
        "variables.obj.spec.storage.nodes.all(n, 'devices' in n && size(n.devices) == 1 && "
        "(!('config' in n) || n.config == null || size(n.config) == 0) && "
        "n.devices.all(d, !('config' in d) || d.config == null || size(d.config) == 0) && "
        "(!('useAllDevices' in n) || n.useAllDevices == false) && "
        "(!('deviceFilter' in n) || n.deviceFilter == '') && "
        "(!('devicePathFilter' in n) || n.devicePathFilter == '')) && "
        "(!('cleanupPolicy' in variables.obj.spec) || !('confirmation' in variables.obj.spec.cleanupPolicy) || "
        "variables.obj.spec.cleanupPolicy.confirmation == '')"
        ")"
    )


def _storage_secondary_input_validations(ns_lit: str) -> list[JsonObject]:
    """Build CEL validation rules for block pools, object stores, users, and StorageClasses."""
    block_pool_expr = (
        "request.operation == 'DELETE' || request.resource.resource != 'cephblockpools' || ("
        f"request.namespace == {ns_lit} && "
        "'spec' in variables.obj && 'failureDomain' in variables.obj.spec && "
        "variables.obj.spec.failureDomain == 'host' && "
        "'replicated' in variables.obj.spec && 'size' in variables.obj.spec.replicated && "
        "variables.obj.spec.replicated.size == 3 && "
        "'requireSafeReplicaSize' in variables.obj.spec.replicated && "
        "variables.obj.spec.replicated.requireSafeReplicaSize == true && "
        "'parameters' in variables.obj.spec && 'min_size' in variables.obj.spec.parameters && "
        "variables.obj.spec.parameters['min_size'] == '2'"
        ")"
    )
    object_store_expr = (
        "request.operation == 'DELETE' || request.resource.resource != 'cephobjectstores' || ("
        f"request.namespace == {ns_lit} && "
        "'spec' in variables.obj && 'preservePoolsOnDelete' in variables.obj.spec && "
        "variables.obj.spec.preservePoolsOnDelete == true && "
        "'metadataPool' in variables.obj.spec && 'failureDomain' in variables.obj.spec.metadataPool && "
        "variables.obj.spec.metadataPool.failureDomain == 'host' && "
        "'replicated' in variables.obj.spec.metadataPool && 'size' in variables.obj.spec.metadataPool.replicated && "
        "variables.obj.spec.metadataPool.replicated.size == 3 && "
        "'dataPool' in variables.obj.spec && 'failureDomain' in variables.obj.spec.dataPool && "
        "variables.obj.spec.dataPool.failureDomain == 'host' && "
        "'replicated' in variables.obj.spec.dataPool && 'size' in variables.obj.spec.dataPool.replicated && "
        "variables.obj.spec.dataPool.replicated.size == 3 && "
        "'gateway' in variables.obj.spec && "
        "(!('port' in variables.obj.spec.gateway) || variables.obj.spec.gateway.port == 0) && "
        "'securePort' in variables.obj.spec.gateway && variables.obj.spec.gateway.securePort > 0 && "
        "'sslCertificateRef' in variables.obj.spec.gateway && "
        "size(variables.obj.spec.gateway.sslCertificateRef) > 0 && "
        "'caBundleRef' in variables.obj.spec.gateway && size(variables.obj.spec.gateway.caBundleRef) > 0"
        ")"
    )
    object_user_expr = (
        "request.operation == 'DELETE' || request.resource.resource != 'cephobjectstoreusers' || ("
        f"request.namespace == {ns_lit} && "
        "'spec' in variables.obj && "
        "(!('capabilities' in variables.obj.spec) || variables.obj.spec.capabilities == null || "
        "size(variables.obj.spec.capabilities) == 0) && "
        "'quotas' in variables.obj.spec && 'maxBuckets' in variables.obj.spec.quotas && "
        "variables.obj.spec.quotas.maxBuckets == 1"
        ")"
    )
    storage_class_expr = (
        "request.operation == 'DELETE' || request.resource.resource != 'storageclasses' || ("
        "!(variables.obj.provisioner in ['rook-ceph.rbd.csi.ceph.com', 'rook-ceph.ceph.rook.io/bucket']) || ("
        "'reclaimPolicy' in variables.obj && variables.obj.reclaimPolicy == 'Retain' && "
        "(variables.obj.provisioner != 'rook-ceph.rbd.csi.ceph.com' || ("
        "'parameters' in variables.obj && 'mapOptions' in variables.obj.parameters && "
        "variables.obj.parameters['mapOptions'].contains('ms_mode=secure')))"
        "))"
    )
    return [
        {
            "expression": block_pool_expr,
            "message": "CephBlockPool requires three host-separated replicas and min_size 2.",
            "reason": "Forbidden",
        },
        {
            "expression": object_store_expr,
            "message": "CephObjectStore requires three host-separated replicas, pool retention, and HTTPS.",
            "reason": "Forbidden",
        },
        {
            "expression": object_user_expr,
            "message": "CephObjectStoreUser denies admin capabilities and bounds bucket creation to one.",
            "reason": "Forbidden",
        },
        {
            "expression": storage_class_expr,
            "message": "Rook StorageClasses require Retain reclaimPolicy and secure msgr2 RBD mapping.",
            "reason": "Forbidden",
        },
    ]


def storage_input_policy(ceph_image: str) -> tuple[JsonObject, JsonObject]:
    """Constrain Ceph CRs and Rook StorageClasses so CR edits cannot trigger unreviewed host effects."""
    if _IMAGE.fullmatch(ceph_image) is None:
        raise DeploymentInputError("storage input policy requires an exact digest-pinned Ceph image")
    ns_lit = json.dumps(STORAGE_NAMESPACE)
    img_lit = json.dumps(ceph_image)
    operator_sa = f"system:serviceaccount:{STORAGE_NAMESPACE}:rook-ceph-system"
    caller_expr = (
        "('system:masters' in request.userInfo.groups || ("
        "request.operation == 'UPDATE' && "
        "request.resource.group == 'ceph.rook.io' && "
        f"request.userInfo.username == {json.dumps(operator_sa)} && "
        "oldObject != null && 'spec' in variables.obj && 'spec' in dyn(oldObject) && "
        "variables.obj.spec == dyn(oldObject).spec"
        "))"
    )
    policy = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicy",
        "metadata": {"name": STORAGE_INPUT_POLICY_NAME},
        "spec": {
            "failurePolicy": "Fail",
            "matchConstraints": {
                "resourceRules": [
                    {
                        "apiGroups": ["ceph.rook.io"],
                        "apiVersions": ["v1"],
                        "operations": ["CREATE", "UPDATE", "DELETE"],
                        "resources": [
                            "cephclusters",
                            "cephblockpools",
                            "cephobjectstores",
                            "cephobjectstoreusers",
                        ],
                    },
                    {
                        "apiGroups": ["storage.k8s.io"],
                        "apiVersions": ["v1"],
                        "operations": ["CREATE", "UPDATE", "DELETE"],
                        "resources": ["storageclasses"],
                    },
                ],
            },
            "variables": [{"name": "obj", "expression": "dyn(request.operation == 'DELETE' ? oldObject : object)"}],
            "validations": [
                {
                    "expression": caller_expr,
                    "message": "Only admitted storage administration callers may mutate Ceph resources.",
                    "reason": "Forbidden",
                },
                {
                    "expression": _storage_cluster_input_expr(ns_lit, img_lit),
                    "message": "CephCluster requires pinned image, explicit disks, encryption, and msgr2.",
                    "reason": "Forbidden",
                },
                *_storage_secondary_input_validations(ns_lit),
            ],
        },
    }
    binding = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": {"name": STORAGE_INPUT_POLICY_NAME},
        "spec": {"policyName": STORAGE_INPUT_POLICY_NAME, "validationActions": ["Deny"]},
    }
    return policy, binding
