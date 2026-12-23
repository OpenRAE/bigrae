"""Closed-bootstrap Rook/Ceph installation, release-derived contract canonicalization, and Deny admission."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path

import yaml
from installation.onprem_release import OnpremReleaseManifest
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError, write_private_file
from gcp_process import ProcessRunner, isolated_env, minimal_env
from onprem_access import HostAccess
from onprem_kube import (
    APPLICATION_NAMESPACES,
    CANONICAL_NAMESPACE,
    ROLLOUT_TIMEOUT,
    _canonical_object_spec,
    apply,
    canonical_profile,
    daemonset_spec,
    default_deny,
    namespace,
)
from onprem_probes import restricted_pod
from onprem_storage_artifacts import TEMPLATE_PARAMETER_PATTERNS, render_template_spec
from onprem_storage_custody import StorageContractCustody
from onprem_storage_manifests import (
    rgw_tls_secrets,
    rook_operator_values,
    storage_cr_objects,
    storage_network_policies,
)
from onprem_storage_policy import (
    STORAGE_DUTIES,
    STORAGE_INPUT_POLICY_NAME,
    STORAGE_POD_POLICY_NAME,
    TRANSIENT_BOOTSTRAP_DUTIES,
    storage_input_policy,
    storage_pod_policy,
    validate_storage_profile,
)
from onprem_storage_tls import OBJECT_STORE_NAME, STORAGE_NAMESPACE
from onprem_types import JsonObject

_CR_MUTATION_VERBS = frozenset({"create", "update", "patch", "delete", "deletecollection", "*"})
_OPERATOR_RBAC_NAMES = frozenset({"rook-ceph-global", "rook-ceph-system", "rook-ceph-cluster-mgmt"})
_OPERATOR_CEPH_VERBS = ("get", "list", "watch", "update", "patch")
_READ_ONLY_VERBS = ("get", "list", "watch")
_SUBRESOURCE_VERBS = ("get", "list", "watch", "update")
_CEPH_GROUP = "ceph.rook.io"
_STORAGE_GROUP = "storage.k8s.io"
_HOSTNAME_LABEL = "kubernetes.io/hostname"
_SERVER_SIDE_MANAGER_ARG = "--field-manager=bigrae-storage"
_CSI_STORAGE_RESOURCES = (
    "csidrivers",
    "csinodes",
    "csistoragecapacities",
    "volumeattachments",
    "volumeattachments/status",
)


def _filter_allowed_verbs(verbs: list[object], allowed: tuple[str, ...]) -> list[object]:
    """Expand wildcard verbs to allowed or keep only verbs present in allowed."""
    return list(allowed) if "*" in verbs else [v for v in verbs if v in allowed]


def _filter_non_mutating_verbs(verbs: list[object]) -> list[object]:
    """Expand wildcard verbs to read-only verbs or strip all CR mutation verbs."""
    return list(_READ_ONLY_VERBS) if "*" in verbs else [v for v in verbs if v not in _CR_MUTATION_VERBS]


def _sanitize_operator_ceph_rule(rule: JsonObject, resources: list[object], verbs: list[object]) -> list[JsonObject]:
    """Restrict operator ceph.rook.io rules to get/list/watch/update/patch without create or delete."""
    op_verbs = _filter_allowed_verbs(verbs, _OPERATOR_CEPH_VERBS)
    if resources and op_verbs:
        return [{**rule, "apiGroups": [_CEPH_GROUP], "resources": list(resources), "verbs": op_verbs}]
    return []


def _sanitize_ceph_rbac_rule(
    rule: JsonObject, resources: list[object], verbs: list[object], *, is_operator: bool
) -> list[JsonObject]:
    """Restrict ceph.rook.io RBAC rules to non-destructive operator or read/subresource verbs."""
    if is_operator:
        return _sanitize_operator_ceph_rule(rule, resources, verbs)
    out: list[JsonObject] = []
    primary_res = [r for r in resources if isinstance(r, str) and "/" not in r]
    sub_res = [r for r in resources if isinstance(r, str) and "/" in r]
    read_verbs = _filter_non_mutating_verbs(verbs)
    if primary_res and read_verbs:
        out.append({**rule, "apiGroups": [_CEPH_GROUP], "resources": primary_res, "verbs": read_verbs})
    sub_verbs = _filter_allowed_verbs(verbs, _SUBRESOURCE_VERBS) if sub_res else []
    if sub_verbs:
        out.append({**rule, "apiGroups": [_CEPH_GROUP], "resources": sub_res, "verbs": sub_verbs})
    return out


def _expand_non_storageclass_resources(resources: list[object]) -> list[str]:
    """Collect explicit non-StorageClass storage.k8s.io resources, expanding wildcards to CSI resources."""
    other_res = [r for r in resources if isinstance(r, str) and r not in {"storageclasses", "*"}]
    if "*" in resources:
        for csi_res in _CSI_STORAGE_RESOURCES:
            if csi_res not in other_res:
                other_res.append(csi_res)
    return other_res


def _sanitize_storage_rbac_rule(rule: JsonObject, resources: list[object], verbs: list[object]) -> list[JsonObject]:
    """Strip StorageClass create/update/patch/delete verbs while keeping CSI driver resource verbs."""
    out: list[JsonObject] = []
    other_res = _expand_non_storageclass_resources(resources)
    if other_res and verbs:
        out.append({**rule, "apiGroups": [_STORAGE_GROUP], "resources": other_res, "verbs": list(verbs)})
    has_sc = "storageclasses" in resources or "*" in resources
    sc_verbs = _filter_non_mutating_verbs(verbs) if has_sc else []
    if sc_verbs:
        out.append({**rule, "apiGroups": [_STORAGE_GROUP], "resources": ["storageclasses"], "verbs": sc_verbs})
    return out


def _partition_rbac_groups(groups: list[object]) -> tuple[bool, bool, list[object]]:
    """Split RBAC apiGroups into ceph.rook.io, storage.k8s.io, and remaining groups using exact equality."""
    has_ceph = False
    has_storage = False
    others: list[object] = []
    for group in groups:
        if group == _CEPH_GROUP:
            has_ceph = True
        elif group == _STORAGE_GROUP:
            has_storage = True
        else:
            others.append(group)
    return has_ceph, has_storage, others


def _sanitize_single_rbac_rule(rule: JsonObject, *, is_operator: bool) -> list[JsonObject]:
    """Sanitize one Role/ClusterRole rule across ceph.rook.io and storage.k8s.io apiGroups."""
    groups = rule.get("apiGroups")
    resources = rule.get("resources")
    verbs = rule.get("verbs")
    if not isinstance(groups, list) or not isinstance(resources, list) or not isinstance(verbs, list):
        return [rule]
    if any(group == "*" for group in groups):
        raise DeploymentInputError("Rook chart RBAC contains an unreviewed wildcard apiGroup")
    has_ceph, has_storage, other_groups = _partition_rbac_groups(groups)
    if not has_ceph and not has_storage:
        return [rule]
    cleaned: list[JsonObject] = []
    if other_groups:
        cleaned.append({**rule, "apiGroups": other_groups})
    if has_ceph:
        cleaned.extend(_sanitize_ceph_rbac_rule(rule, resources, verbs, is_operator=is_operator))
    if has_storage:
        cleaned.extend(_sanitize_storage_rbac_rule(rule, resources, verbs))
    return cleaned


def _sanitize_rook_rbac(doc: JsonObject) -> JsonObject:
    """Strip destructive Ceph CR and StorageClass verbs across all chart Roles and ClusterRoles."""
    if doc.get("kind") not in {"Role", "ClusterRole"}:
        return doc
    rules = doc.get("rules")
    if not isinstance(rules, list):
        return doc
    is_operator = str(doc.get("metadata", {}).get("name", "")) in _OPERATOR_RBAC_NAMES
    cleaned = [item for rule in rules for item in _sanitize_single_rbac_rule(rule, is_operator=is_operator)]
    return {**doc, "rules": cleaned}


_WORKLOAD_KINDS = frozenset({"Deployment", "DaemonSet", "StatefulSet", "Job", "CronJob", "Pod"})
_NAMESPACED_SUPPORT_KINDS = frozenset({"ServiceAccount", "Role", "RoleBinding", "ConfigMap", "Secret", "Service"})


def _partition_rendered_chart_docs(
    docs: list[JsonObject],
) -> tuple[list[JsonObject], list[JsonObject], list[JsonObject]]:
    """Classify Helm-rendered manifests into CRDs, sanitized support objects, and workload controllers."""
    crds: list[JsonObject] = []
    support: list[JsonObject] = []
    workloads: list[JsonObject] = []
    for doc in docs:
        doc.setdefault("metadata", {})
        kind = doc["kind"]
        if kind == "CustomResourceDefinition":
            crds.append(doc)
        elif kind in _WORKLOAD_KINDS:
            workloads.append(doc)
        else:
            if kind in _NAMESPACED_SUPPORT_KINDS:
                doc["metadata"].setdefault("namespace", STORAGE_NAMESPACE)
            support.append(_sanitize_rook_rbac(doc))
    return crds, support, workloads


def render_rook_operator_chart(
    chart_dir: Path, workdir: Path, configuration: JsonObject, runner: ProcessRunner
) -> tuple[list[JsonObject], list[JsonObject], JsonObject]:
    """Render CRDs, RBAC/Config objects, and the single rook-ceph-operator Deployment via Helm."""
    values = rook_operator_values(configuration)
    values_file = write_private_file(workdir / "rook-values.yaml", yaml.safe_dump(values))
    rendered = runner.run(
        [
            "helm",
            "template",
            "rook-ceph",
            str(chart_dir),
            "--namespace",
            STORAGE_NAMESPACE,
            "--include-crds",
            "--values",
            str(values_file),
        ],
        env=isolated_env(runner.base_env, minimal_env(runner.base_env)),
        sensitive=True,
        timeout=120,
    ).stdout
    try:
        docs = [doc for doc in yaml.safe_load_all(rendered) if isinstance(doc, dict) and doc.get("kind")]
    except yaml.YAMLError:
        raise DeploymentInputError("rendered Rook operator chart output is malformed YAML") from None

    crds, support, workloads = _partition_rendered_chart_docs(docs)
    is_single_operator = (
        len(workloads) == 1
        and workloads[0]["kind"] == "Deployment"
        and workloads[0]["metadata"].get("name") == "rook-ceph-operator"
    )
    if not crds or not is_single_operator:
        raise DeploymentInputError("Rook operator chart must render CRDs and only the rook-ceph-operator Deployment")
    return crds, support, workloads[0]


_EXACT_WORKLOAD_DUTIES: tuple[tuple[str, set[str], str, str], ...] = (
    ("Job", {"rook-ceph-cmd-reporter"}, "", "rook-ceph-detect-version"),
    ("Deployment", {"rook-ceph-mgr"}, "rook-ceph-mgr-", "rook-ceph-mgr"),
    ("Job", {"rook-ceph-osd"}, "rook-ceph-osd-prepare-", "rook-ceph-osd-prepare"),
    ("Deployment", {"rook-ceph-osd"}, "rook-ceph-osd-", "rook-ceph-osd"),
    ("Deployment", {"rook-ceph-rgw"}, "rook-ceph-rgw-", "rook-ceph-rgw"),
)


def _classify_csi_workload(kind: str, sa: str, name: str) -> str | None:
    """Match Rook RBD CSI DaemonSet or provisioner Deployment duties."""
    if kind == "DaemonSet" and (sa == "rook-csi-rbd-plugin-sa" or "rbdplugin" in name):
        return "csi-rbdplugin"
    if kind == "Deployment" and (sa == "rook-csi-rbd-provisioner-sa" or "rbdplugin-provisioner" in name):
        return "csi-rbdplugin-provisioner"
    return None


def _classify_mon_or_operator_workload(kind: str, sa: str, name: str) -> str | None:
    """Match Rook operator, monitor canary, or steady monitor Deployment duties."""
    matched: str | None = None
    if kind == "Deployment":
        if sa == "rook-ceph-system" and name == "rook-ceph-operator":
            matched = "rook-operator"
        elif sa in {"rook-ceph-default", "default"} and name.startswith("rook-ceph-mon-"):
            matched = "rook-ceph-mon-canary" if name.endswith("-canary") else "rook-ceph-mon"
    return matched


def _classify_exact_duty_workload(kind: str, sa: str, name: str) -> str | None:
    """Match detect-version, mgr, osd-prepare, osd, or rgw workloads from _EXACT_WORKLOAD_DUTIES."""
    for req_kind, req_sas, prefix, duty in _EXACT_WORKLOAD_DUTIES:
        if kind == req_kind and sa in req_sas and name.startswith(prefix):
            return duty
    return None


def _classify_rook_workload(item: JsonObject) -> str:
    """Map one rook-ceph workload object to its exact reviewed STORAGE_DUTIES identifier."""
    kind = str(item.get("kind", ""))
    name = str(item.get("metadata", {}).get("name", ""))
    spec = item.get("spec", {}).get("template", {}).get("spec", {})
    sa = str(spec.get("serviceAccountName", "default"))
    matched = (
        _classify_mon_or_operator_workload(kind, sa, name)
        or _classify_csi_workload(kind, sa, name)
        or _classify_exact_duty_workload(kind, sa, name)
    )
    if matched is None:
        raise DeploymentInputError("rook-ceph contains an unreviewed storage workload")
    return matched


def _require_trusted_workload_owner(doc: JsonObject, trusted_uids: set[str]) -> None:
    """Refuse any workload object lacking an ownerReference in trusted_uids."""
    owners = doc.get("metadata", {}).get("ownerReferences", [])
    if not any(isinstance(owner, dict) and owner.get("uid") in trusted_uids for owner in owners):
        raise DeploymentInputError("a storage workload lacks verified operator or Ceph CR ownership")


def _verify_workload_owner_and_images(
    item: JsonObject, duty: str, trusted_uids: set[str], configuration: JsonObject
) -> list[JsonObject]:
    """Require valid ownerReferences and admitted release images, then build raw Pod profiles."""
    if duty != "rook-operator":
        _require_trusted_workload_owner(item, trusted_uids)
    namespace_name, expected_sa, controller = STORAGE_DUTIES[duty]
    template_spec = copy.deepcopy(item["spec"]["template"]["spec"])
    template_spec.setdefault("serviceAccountName", "default")
    if template_spec["serviceAccountName"] != expected_sa:
        raise DeploymentInputError("a storage workload service account differs from its reviewed duty")
    containers = [*template_spec.get("containers", []), *template_spec.get("initContainers", [])]
    allowed_images = set(configuration["images"][duty])
    if not containers or any(c.get("image") not in allowed_images for c in containers):
        raise DeploymentInputError("a storage workload selects an image outside its admitted release duty")
    return [{"component": duty, "namespace": namespace_name, "controller": controller, "spec": template_spec}]


def _storage_canonical_variants(
    access: HostAccess, profiles: list[JsonObject], settings: OnpremSettings
) -> list[JsonObject]:
    """Canonicalize each profile unassigned and for only the host(s) its selector/affinity permits."""
    declared_hosts = [host.name for host in settings.inventory.platform_hosts]
    result: list[JsonObject] = []
    for profile in profiles:
        canonical = canonical_profile(access, profile)
        result.append(canonical)
        spec = canonical["spec"]
        if "nodeName" in spec:
            continue
        pinned_host = spec.get("nodeSelector", {}).get(_HOSTNAME_LABEL)
        if isinstance(pinned_host, str) and pinned_host in declared_hosts:
            nodes = [pinned_host]
        elif profile["controller"] == "daemon-set-controller":
            nodes = spec["affinity"]["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][
                "nodeSelectorTerms"
            ][0]["matchFields"][0]["values"]
        else:
            nodes = declared_hosts
        for node in nodes:
            assigned = copy.deepcopy(canonical)
            assigned["spec"]["nodeName"] = node
            result.append(assigned)
    return result


def _raw_profiles_for_item(
    item: JsonObject, duty: str, settings: OnpremSettings, trusted_uids: set[str], configuration: JsonObject
) -> list[JsonObject]:
    """Expand one live workload object into per-node DaemonSet or single controller raw profiles."""
    base = _verify_workload_owner_and_images(item, duty, trusted_uids, configuration)[0]
    if item["kind"] == "DaemonSet":
        return [{**base, "spec": daemonset_spec(base["spec"], host.name)} for host in settings.inventory.platform_hosts]
    return [base]


def _render_release_duty_profiles(
    duty: str,
    configuration: JsonObject,
    parameter_sets: list[dict[str, str]],
) -> list[JsonObject]:
    """Instantiate release-signed PodSpec templates for one storage duty without reading live PodSpecs."""
    namespace_name, expected_sa, controller = STORAGE_DUTIES[duty]
    allowed_images = set(configuration["images"][duty])
    templates: list[JsonObject] = configuration["workload_templates"][duty]
    raw_profiles: list[JsonObject] = []
    for params in parameter_sets:
        for template in templates:
            spec = render_template_spec(template, params)
            spec.setdefault("serviceAccountName", "default")
            if spec["serviceAccountName"] != expected_sa:
                raise DeploymentInputError("a storage workload service account differs from its reviewed duty")
            containers = [*spec.get("containers", []), *spec.get("initContainers", [])]
            if not containers or any(c.get("image") not in allowed_images for c in containers):
                raise DeploymentInputError("a storage workload selects an image outside its admitted release duty")
            if duty == "csi-rbdplugin":
                spec = daemonset_spec(spec, params["HOST_NAME"])
            profile: JsonObject = {
                "component": duty,
                "namespace": namespace_name,
                "controller": controller,
                "spec": spec,
            }
            validate_storage_profile(profile)
            raw_profiles.append(profile)
    return raw_profiles


def _pre_operator_contracts(
    access: HostAccess,
    settings: OnpremSettings,
    configuration: JsonObject,
    operator_deploy: JsonObject,
) -> dict[str, list[JsonObject]]:
    """Derive and canonicalize all static pre-cluster contracts before rook-ceph-operator starts."""
    hosts = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
    op_raw = _raw_profiles_for_item(operator_deploy, "rook-operator", settings, set(), configuration)
    contracts: dict[str, list[JsonObject]] = {
        "rook-operator": _dedupe_profiles(_storage_canonical_variants(access, op_raw, settings)),
        "rook-ceph-detect-version": _dedupe_profiles(
            _storage_canonical_variants(
                access, _render_release_duty_profiles("rook-ceph-detect-version", configuration, [{}]), settings
            )
        ),
        "csi-rbdplugin": _dedupe_profiles(
            _storage_canonical_variants(
                access,
                _render_release_duty_profiles(
                    "csi-rbdplugin", configuration, [{"HOST_NAME": host.name} for host in hosts]
                ),
                settings,
            )
        ),
        "csi-rbdplugin-provisioner": _dedupe_profiles(
            _storage_canonical_variants(
                access, _render_release_duty_profiles("csi-rbdplugin-provisioner", configuration, [{}]), settings
            )
        ),
        "rook-ceph-mon-canary": _dedupe_profiles(
            _storage_canonical_variants(
                access,
                _render_release_duty_profiles(
                    "rook-ceph-mon-canary", configuration, [{"MON_ID": mon_id} for mon_id in ("a", "b", "c")]
                ),
                settings,
            )
        ),
    }
    return contracts


def _publish_storage_policies(
    access: HostAccess,
    profiles: list[JsonObject],
    *,
    ceph_image: str,
    installation_id: str,
    contract_digest: str | None,
) -> None:
    """Publish fail-closed Deny storage CR-input and system-Pod ValidatingAdmissionPolicies."""
    input_pol, input_bind = storage_input_policy(ceph_image)
    pod_pol, pod_bind = storage_pod_policy(profiles)
    annotations = {"bigrae.io/installation": installation_id}
    if contract_digest is not None:
        annotations["bigrae.io/storage-contract"] = contract_digest
    for item in (input_pol, input_bind, pod_pol, pod_bind):
        item["metadata"]["annotations"] = dict(annotations)
    access.kubectl(
        "apply",
        "--server-side",
        "--force-conflicts",
        _SERVER_SIDE_MANAGER_ARG,
        "-f",
        "-",
        input_text=json.dumps(
            {"apiVersion": "v1", "kind": "List", "items": [input_pol, input_bind, pod_pol, pod_bind]}
        ),
    )


def _wait_for_storage_policies_enforced(access: HostAccess, ceph_image: str) -> None:
    """Verify Deny enforcement is active on rook-ceph Pods and CRs before starting Rook."""
    probe_pod = restricted_pod("storage-denial-probe", STORAGE_NAMESPACE, ceph_image)
    probe_cr = {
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
    for _ in range(30):
        pod_res = access.kubectl("create", "--dry-run=server", "-f", "-", input_text=json.dumps(probe_pod), check=False)
        cr_res = access.kubectl("create", "--dry-run=server", "-f", "-", input_text=json.dumps(probe_cr), check=False)
        if (
            pod_res.returncode != 0
            and STORAGE_POD_POLICY_NAME in pod_res.stderr
            and cr_res.returncode != 0
            and STORAGE_INPUT_POLICY_NAME in cr_res.stderr
        ):
            return
        time.sleep(0.5)
    raise DeploymentInputError("storage Deny admission policies did not activate before Rook startup")


def _expected_installed_policy_object(
    previous: JsonObject,
    ceph_image: str,
    kind: str,
    name: str,
) -> JsonObject:
    """Reconstruct the expected ValidatingAdmissionPolicy or Binding object from retained custody."""
    if name == STORAGE_POD_POLICY_NAME:
        expected_profiles = _dedupe_profiles(
            [
                profile
                for key in sorted(previous["components"])
                if not previous["complete"] or key not in TRANSIENT_BOOTSTRAP_DUTIES
                for profile in previous["components"][key]
            ]
        )
        pair = storage_pod_policy(expected_profiles)
    else:
        pair = storage_input_policy(ceph_image)
    return pair[0 if kind == "ValidatingAdmissionPolicy" else 1]


def _verify_predecessor_components(
    previous: JsonObject,
    custody: StorageContractCustody,
    installed_digest: object,
    expected_digest: object,
) -> None:
    """Require previous components to be a non-empty subset of current custody and match completed digest."""
    is_subset = all(
        all(item in custody.value["components"].get(key, []) for item in value)
        for key, value in previous["components"].items()
    )
    if not is_subset:
        raise DeploymentInputError("installed storage admission is not a retained storage predecessor")
    if not previous["components"]:
        raise DeploymentInputError("installed storage admission references an empty contract set")
    if previous["complete"] and installed_digest != expected_digest:
        same_rebound_components = (
            previous["binding"] != custody.state.value["binding"]
            and previous["components"] == custody.value["components"]
        )
        if not same_rebound_components:
            raise DeploymentInputError("installed storage admission contract digest does not match custody")


def _verify_existing_storage_policy_predecessor(
    access: HostAccess, custody: StorageContractCustody, ceph_image: str
) -> None:
    """Validate installed storage admission against its retained predecessor or completed contract."""
    expected_digest = custody.storage.value["storage_contracts_sha256"]
    targets = (
        ("ValidatingAdmissionPolicy", STORAGE_POD_POLICY_NAME),
        ("ValidatingAdmissionPolicyBinding", STORAGE_POD_POLICY_NAME),
        ("ValidatingAdmissionPolicy", STORAGE_INPUT_POLICY_NAME),
        ("ValidatingAdmissionPolicyBinding", STORAGE_INPUT_POLICY_NAME),
    )
    for kind, name in targets:
        found = access.kubectl("get", kind, name, "-o", "json", check=False)
        if found.returncode != 0:
            if "NotFound" not in found.stderr:
                raise DeploymentInputError("storage admission policy readback failed")
            continue
        existing = json.loads(found.stdout)
        ann = existing.get("metadata", {}).get("annotations", {})
        if ann.get("bigrae.io/installation") != custody.state.installation_id:
            raise DeploymentInputError("installed storage admission belongs to another installation")
        installed_digest = ann.get("bigrae.io/storage-contract")
        previous = custody.read(installed_digest, allow_retained_predecessor=True)  # type: ignore[arg-type]
        _verify_predecessor_components(previous, custody, installed_digest, expected_digest)
        expected_obj = _expected_installed_policy_object(previous, ceph_image, kind, name)
        if existing["spec"] != _canonical_object_spec(access, expected_obj):
            raise DeploymentInputError("installed storage admission policy drifted from retained contracts")


def _dedupe_profiles(profiles: list[JsonObject]) -> list[JsonObject]:
    """Validate and deduplicate storage Pod profiles while preserving deterministic order."""
    seen: set[str] = set()
    unique: list[JsonObject] = []
    for item in profiles:
        validate_storage_profile(item)
        key = json.dumps(item, sort_keys=True)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _cluster_workloads(access: HostAccess) -> list[JsonObject]:
    """Fetch all Deployments, DaemonSets, and Jobs currently present in rook-ceph."""
    items: list[JsonObject] = []
    for kind in ("deployments", "daemonsets", "jobs"):
        payload = json.loads(access.kubectl("get", kind, "-n", STORAGE_NAMESPACE, "-o", "json").stdout)
        items.extend(payload.get("items", []))
    return items


def _ready_deployment_bucket(item: JsonObject) -> str | None:
    """Classify a fully Ready rook-ceph Deployment into its steady-state readiness counter key."""
    status = item.get("status", {})
    ready = int(status.get("readyReplicas", 0))
    desired = int(item.get("spec", {}).get("replicas", 1))
    if ready < desired or desired < 1:
        return None
    name = str(item.get("metadata", {}).get("name", ""))
    bucket: str | None = None
    if name.startswith("rook-ceph-mon-") and not name.endswith("-canary"):
        bucket = "mon"
    elif "rbdplugin-provisioner" in name:
        bucket = "csi_prov"
    else:
        for prefix, key in (("rook-ceph-mgr-", "mgr"), ("rook-ceph-osd-", "osd"), ("rook-ceph-rgw-", "rgw")):
            if name.startswith(prefix):
                bucket = key
                break
    return bucket


def _is_ready_csi_daemonset(item: JsonObject) -> bool:
    """Return True when item is the 3-node Ready RBD CSI DaemonSet."""
    if item.get("kind") != "DaemonSet" or "rbdplugin" not in str(item.get("metadata", {}).get("name", "")):
        return False
    status = item.get("status", {})
    return status.get("desiredNumberScheduled", 0) == 3 and status.get("numberReady", 0) == 3


def _steady_workloads_ready(items: list[JsonObject]) -> bool:
    """Return True once monitors, manager, three OSDs, RGW, and RBD CSI workloads are Ready."""
    counts = {"mon": 0, "mgr": 0, "osd": 0, "rgw": 0, "csi_ds": 0, "csi_prov": 0}
    for item in items:
        if _is_ready_csi_daemonset(item):
            counts["csi_ds"] += 1
        elif item.get("kind") == "Deployment":
            bucket = _ready_deployment_bucket(item)
            if bucket is not None:
                counts[bucket] += 1
    exact_ok = (counts["mon"], counts["osd"], counts["csi_ds"], counts["csi_prov"]) == (3, 3, 1, 1)
    return exact_ok and counts["mgr"] >= 1 and counts["rgw"] >= 1


def _read_cluster_fsid(access: HostAccess) -> str | None:
    """Read and UUID-validate the Ceph cluster FSID once rook-ceph-mon Secret exists."""
    mon_sec = access.kubectl("get", "secret", "rook-ceph-mon", "-n", STORAGE_NAMESPACE, "-o", "json", check=False)
    if mon_sec.returncode != 0:
        return None
    try:
        fsid = (
            base64.b64decode(json.loads(mon_sec.stdout)["data"]["fsid"], validate=True).decode("utf-8").strip().lower()
        )
    except (KeyError, ValueError):
        raise DeploymentInputError("rook-ceph-mon Secret contains malformed FSID data") from None
    if TEMPLATE_PARAMETER_PATTERNS["FSID"].fullmatch(fsid) is None:
        raise DeploymentInputError("rook-ceph-mon Secret FSID failed UUID validation")
    return fsid


def _try_derive_fsid_static_contracts(
    access: HostAccess,
    settings: OnpremSettings,
    configuration: JsonObject,
    host_devices: Mapping[str, str],
    fsid: str,
    cluster_uid: str,
) -> dict[str, list[JsonObject]]:
    """Instantiate mgr, osd-prepare, and rgw release templates as soon as cluster FSID exists."""
    hosts = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
    prep_params = [
        {
            "HOST_NAME": host.name,
            "DEVICE_PATH": host_devices[host.name],
            "DEVICE_NAME": Path(host_devices[host.name]).name,
            "FSID": fsid,
            "CLUSTER_UID": cluster_uid,
        }
        for host in hosts
    ]
    mgr_params = [{"MGR_ID": mgr_id, "FSID": fsid, "CLUSTER_UID": cluster_uid} for mgr_id in ("a", "b")]
    rgw_params = [{"FSID": fsid, "CLUSTER_UID": cluster_uid}]
    return {
        "rook-ceph-mgr": _dedupe_profiles(
            _storage_canonical_variants(
                access, _render_release_duty_profiles("rook-ceph-mgr", configuration, mgr_params), settings
            )
        ),
        "rook-ceph-osd-prepare": _dedupe_profiles(
            _storage_canonical_variants(
                access, _render_release_duty_profiles("rook-ceph-osd-prepare", configuration, prep_params), settings
            )
        ),
        "rook-ceph-rgw": _dedupe_profiles(
            _storage_canonical_variants(
                access, _render_release_duty_profiles("rook-ceph-rgw", configuration, rgw_params), settings
            )
        ),
    }


def _validated_mon_scalar(
    mon_id: str,
    svc_doc: JsonObject,
    dep_doc: JsonObject,
    settings: OnpremSettings,
    trusted_uids: set[str],
    assigned_hosts: set[str],
    fsid: str,
) -> dict[str, str]:
    """Validate ownership, Service ClusterIP CIDR, and distinct host placement for one Ceph monitor."""
    declared_hosts = {host.name for host in settings.inventory.platform_hosts}
    _require_trusted_workload_owner(dep_doc, trusted_uids)
    cluster_ip = str(svc_doc.get("spec", {}).get("clusterIP", ""))
    try:
        parsed_ip = IPv4Address(cluster_ip)
    except ValueError:
        raise DeploymentInputError("Ceph monitor Service lacks a valid IPv4 ClusterIP") from None
    if parsed_ip not in settings.network.service_cidr:
        raise DeploymentInputError("Ceph monitor Service ClusterIP falls outside settings.network.service_cidr")
    host_name = str(
        dep_doc.get("spec", {}).get("template", {}).get("spec", {}).get("nodeSelector", {}).get(_HOSTNAME_LABEL, "")
    )
    if host_name not in declared_hosts:
        raise DeploymentInputError("Ceph monitor placement selects an undeclared platform host")
    if host_name in assigned_hosts:
        raise DeploymentInputError("Ceph monitors must be separated across distinct declared platform hosts")
    assigned_hosts.add(host_name)
    return {"MON_ID": mon_id, "HOST_NAME": host_name, "MON_PUBLIC_IP": cluster_ip, "FSID": fsid}


def _try_derive_mon_contracts(
    access: HostAccess,
    settings: OnpremSettings,
    configuration: JsonObject,
    trusted_uids: set[str],
    fsid: str,
    *,
    require_all_three: bool = False,
) -> list[JsonObject] | None:
    """Instantiate rook-ceph-mon templates incrementally as Rook sequentially schedules mon-a, mon-b, mon-c."""
    declared_hosts = {host.name for host in settings.inventory.platform_hosts}
    mon_params: list[dict[str, str]] = []
    assigned_hosts: set[str] = set()
    for mon_id in ("a", "b", "c"):
        svc_res = access.kubectl(
            "get", "service", f"rook-ceph-mon-{mon_id}", "-n", STORAGE_NAMESPACE, "-o", "json", check=False
        )
        dep_res = access.kubectl(
            "get", "deployment", f"rook-ceph-mon-{mon_id}", "-n", STORAGE_NAMESPACE, "-o", "json", check=False
        )
        if svc_res.returncode != 0 or dep_res.returncode != 0:
            if require_all_three:
                raise DeploymentInputError("all three Ceph monitor Services and Deployments are required")
            continue
        mon_params.append(
            _validated_mon_scalar(
                mon_id,
                json.loads(svc_res.stdout),
                json.loads(dep_res.stdout),
                settings,
                trusted_uids,
                assigned_hosts,
                fsid,
            )
        )
    if require_all_three and assigned_hosts != declared_hosts:
        raise DeploymentInputError("Ceph monitors must be separated across all three declared platform hosts")
    if not mon_params:
        return None
    return _dedupe_profiles(
        _storage_canonical_variants(
            access, _render_release_duty_profiles("rook-ceph-mon", configuration, mon_params), settings
        )
    )


_CEPH_LVM_OSD_BLOCK_RE = re.compile(r"^/dev/ceph-[0-9a-f-]{36}/osd-block-[0-9a-f-]{36}$")


def _extract_osd_container_env_and_args(pod_spec: JsonObject) -> tuple[dict[str, str], list[str]]:
    """Extract literal environment variables and CLI arguments from the osd container."""
    containers = pod_spec.get("containers", [])
    osd_container = next((c for c in containers if isinstance(c, dict) and c.get("name") == "osd"), {})
    envs = {
        str(e.get("name")): str(e.get("value", ""))
        for e in osd_container.get("env", [])
        if isinstance(e, dict) and "value" in e
    }
    args = [str(a) for a in osd_container.get("args", [])]
    return envs, args


def _arg_with_prefix(args: list[str], prefix: str) -> str:
    """Return the first CLI flag value matching prefix, or an empty string."""
    for arg in args:
        if arg.startswith(prefix):
            return arg.removeprefix(prefix)
    return ""


def _verify_osd_deployment_owner_and_host(
    dep_doc: JsonObject,
    cluster_uid: str,
    declared_hosts: set[str],
    seen_hosts: set[str],
) -> tuple[JsonObject, str]:
    """Require CephCluster ownerReference and distinct declared host placement on an OSD Deployment."""
    _require_trusted_workload_owner(dep_doc, {cluster_uid})
    pod_spec = dep_doc.get("spec", {}).get("template", {}).get("spec", {})
    host_name = str(pod_spec.get("nodeSelector", {}).get(_HOSTNAME_LABEL, ""))
    if host_name not in declared_hosts or host_name in seen_hosts:
        raise DeploymentInputError("Ceph OSD placement selects an undeclared or duplicate platform host")
    return pod_spec, host_name


def _parse_single_osd_deployment(
    osd_id: str,
    dep_doc: JsonObject,
    cluster_uid: str,
    declared_hosts: set[str],
    host_devices: Mapping[str, str],
    seen_hosts: set[str],
) -> tuple[str, dict[str, str]]:
    """Verify ownership, placement, and block device path on one rook-ceph-osd Deployment."""
    pod_spec, host_name = _verify_osd_deployment_owner_and_host(dep_doc, cluster_uid, declared_hosts, seen_hosts)
    envs, args = _extract_osd_container_env_and_args(pod_spec)
    osd_uuid = (envs.get("ROOK_OSD_UUID") or _arg_with_prefix(args, "--osd-uuid=")).strip().lower()
    block_path = envs.get("ROOK_BLOCK_PATH") or _arg_with_prefix(args, "--block=") or host_devices[host_name]
    dev_class = envs.get("ROOK_OSD_DEVICE_CLASS") or _arg_with_prefix(args, "--class=") or "hdd"
    if block_path != host_devices[host_name] and _CEPH_LVM_OSD_BLOCK_RE.fullmatch(block_path) is None:
        raise DeploymentInputError("OSD block path does not match the declared device or a valid Ceph LVM volume")
    return host_name, {
        "id": osd_id,
        "uuid": osd_uuid,
        "block-path": block_path,
        "device-class": dev_class,
    }


def _osd_deployment_scalars(
    access: HostAccess,
    cluster_uid: str,
    declared_hosts: set[str],
    host_devices: Mapping[str, str],
) -> dict[str, dict[str, str]]:
    """Read regex-validated OSD scalars from CephCluster-owned OSD Deployments after status CM cleanup."""
    by_host: dict[str, dict[str, str]] = {}
    for osd_id in ("0", "1", "2"):
        dep_res = access.kubectl(
            "get", "deployment", f"rook-ceph-osd-{osd_id}", "-n", STORAGE_NAMESPACE, "-o", "json", check=False
        )
        if dep_res.returncode != 0:
            continue
        host_name, scalar = _parse_single_osd_deployment(
            osd_id,
            json.loads(dep_res.stdout),
            cluster_uid,
            declared_hosts,
            host_devices,
            set(by_host),
        )
        by_host[host_name] = scalar
    return by_host


def _status_cm_osd_entry(access: HostAccess, host_name: str) -> dict[str, object] | None:
    """Read one host's completed OSD prepare status ConfigMap entry when still present."""
    cm_res = access.kubectl(
        "get", "configmap", f"rook-ceph-osd-{host_name}-status", "-n", STORAGE_NAMESPACE, "-o", "json", check=False
    )
    if cm_res.returncode != 0:
        return None
    try:
        status_doc = json.loads(json.loads(cm_res.stdout)["data"]["status"])
    except (KeyError, ValueError, TypeError):
        raise DeploymentInputError("OSD status ConfigMap contains malformed orchestration status") from None
    if status_doc.get("status") != "completed":
        return None
    osds = status_doc.get("osds", [])
    if not isinstance(osds, list) or len(osds) != 1 or not isinstance(osds[0], dict):
        raise DeploymentInputError("OSD status ConfigMap did not report exactly one prepared OSD for the host")
    return osds[0]


