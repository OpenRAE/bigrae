"""Exact system Pod contracts and fail-closed policy rendering."""

from copy import deepcopy

import pytest

from gcp_inputs import DeploymentInputError


@pytest.fixture
def system_pod():
    return {
        "component": "kube-vip",
        "namespace": "bigrae-system",
        "controller": "daemon-set-controller",
        "spec": {
            "serviceAccountName": "kube-vip",
            "automountServiceAccountToken": False,
            "hostNetwork": True,
            "containers": [{"name": "kube-vip", "image": "registry.example.invalid/kube-vip@sha256:" + "a" * 64}],
        },
    }


def test_policy_pins_full_spec_and_actual_controller_caller(system_pod):
    from onprem_policy import system_pod_policy

    policy, binding = system_pod_policy([system_pod])
    assert policy["spec"]["failurePolicy"] == "Fail"
    assert policy["spec"]["validations"][0]["expression"] == "variables.contract0"
    expression = next(item for item in policy["spec"]["variables"] if item["name"] == "contract0")["expression"]
    assert "object.spec == dyn(" in expression
    assert "system:serviceaccount:kube-system:daemon-set-controller" in expression
    assert "registry.example.invalid/kube-vip@sha256:" in expression
    assert binding["spec"]["validationActions"] == ["Deny"]
    assert "pods/ephemeralcontainers" in policy["spec"]["matchConstraints"]["resourceRules"][0]["resources"]


@pytest.mark.parametrize(
    "change",
    [
        {"component": "rook"},
        {"namespace": "shifter-platform"},
        {"controller": "cluster-admin"},
        {"spec": {"serviceAccountName": "default", "containers": []}},
    ],
)
def test_unreviewed_system_duties_refused(system_pod, change):
    from onprem_policy import system_pod_policy

    system_pod.update(change)
    with pytest.raises(DeploymentInputError):
        system_pod_policy([system_pod])


def test_mutable_image_and_automatic_token_mount_refused(system_pod):
    from onprem_policy import system_pod_policy

    for field, value in [("automountServiceAccountToken", True), ("serviceAccountName", "cluster-admin")]:
        changed = deepcopy(system_pod)
        changed["spec"][field] = value
        with pytest.raises(DeploymentInputError):
            system_pod_policy([changed])
    system_pod["spec"]["containers"][0]["image"] = "registry.example.invalid/kube-vip:latest"
    with pytest.raises(DeploymentInputError):
        system_pod_policy([system_pod])


def test_empty_contract_never_creates_a_permissive_policy():
    from onprem_policy import system_pod_policy

    with pytest.raises(DeploymentInputError):
        system_pod_policy([])


def test_policy_text_does_not_depend_on_mapping_order():
    """Retained contracts reload with sorted keys; the drift check compares policy text."""
    import json

    from onprem_policy import system_pod_policy

    spec = {
        "serviceAccountName": "cilium",
        "containers": [{"name": "agent", "image": "registry.example.invalid/cilium@sha256:" + "a" * 64}],
        "nodeName": "platform-1",
    }
    profile = {"component": "cilium", "namespace": "kube-system", "controller": "daemon-set-controller", "spec": spec}
    reloaded = json.loads(json.dumps(profile, sort_keys=True))
    assert list(reloaded["spec"]) != list(spec)
    assert system_pod_policy([profile]) == system_pod_policy([reloaded])


def test_oversized_single_contract_is_refused(system_pod):
    """One contract must fit in one Kubernetes CEL expression."""
    from onprem_policy import system_pod_policy

    # CEL wraps each short item in dyn(), so this fits the profile bound but not the expression limit.
    system_pod["spec"]["containers"][0]["args"] = ["a"] * 12_000
    with pytest.raises(DeploymentInputError, match="expression limit"):
        system_pod_policy([system_pod])
