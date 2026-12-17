"""Native contract derivation must not become a live workload learning mode."""

import json

import pytest

from gcp_inputs import DeploymentInputError
from onprem_state import foundation_state


def profile():
    return {
        "component": "kube-vip",
        "namespace": "bigrae-system",
        "controller": "daemon-set-controller",
        "spec": {
            "serviceAccountName": "kube-vip",
            "automountServiceAccountToken": False,
            "containers": [{"name": "kube-vip", "image": "registry.example.invalid/kube-vip@sha256:" + "a" * 64}],
        },
    }


def test_native_contract_is_retained_and_bound_to_journal_generation(tmp_path):
    from onprem_contract_custody import ContractCustody

    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        custody = ContractCustody(state)
        custody.source("rke2-cilium", {"uid": "native-chart-uid", "digest": "sha256:" + "b" * 64})
        custody.retain("kube-vip", [profile()])
        generation = state.generation
        custody.retain("kube-vip", [profile()])
        assert state.generation == generation
    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        assert ContractCustody(state).profiles == [profile()]


def test_changed_live_contract_is_refused_without_relearning(tmp_path):
    from onprem_contract_custody import ContractCustody

    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        custody = ContractCustody(state)
        custody.retain("kube-vip", [profile()])
        before = state.value.copy()
        changed = profile()
        changed["spec"]["containers"][0]["command"] = ["/bin/sh"]
        with pytest.raises(DeploymentInputError):
            custody.retain("kube-vip", [changed])
        assert state.value == before
        assert custody.profiles == [profile()]


def test_forged_source_ownership_is_not_adopted(tmp_path):
    from onprem_contract_custody import ContractCustody

    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        custody = ContractCustody(state)
        custody.source("rke2-cilium", {"uid": "original"})
        with pytest.raises(DeploymentInputError):
            custody.source("rke2-cilium", {"uid": "forged"})


def test_tampered_retained_contract_fails_closed(tmp_path):
    from onprem_contract_custody import ContractCustody

    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        custody = ContractCustody(state)
        custody.retain("kube-vip", [profile()])
        path = next((tmp_path / "state/contracts").glob("*.json"))
        value = json.loads(path.read_text())
        value["complete"] = True
        path.write_text(json.dumps(value))
        with pytest.raises(DeploymentInputError):
            ContractCustody(state)