def _build_osd_template_param(
    host_name: str,
    device_path: str,
    entry: Mapping[str, object],
    fsid: str,
    cluster_uid: str,
    seen_ids: set[str],
) -> dict[str, str]:
    """Validate distinct OSD IDs and construct one host's rook-ceph-osd template parameter mapping."""
    osd_id = str(entry.get("id", ""))
    if osd_id in seen_ids:
        raise DeploymentInputError("prepared Ceph OSD identifiers must be distinct across hosts")
    seen_ids.add(osd_id)
    return {
        "HOST_NAME": host_name,
        "DEVICE_PATH": device_path,
        "DEVICE_NAME": Path(device_path).name,
        "FSID": fsid,
        "CLUSTER_UID": cluster_uid,
        "OSD_ID": osd_id,
        "OSD_UUID": str(entry.get("uuid", "")).strip().lower(),
        "OSD_BLOCK_PATH": str(entry.get("block-path") or device_path),
        "OSD_DEVICE_CLASS": str(entry.get("device-class") or "hdd"),
    }


def _resolve_host_osd_entry(
    access: HostAccess,
    host_name: str,
    cluster_uid: str,
    declared_hosts: set[str],
    host_devices: Mapping[str, str],
    dep_fallback: dict[str, dict[str, str]] | None,
) -> tuple[Mapping[str, object] | None, dict[str, dict[str, str]] | None]:
    """Resolve one host's OSD metadata from its status ConfigMap or lazy OSD Deployment fallback."""
    entry: Mapping[str, object] | None = _status_cm_osd_entry(access, host_name)
    if entry is not None:
        return entry, dep_fallback
    resolved_fallback = (
        _osd_deployment_scalars(access, cluster_uid, declared_hosts, host_devices)
        if dep_fallback is None
        else dep_fallback
    )
    return resolved_fallback.get(host_name), resolved_fallback


