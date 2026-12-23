"""Exact release-derived Pod admission for dedicated system components."""

from __future__ import annotations

import json
import re

from gcp_inputs import DeploymentInputError
from onprem_types import JsonObject

# Only these reviewed duties may enter a less restrictive system namespace.
# P03 must add and verify its own Rook/CSI contracts rather than reuse this list.
DUTIES = {
    "cilium": ("kube-system", "cilium", "daemon-set-controller"),
    "cilium-operator": ("kube-system", "cilium-operator", "replicaset-controller"),
    "coredns": ("kube-system", "coredns", "replicaset-controller"),
    "coredns-autoscaler": ("kube-system", "rke2-coredns-rke2-coredns-autoscaler", "replicaset-controller"),
    "helm-cilium": ("kube-system", "helm-rke2-cilium", "job-controller"),
    "helm-coredns": ("kube-system", "helm-rke2-coredns", "job-controller"),
    "kube-vip": ("bigrae-system", "kube-vip", "daemon-set-controller"),
}
# Kubernetes rejects a CEL expression longer than this many code points.
CEL_EXPRESSION_LIMIT = 100_000
_IMAGE = re.compile(r"[a-z0-9][a-z0-9.:-]*/[a-zA-Z0-9_./-]+(?::[a-zA-Z0-9_.-]+)?@sha256:[0-9a-f]{64}")


def release_image(origin: str, digest: str, title: str) -> str:
    """Resolve one release component to its exact digest-pinned OCI image reference."""
    if not origin.startswith("oci://"):
        raise DeploymentInputError(f"{title} requires an exact OCI image origin")
    image = origin.removeprefix("oci://") + "@" + digest
    if _IMAGE.fullmatch(image) is None:
        raise DeploymentInputError(f"{title} image reference must include an exact sha256 digest")
    return image


def cel_literal(value: object) -> str:
    """Keep heterogeneous Kubernetes objects dynamic in CEL map literals.

    Sorted keys make the text independent of mapping order, so a retained contract
    reloaded from custody renders the same policy as the in-memory original.
    """
    if value == "__KUBE_API_ACCESS__":
        text = "variables.apiTokenName"
    elif isinstance(value, dict):
        text = "{" + ",".join(json.dumps(key) + ":dyn(" + cel_literal(value[key]) + ")" for key in sorted(value)) + "}"
    elif isinstance(value, list):
        text = "[" + ",".join("dyn(" + cel_literal(item) + ")" for item in value) + "]"
    else:
        text = json.dumps(value, ensure_ascii=True)
    return text


def _reviewed_identity(profile: JsonObject) -> bool:
    """Require the duty's namespace, controller, and service account, and no ephemeral containers."""
    namespace, account, controller = DUTIES[profile["component"]]
    spec = profile["spec"]
    return (
        profile["namespace"] == namespace
        and profile["controller"] == controller
        and isinstance(spec, dict)
        and spec.get("serviceAccountName") == account
        and (profile["component"] != "kube-vip" or spec.get("automountServiceAccountToken") is False)
        and not spec.get("ephemeralContainers")
    )


def _pinned_containers(spec: JsonObject) -> bool:
    """Require at least one container, and an exact image digest for every container."""
    containers = [*spec.get("containers", []), *spec.get("initContainers", [])]
    return bool(spec.get("containers")) and all(
        isinstance(item, dict) and _IMAGE.fullmatch(item.get("image", "")) is not None for item in containers
    )


def _validate_profile(profile: JsonObject) -> None:
    """Refuse a contract outside the reviewed duties, identities, image pins, or size bound."""
    if set(profile) != {"component", "namespace", "controller", "spec"} or profile.get("component") not in DUTIES:
        raise DeploymentInputError("foundation contract contains an unreviewed system duty")
    if not _reviewed_identity(profile):
        raise DeploymentInputError("foundation system identity or token projection is not reviewed")
    if not _pinned_containers(profile["spec"]):
        raise DeploymentInputError("every foundation system container must use an exact image digest")
    if len(json.dumps(profile)) > 65536:
        raise DeploymentInputError("foundation system contract exceeds its bound")


def system_pod_policy(profiles: list[JsonObject]) -> tuple[JsonObject, JsonObject]:
    """Expect canonical, API-defaulted specs rendered from verified release inputs.

    These profiles are not captured from a workload submitted by an API caller.
    Full PodSpec equality covers auxiliary execution, mounts, capabilities and
    future Kubernetes fields without maintaining a partial security allowlist.
    Each contract is one lazily evaluated variable, because the complete set
    exceeds the Kubernetes size limit for a single CEL expression.
    """
    if not profiles or len(profiles) > 64:
        raise DeploymentInputError("foundation requires a bounded nonempty set of reviewed system contracts")
    contracts = []
    for index, profile in enumerate(profiles):
        _validate_profile(profile)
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
            raise DeploymentInputError("a foundation system contract exceeds the admission expression limit")
        contracts.append({"name": f"contract{index}", "expression": term})
    name = "dedicated-foundation-system-pods"
    policy = {
        "apiVersion": "admissionregistration.k8s.io/v1",
        "kind": "ValidatingAdmissionPolicy",
        "metadata": {"name": name},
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
                    "name": "foundation-namespaces",
                    "expression": "request.namespace in ['kube-system', 'bigrae-system']",
                },
                {
                    # A kubelet mirror Pod records a host-checked static Pod and runs nothing.
                    # NodeRestriction limits a node to mirror Pods bound to itself.
                    "name": "not-node-mirror-record",
                    "expression": (
                        "!(request.userInfo.username.startsWith('system:node:') && "
                        "has(object.metadata.annotations) && "
                        "'kubernetes.io/config.mirror' in object.metadata.annotations)"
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
                    "message": "System Pods require their exact release specification and controller identity.",
                    "reason": "Forbidden",
                }
            ],
        },
    }
    binding = {
        "apiVersion": "admissionregistration.k8s.io/v1",
        "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": {"name": name},
        "spec": {"policyName": name, "validationActions": ["Deny"]},
    }
    return policy, binding
