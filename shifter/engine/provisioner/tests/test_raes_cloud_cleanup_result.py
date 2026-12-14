"""Registered cloud projects keep custody, identity, and restoration evidence closed."""

import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from shared.contracts.operation_results import ResultStep, parse_result_payload

from realization.gcp.cloud_projects import cloud_completion, realize_cloud_projects, restore_cloud_projects


@pytest.mark.parametrize("count", [1, 2])
def test_incomplete_restoration_crosses_the_result_parser_without_private_errors(count, caplog):
    projects = []
    for _ in range(count):
        lease = SimpleNamespace(
            lease_id=uuid4(),
            baseline=SimpleNamespace(registration_id=uuid4(), state_digest="sha256:" + "a" * 64),
        )
        projects.append((SimpleNamespace(lease=lease), None, {}))
    cloud = SimpleNamespace(projects=projects, destroy=Mock(side_effect=ValueError("SYNTHETIC_PRIVATE_MARKER")))
    inventory = {"outcome": "VERIFIED_ABSENT", "residual_categories": [], "scope": {"range_id": 7}}
    result = restore_cloud_projects(cloud, inventory)
    parsed = parse_result_payload(
        "raes-range",
        "destroy",
        step=ResultStep.RAES_TERMINAL_DESTROYED,
        payload={"raes_status": "succeeded", "cleanup_inventory": result},
    )["cleanup_inventory"]
    assert parsed["outcome"] == "INCOMPLETE"
    assert parsed["residual_categories"] == [{"category": "cloud-projects", "count": count}]
    assert len(parsed["scope"]["gcp_projects"]) == count
    for proof, (work, _, _) in zip(parsed["scope"]["gcp_projects"], projects, strict=True):
        assert proof["outcome"] == "incomplete"
        assert proof["lease_id"] == str(work.lease.lease_id)
        assert proof["registration_id"] == str(work.lease.baseline.registration_id)
        assert proof["baseline_state_digest"] == work.lease.baseline.state_digest
    assert "SYNTHETIC_PRIVATE_MARKER" not in json.dumps(parsed)
    assert "SYNTHETIC_PRIVATE_MARKER" not in caplog.text
    assert "exc_type=ValueError" in caplog.text
    assert inventory["outcome"] == "VERIFIED_ABSENT"


def test_incomplete_vm_inventory_cannot_claim_cloud_restoration():
    cloud = SimpleNamespace(destroy=Mock())
    inventory = {"outcome": "INCOMPLETE", "residual_categories": [], "scope": {}}
    assert restore_cloud_projects(cloud, inventory) is inventory
    cloud.destroy.assert_not_called()


def test_verified_restoration_records_each_project_proof():
    proofs = [{"outcome": "restored"}]
    cloud = SimpleNamespace(destroy=Mock(return_value=proofs))
    inventory = {"outcome": "VERIFIED_ABSENT", "residual_categories": [], "scope": {"range_id": 7}}
    assert restore_cloud_projects(cloud, inventory) == {**inventory, "scope": {"range_id": 7, "gcp_projects": proofs}}


def _cloud(attachments=None, project_id="scenario-project"):
    work = SimpleNamespace(lease=SimpleNamespace(project_id=project_id))
    return SimpleNamespace(
        projects=[(work, None, None)],
        attachments=attachments or {},
        provision=Mock(return_value={"scenario-project": "ready"}),
        completion=Mock(return_value=[{"project": "scenario-project"}]),
    )


_CONFIG = SimpleNamespace(project_id="infrastructure-project", zone="zone-a")


def test_cloud_realization_runs_only_for_a_registered_runtime():
    assert realize_cloud_projects(None, _CONFIG) == {}
    cloud = _cloud()
    assert realize_cloud_projects(cloud, _CONFIG) == {"scenario-project": "ready"}


def test_the_workload_infrastructure_project_is_never_a_scenario_project():
    cloud = _cloud(project_id=_CONFIG.project_id)
    with pytest.raises(ValueError, match="cannot be a scenario project"):
        realize_cloud_projects(cloud, _CONFIG)
    cloud.provision.assert_not_called()


@pytest.fixture
def attached_accounts(monkeypatch):
    accounts: dict[str, list[str]] = {}
    clients = SimpleNamespace(
        instances=SimpleNamespace(
            get=lambda *, project, zone, instance: SimpleNamespace(
                service_accounts=[SimpleNamespace(email=email) for email in accounts[instance]]
            )
        )
    )
    monkeypatch.setattr("realization.gcp.cloud_projects._build_clients", lambda: clients)
    return accounts


_ROWS = [{"uuid": "node.web#0", "gcp_instance_name": "vm-web"}, {"uuid": "node.other#0", "gcp_instance_name": "vm-x"}]


def test_completion_requires_each_declared_account_on_its_vm(attached_accounts):
    attached_accounts["vm-web"] = ["web@scenario.example"]
    cloud = _cloud({"node.web": "web@scenario.example"})
    assert cloud_completion(cloud, {"p": "ready"}, _CONFIG, _ROWS) == [{"project": "scenario-project"}]
    cloud.completion.assert_called_once_with({"p": "ready"})


@pytest.mark.parametrize(
    ("accounts", "rows", "message"),
    [
        (["other@scenario.example"], _ROWS, "does not match"),
        (["web@scenario.example", "extra@scenario.example"], _ROWS, "does not match"),
        (["web@scenario.example"], _ROWS[1:], "incomplete"),
        (["web@scenario.example"], {"not": "a list"}, "unavailable"),
    ],
)
def test_completion_refuses_unproven_workload_identity(attached_accounts, accounts, rows, message):
    attached_accounts["vm-web"] = accounts
    cloud = _cloud({"node.web": "web@scenario.example"})
    with pytest.raises(ValueError, match=message):
        cloud_completion(cloud, {}, _CONFIG, rows)
    cloud.completion.assert_not_called()


def test_completion_without_a_runtime_or_attachment_needs_no_readback():
    assert cloud_completion(None, {}, None, None) is None
    cloud = _cloud()
    assert cloud_completion(cloud, {}, None, None) == [{"project": "scenario-project"}]