def _try_derive_phase2_osd_contracts(
    access: HostAccess,
    settings: OnpremSettings,
    configuration: JsonObject,
    host_devices: Mapping[str, str],
    fsid: str,
    cluster_uid: str,
    *,
    require_all_three: bool = False,
) -> list[JsonObject] | None:
    """Instantiate rook-ceph-osd templates from status ConfigMaps or CephCluster-owned OSD scalars."""
    hosts = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
    declared_hosts = {host.name for host in hosts}
    dep_fallback: dict[str, dict[str, str]] | None = None
    osd_params: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for host in hosts:
        entry, dep_fallback = _resolve_host_osd_entry(
            access, host.name, cluster_uid, declared_hosts, host_devices, dep_fallback
        )
        if entry is None:
            if require_all_three:
                raise DeploymentInputError("all three platform hosts require completed OSD orchestration metadata")
            continue
        osd_params.append(
            _build_osd_template_param(host.name, host_devices[host.name], entry, fsid, cluster_uid, seen_ids)
        )
    if require_all_three and seen_ids != {"0", "1", "2"}:
        raise DeploymentInputError("prepared Ceph OSD identifiers must cover three distinct host OSDs")
    if not osd_params:
        return None
    return _dedupe_profiles(
        _storage_canonical_variants(
            access, _render_release_duty_profiles("rook-ceph-osd", configuration, osd_params), settings
        )
    )


