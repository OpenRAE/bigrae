"""Storage contract custody and ADR-006-R6 CEL admission policy checks."""

from __future__ import annotations

import copy

import pytest

from gcp_inputs import DeploymentInputError
from onprem_contract_custody import ContractCustody
from onprem_policy import DUTIES
from onprem_state import foundation_state


def _ready_foundation(state) -> None:
    custody = ContractCustody(state)
    for duty, (ns, account, controller) in DUTIES.items():
        spec = {
            "serviceAccountName": account,
            "containers": [{"name": duty, "image": f"registry.example.invalid/{duty}@sha256:" + "a" * 64}],
        }
        if duty == "kube-vip":
            spec["automountServiceAccountToken"] = False
        custody.retain(duty, [{"component": duty, "namespace": ns, "controller": controller, "spec": spec}])
    custody.finish()
    state.checkpoint("ready")


def _storage_profile(component: str = "rook-operator") -> dict:
    from onprem_storage_policy import STORAGE_DUTIES

    namespace, account, controller = STORAGE_DUTIES[component]
    return {
        "component": component,
        "namespace": namespace,
        "controller": controller,
        "spec": {
            "serviceAccountName": account,
            "containers": [{"name": component, "image": f"registry.example.invalid/{component}@sha256:" + "b" * 64}],
        },
    }


def test_storage_contract_custody_requires_completed_foundation_and_refuses_drift(tmp_path):
    from onprem_storage_custody import StorageContractCustody
    from onprem_storage_policy import STEADY_STORAGE_DUTIES

    with foundation_state(tmp_path / "incomplete", binding="a" * 64) as incomplete, pytest.raises(DeploymentInputError):
        StorageContractCustody(incomplete)

    with foundation_state(tmp_path / "ready", binding="a" * 64) as state:
        _ready_foundation(state)
        p02_before = ContractCustody(state).value
        storage_custody = StorageContractCustody(state)
        for duty in STEADY_STORAGE_DUTIES:
            storage_custody.retain(duty, [_storage_profile(duty)])
        changed = _storage_profile("rook-operator")
        changed["spec"]["containers"][0]["command"] = ["/bin/sh"]
        with pytest.raises(DeploymentInputError):
            storage_custody.retain("rook-operator", [changed])
        storage_custody.finish()
        assert storage_custody.value["complete"] is True
        assert ContractCustody(state).value == p02_before


def test_storage_pod_policy_rejects_unreviewed_duties_hostpid_and_unapproved_hostpaths():
    from onprem_storage_policy import storage_pod_policy

    valid = _storage_profile("rook-operator")
    csi_node = _storage_profile("csi-rbdplugin")
    csi_node["spec"].update(
        hostNetwork=True,
        hostPID=True,
        volumes=[{"name": "kubelet", "hostPath": {"path": "/var/lib/kubelet/plugins_registry/"}}],
    )
    csi_prov = _storage_profile("csi-rbdplugin-provisioner")
    csi_prov["spec"].update(volumes=[{"name": "dev", "hostPath": {"path": "/dev"}}])
    osd = _storage_profile("rook-ceph-osd")
    osd["spec"].update(hostIPC=True, volumes=[{"name": "udev", "hostPath": {"path": "/run/udev"}}])
    osd_prep = _storage_profile("rook-ceph-osd-prepare")
    osd_prep["spec"].update(
        hostIPC=True,
        volumes=[{"name": "rootfs", "hostPath": {"path": "/"}}],
    )
    osd_prep["spec"]["containers"][0]["volumeMounts"] = [{"name": "rootfs", "mountPath": "/rootfs", "readOnly": True}]
    rgw = _storage_profile("rook-ceph-rgw")
    rgw["spec"].update(volumes=[{"name": "rook-data", "hostPath": {"path": "/var/lib/rook/exporter"}}])
    policy, binding = storage_pod_policy([valid, csi_node, csi_prov, osd, osd_prep, rgw])
    assert policy["metadata"]["name"] == "dedicated-storage-system-pods"
    assert binding["spec"]["validationActions"] == ["Deny"]

    writable_rootfs = copy.deepcopy(osd_prep)
    writable_rootfs["spec"]["containers"][0]["volumeMounts"][0]["readOnly"] = False
    with pytest.raises(DeploymentInputError):
        storage_pod_policy([writable_rootfs])

    bad_csi_ipc = copy.deepcopy(csi_node)
    bad_csi_ipc["spec"]["hostIPC"] = True
    with pytest.raises(DeploymentInputError):
        storage_pod_policy([bad_csi_ipc])

    for mutation in (
        lambda p: p.update(component="rook-toolbox"),
        lambda p: p["spec"].update(hostPID=True),
        lambda p: p["spec"].update(hostIPC=True),
        lambda p: p["spec"].update(hostNetwork=True),
        lambda p: p["spec"].update(volumes=[{"name": "escape", "hostPath": {"path": "/etc"}}]),
        lambda p: p["spec"]["containers"][0].update(image="registry.example.invalid/rook:latest"),
    ):
        bad = copy.deepcopy(valid)
        mutation(bad)
        with pytest.raises(DeploymentInputError):
            storage_pod_policy([bad])


def test_storage_input_policy_constrains_ceph_crs_and_storageclasses():
    from onprem_storage_policy import storage_input_policy

    policy, binding = storage_input_policy("registry.example.invalid/ceph@sha256:" + "c" * 64)
    assert policy["metadata"]["name"] == "dedicated-storage-operator-inputs"
    assert binding["spec"]["validationActions"] == ["Deny"]
    rules = policy["spec"]["matchConstraints"]["resourceRules"]
    groups = {group for rule in rules for group in rule["apiGroups"]}
    assert groups == {"ceph.rook.io", "storage.k8s.io"}
    assert all(rule["operations"] == ["CREATE", "UPDATE", "DELETE"] for rule in rules)
    exprs = " ".join(v["expression"] for v in policy["spec"]["validations"])
    assert "cephConfig" in exprs
    assert "variables.obj.spec == dyn(oldObject).spec" in exprs