@dataclass(frozen=True)
class RookInstallInputs:
    """Bundled release and host inputs for Rook/Ceph installation and contract convergence."""

    manifest: OnpremReleaseManifest
    configuration: JsonObject
    chart_dir: Path
    workdir: Path
    runner: ProcessRunner
    host_devices: Mapping[str, str]
    tls_material: tuple[str, str, str]


@dataclass(frozen=True)
class _PhasedReconcileContext:
    """Cluster handles and custody bindings used during phased storage contract convergence."""

    access: HostAccess
    settings: OnpremSettings
    configuration: JsonObject
    custody: StorageContractCustody
    host_devices: Mapping[str, str]
    trusted_uids: set[str]
    cluster_uid: str
    ceph_image: str


def _prepare_canonical_namespace(access: HostAccess) -> None:
    """Create the isolated dry-run canonicalization namespace and ServiceAccounts for storage duties."""
    apply(access, [namespace(CANONICAL_NAMESPACE, "privileged"), default_deny(CANONICAL_NAMESPACE)])
    accounts = {account for _, account, _ in STORAGE_DUTIES.values()} | {"default"}
    apply(
        access,
        [
            {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": sa, "namespace": CANONICAL_NAMESPACE}}
            for sa in sorted(accounts)
        ],
    )


def _retain_rook_source_and_pre_contracts(
    access: HostAccess,
    settings: OnpremSettings,
    custody: StorageContractCustody,
    manifest: OnpremReleaseManifest,
    configuration: JsonObject,
    operator_deploy: JsonObject,
    ceph_image: str,
) -> dict[str, list[JsonObject]]:
    """Record release source provenance and retain static pre-operator contracts when incomplete."""
    custody.source(
        "rook-ceph",
        {
            "chart_digest": manifest.storage.rook_chart.digest,  # type: ignore[union-attr]
            "chart_version": manifest.components.rook.version,
            "ceph_image": ceph_image,
            "values_sha256": hashlib.sha256(
                json.dumps(rook_operator_values(configuration), sort_keys=True).encode()
            ).hexdigest(),
            "templates_sha256": hashlib.sha256(
                json.dumps(configuration["workload_templates"], sort_keys=True).encode()
            ).hexdigest(),
        },
    )
    if not custody.value["complete"]:
        pre_contracts = _pre_operator_contracts(access, settings, configuration, operator_deploy)
        for duty, profiles in sorted(pre_contracts.items()):
            custody.retain(duty, profiles)
    return {k: list(v) for k, v in custody.value["components"].items()}


def _apply_crs_and_read_trusted_uids(
    access: HostAccess,
    settings: OnpremSettings,
    install_inputs: RookInstallInputs,
    ceph_image: str,
) -> tuple[set[str], str]:
    """Apply RGW TLS Secrets and server-side Ceph CRs, then read operator, cluster, and store UIDs."""
    apply(access, rgw_tls_secrets(*install_inputs.tls_material))
    cr_payload = json.dumps(
        {
            "apiVersion": "v1",
            "kind": "List",
            "items": storage_cr_objects(settings, ceph_image=ceph_image, host_devices=install_inputs.host_devices),
        },
        sort_keys=True,
    )
    access.kubectl(
        "apply",
        "--server-side",
        "--force-conflicts",
        _SERVER_SIDE_MANAGER_ARG,
        "-f",
        "-",
        input_text=cr_payload,
    )
    op_uid = json.loads(
        access.kubectl("get", "deployment", "rook-ceph-operator", "-n", STORAGE_NAMESPACE, "-o", "json").stdout
    )["metadata"]["uid"]
    cluster_uid = (
        str(
            json.loads(access.kubectl("get", "cephcluster", "rook-ceph", "-n", STORAGE_NAMESPACE, "-o", "json").stdout)[
                "metadata"
            ]["uid"]
        )
        .strip()
        .lower()
    )
    if TEMPLATE_PARAMETER_PATTERNS["CLUSTER_UID"].fullmatch(cluster_uid) is None:
        raise DeploymentInputError("CephCluster resource lacks a valid Kubernetes UUID")
    store_uid = json.loads(
        access.kubectl("get", "cephobjectstore", OBJECT_STORE_NAME, "-n", STORAGE_NAMESPACE, "-o", "json").stdout
    )["metadata"]["uid"]
    return {op_uid, cluster_uid, store_uid}, cluster_uid


def install_and_converge_rook(
    access: HostAccess,
    settings: OnpremSettings,
    custody: StorageContractCustody,
    install_inputs: RookInstallInputs,
) -> str:
    """Enforce Deny admission before Rook starts and derive contracts solely from release templates."""
    manifest = install_inputs.manifest
    configuration = install_inputs.configuration
    if json.loads(access.kubectl("get", "mutatingwebhookconfigurations", "-o", "json").stdout)["items"]:
        raise DeploymentInputError("storage canonicalization refuses unexpected mutating webhooks")

    ceph_pin = manifest.components.ceph
    if not ceph_pin.origin.startswith("oci://"):
        raise DeploymentInputError("Ceph release pin requires an exact OCI image origin")
    ceph_image = ceph_pin.origin.removeprefix("oci://") + "@" + ceph_pin.digest

    crds, support, operator_deploy = render_rook_operator_chart(
        install_inputs.chart_dir, install_inputs.workdir, configuration, install_inputs.runner
    )
    _verify_existing_storage_policy_predecessor(access, custody, ceph_image)
    _prepare_canonical_namespace(access)
    try:
        apply(access, crds)
        for crd in crds:
            access.kubectl("wait", "--for=condition=Established", "crd/" + crd["metadata"]["name"], "--timeout=60s")
        accumulated = _retain_rook_source_and_pre_contracts(
            access, settings, custody, manifest, configuration, operator_deploy, ceph_image
        )
        active_profiles = custody.steady_profiles() if custody.value["complete"] else _dedupe_profiles(custody.profiles)
        apply(access, [namespace(STORAGE_NAMESPACE, "privileged"), *storage_network_policies(settings)])
        _publish_storage_policies(
            access,
            active_profiles,
            ceph_image=ceph_image,
            installation_id=custody.state.installation_id,
            contract_digest=custody.storage.value["storage_contracts_sha256"],
        )
        _wait_for_storage_policies_enforced(access, ceph_image)

        apply(access, [*support, operator_deploy])
        access.kubectl("rollout", "status", "deployment/rook-ceph-operator", "-n", STORAGE_NAMESPACE, ROLLOUT_TIMEOUT)

        trusted_uids, cluster_uid = _apply_crs_and_read_trusted_uids(access, settings, install_inputs, ceph_image)
        ctx = _PhasedReconcileContext(
            access=access,
            settings=settings,
            configuration=configuration,
            custody=custody,
            host_devices=install_inputs.host_devices,
            trusted_uids=trusted_uids,
            cluster_uid=cluster_uid,
            ceph_image=ceph_image,
        )
        _reconcile_workloads_until_ready(ctx, accumulated)
    finally:
        access.kubectl("delete", "namespace", CANONICAL_NAMESPACE, "--wait=false", "--ignore-not-found")
    access.kubectl("wait", "--for=delete", "namespace/" + CANONICAL_NAMESPACE, "--timeout=300s")
    for app_ns in APPLICATION_NAMESPACES:
        ns_doc = json.loads(access.kubectl("get", "namespace", app_ns, "-o", "json").stdout)
        if ns_doc.get("metadata", {}).get("labels", {}).get("pod-security.kubernetes.io/enforce") != "restricted":
            raise DeploymentInputError("application namespace lost restricted Pod Security enforcement")
    return ceph_image


_FSID_STATIC_DUTIES = frozenset({"rook-ceph-mgr", "rook-ceph-osd-prepare", "rook-ceph-rgw"})


def _advance_phased_contracts(
    ctx: _PhasedReconcileContext,
    accumulated: dict[str, list[JsonObject]],
    fsid: str | None,
) -> str | None:
    """Derive and publish FSID-bound mgr, osd-prepare, rgw, mon, and osd contracts incrementally."""
    if fsid is None:
        fsid = _read_cluster_fsid(ctx.access)
    if fsid is None:
        return None

    policy_updated = False
    if not _FSID_STATIC_DUTIES.issubset(accumulated):
        static_derived = _try_derive_fsid_static_contracts(
            ctx.access, ctx.settings, ctx.configuration, ctx.host_devices, fsid, ctx.cluster_uid
        )
        for duty, profiles in sorted(static_derived.items()):
            ctx.custody.retain(duty, profiles)
        accumulated.update(static_derived)
        policy_updated = True

    mon_profiles = _try_derive_mon_contracts(ctx.access, ctx.settings, ctx.configuration, ctx.trusted_uids, fsid)
    if mon_profiles is not None and accumulated.get("rook-ceph-mon") != mon_profiles:
        ctx.custody.retain("rook-ceph-mon", mon_profiles, allow_superset=True)
        accumulated["rook-ceph-mon"] = mon_profiles
        policy_updated = True

    osd_profiles = _try_derive_phase2_osd_contracts(
        ctx.access, ctx.settings, ctx.configuration, ctx.host_devices, fsid, ctx.cluster_uid
    )
    if osd_profiles is not None and accumulated.get("rook-ceph-osd") != osd_profiles:
        ctx.custody.retain("rook-ceph-osd", osd_profiles, allow_superset=True)
        accumulated["rook-ceph-osd"] = osd_profiles
        policy_updated = True

    if policy_updated:
        _publish_storage_policies(
            ctx.access,
            _dedupe_profiles(ctx.custody.profiles),
            ceph_image=ctx.ceph_image,
            installation_id=ctx.custody.state.installation_id,
            contract_digest=ctx.custody.storage.value["storage_contracts_sha256"],
        )
    return fsid


def _verify_live_workloads(
    access: HostAccess,
    items: list[JsonObject],
    settings: OnpremSettings,
    trusted_uids: set[str],
    configuration: JsonObject,
    accumulated: Mapping[str, list[JsonObject]],
) -> bool:
    """Verify live rook-ceph workloads against retained contracts and report whether any duty is pending."""
    pending = False
    for item in items:
        duty = _classify_rook_workload(item)
        raw = _raw_profiles_for_item(item, duty, settings, trusted_uids, configuration)
        if duty not in accumulated:
            pending = True
            continue
        canonical = _storage_canonical_variants(access, raw, settings)
        if any(profile not in accumulated[duty] for profile in canonical):
            raise DeploymentInputError("observed storage workload drifted from retained contracts")
    return pending


def _finalize_completed_storage_contracts(
    ctx: _PhasedReconcileContext,
    accumulated: Mapping[str, list[JsonObject]],
    fsid: str | None,
) -> None:
    """Verify all three monitors and OSDs are derived, then seal storage contract custody."""
    resolved_fsid = fsid or _read_cluster_fsid(ctx.access)
    if resolved_fsid is None:
        raise DeploymentInputError("Ceph cluster FSID missing at storage contract completion")
    all_mons = _try_derive_mon_contracts(
        ctx.access, ctx.settings, ctx.configuration, ctx.trusted_uids, resolved_fsid, require_all_three=True
    )
    all_osds = _try_derive_phase2_osd_contracts(
        ctx.access,
        ctx.settings,
        ctx.configuration,
        ctx.host_devices,
        resolved_fsid,
        ctx.cluster_uid,
        require_all_three=True,
    )
    if all_mons is None or all_osds is None:
        raise DeploymentInputError("all three Ceph monitors and OSDs are required to finalize contracts")
    ctx.custody.retain("rook-ceph-mon", all_mons, allow_superset=True)
    ctx.custody.retain("rook-ceph-osd", all_osds, allow_superset=True)
    for duty, profiles in sorted(accumulated.items()):
        ctx.custody.retain(duty, profiles, allow_superset=True)
    ctx.custody.finish()


def _reconcile_workloads_until_ready(
    ctx: _PhasedReconcileContext,
    accumulated: dict[str, list[JsonObject]],
) -> None:
    """Publish release-template Deny contracts in phased cluster order and refuse any live drift."""
    fsid: str | None = None
    unmatched_ticks = 0
    for _ in range(180):
        items = _cluster_workloads(ctx.access)
        if not ctx.custody.value["complete"]:
            fsid = _advance_phased_contracts(ctx, accumulated, fsid)

        pending = _verify_live_workloads(
            ctx.access, items, ctx.settings, ctx.trusted_uids, ctx.configuration, accumulated
        )
        unmatched_ticks = unmatched_ticks + 1 if pending else 0
        if unmatched_ticks > 12:
            raise DeploymentInputError("a storage workload appeared without verified cluster scalar prerequisites")
        if not pending and _steady_workloads_ready(items):
            break
        time.sleep(5)
    else:
        raise DeploymentInputError("Rook/Ceph workloads did not converge within the rollout bound")

    if not ctx.custody.value["complete"]:
        _finalize_completed_storage_contracts(ctx, accumulated, fsid)
    _publish_storage_policies(
        ctx.access,
        ctx.custody.steady_profiles(),
        ceph_image=ctx.ceph_image,
        installation_id=ctx.custody.state.installation_id,
        contract_digest=ctx.custody.storage.value["storage_contracts_sha256"],
    )
