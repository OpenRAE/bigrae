"""Version rollout and semantic metadata must fail before realization."""

from copy import deepcopy

import pytest

from realization.plan.reader import RaesPlanError, parse_plan


def _plan():
    return {
        "kind": "raes_provisioning_plan",
        "contract_version": "raes-provisioning-plan-v2",
        "raes_version": "12.0.0",
        "resources": {},
        "operations": [],
        "realization_authority": [],
        "realization_constraints": [],
        "realization_envelope": None,
        "backend_realization_envelope": None,
        "operation_id": None,
    }


def _semantic_plan():
    plan = _plan()
    address = "provision.node.web"
    payload = {"name": "web", "spec": {"node": {"type": "compute"}, "infrastructure": {}}}
    plan["resources"] = {
        address: {
            "address": address,
            "resource_type": "node",
            "payload": payload,
            "refresh_dependencies": [],
            "ordering_dependencies": [],
        }
    }
    plan["realization_authority"] = [
        {
            "address": address,
            "field_path": "spec.node.resources.cpu",
            "domain": "field-cpu",
            "requirement_kind": "open",
            "payload_pointer": "/spec/node/resources/cpu",
            "mode": "open",
            "source": "authored-leaf",
        }
    ]
    plan["realization_constraints"] = [
        {
            "address": address,
            "field_path": "spec.node.type",
            "concern": "compute-substrate",
            "posture": "open",
            "value_domain": None,
            "governing_scope": "scenario",
            "provenance": "authored",
        }
    ]
    plan["operations"] = [
        {
            "address": address,
            "resource_type": "node",
            "action": "create",
            "payload": deepcopy(payload),
            "refresh_dependencies": [],
            "ordering_dependencies": [],
        }
    ]
    return plan


def test_new_transport_is_accepted():
    assert parse_plan(_plan()).raes_version == "12.0.0"


def test_populated_semantic_metadata_is_accepted():
    parsed = parse_plan(_semantic_plan())
    assert [node.address for node in parsed.nodes] == ["provision.node.web"]


@pytest.mark.parametrize(
    "change,error",
    [
        (lambda row: row.pop("domain"), "domain: missing"),
        (lambda row: row.update(extra="value"), "extra_forbidden"),
        (lambda row: row.update(field_path=""), "field_path"),
        (lambda row: row.update(address="provision.node.missing"), "invalid resource identity"),
        (lambda row: row.update(mode="preferred"), "mode"),
        (lambda row: row.update(source="backend-invented"), "source"),
        (lambda row: row.update(payload_pointer="spec/node"), "payload_pointer"),
        (lambda row: row.update(bounds=[{"minimum": 1}]), "bounds"),
        (lambda row: row.update(provenance={}), "provenance"),
        # RAES 10 recursive constraint carriers are checked by shape (#2712).
        (
            lambda row: row.update(constraint_document={"contract_id": "recursive-realization-constraint-v1"}),
            "recursive",
        ),
        (
            lambda row: row.update(
                constraint_document={"contract_id": "another-contract"}, constraint_binding="sha256:" + "a" * 64
            ),
            "constraint_document",
        ),
        (
            lambda row: row.update(
                constraint_document={"contract_id": "recursive-realization-constraint-v1"}, constraint_binding="md5:1"
            ),
            "constraint_binding",
        ),
        (lambda row: row.update(structure=["not", "a", "mapping"]), "structure"),
    ],
)
def test_authority_rows_fail_closed_for_each_guarded_condition(change, error):
    plan = _semantic_plan()
    change(plan["realization_authority"][0])
    with pytest.raises(RaesPlanError, match=error):
        parse_plan(plan)


def test_authority_rows_accept_a_bound_recursive_constraint():
    """#2712: an exact literal carried as a RAES 10 recursive constraint is admitted."""
    plan = _semantic_plan()
    plan["realization_authority"][0].update(
        constraint_document={
            "contract_id": "recursive-realization-constraint-v1",
            "root": {"presence": "required", "origin": "author", "kind": "literal", "value": "compute"},
        },
        constraint_binding="sha256:" + "b" * 64,
        structure=None,
    )
    assert [node.address for node in parse_plan(plan).nodes] == ["provision.node.web"]


def test_authority_rows_reject_duplicate_resource_field_identity():
    plan = _semantic_plan()
    plan["realization_authority"].append(deepcopy(plan["realization_authority"][0]))
    with pytest.raises(RaesPlanError, match="invalid resource identity"):
        parse_plan(plan)


@pytest.mark.parametrize(
    "change,error",
    [
        (lambda row: row.update(concern="network"), "concern"),
        (lambda row: row.update(address=3), "address"),
        (lambda row: row.update(address="provision.node.missing"), "invalid resource identity"),
        (lambda row: row.update(posture="exact", value_domain=None), "value_domain"),
        (
            lambda row: row.update(posture="exact", value_domain={"kind": "exact", "value": "container"}),
            "value_domain",
        ),
        (
            lambda row: row.update(posture="constrained", value_domain={"kind": "enum", "values": ["container"]}),
            "do not permit",
        ),
        (
            lambda row: row.update(posture="preferred", value_domain={"kind": "exact", "value": "virtual-machine"}),
            "realization_constraints",
        ),
    ],
)
def test_constraint_rows_fail_closed_for_each_guarded_condition(change, error):
    plan = _semantic_plan()
    change(plan["realization_constraints"][0])
    with pytest.raises(RaesPlanError, match=error):
        parse_plan(plan)


def test_constraint_rows_reject_duplicate_resource_identity():
    plan = _semantic_plan()
    plan["realization_constraints"].append(deepcopy(plan["realization_constraints"][0]))
    with pytest.raises(RaesPlanError, match="invalid resource identity"):
        parse_plan(plan)


@pytest.mark.parametrize(
    "posture,value_domain",
    [
        ("exact", {"kind": "exact", "value": "virtual-machine"}),
        ("constrained", {"kind": "enum", "values": ["container", "virtual-machine"]}),
    ],
)
def test_supported_exact_and_constrained_vm_domains_are_accepted(posture, value_domain):
    plan = _semantic_plan()
    plan["realization_constraints"][0].update(posture=posture, value_domain=value_domain)
    assert parse_plan(plan).nodes[0].address == "provision.node.web"


@pytest.mark.parametrize(
    "change,error",
    [
        (lambda plan, row: row.update(address="provision.node.missing"), "unknown resource"),
        (lambda plan, row: row.update(payload={"name": "other"}), "resource payloads"),
        (lambda plan, row: row.update(resource_type="network"), "resource types"),
        (lambda plan, row: row.update(action="update"), "action"),
        (lambda plan, row: row.update(refresh_dependencies={}), "refresh_dependencies"),
        (lambda plan, row: row.update(ordering_dependencies=[1]), "ordering_dependencies"),
        (
            lambda plan, row: row.update(refresh_dependencies=["provision.node.web"]),
            "fresh-create ordering",
        ),
        (
            lambda plan, row: (
                plan["resources"][row["address"]].update(refresh_dependencies=["provision.node.web"]),
                row.update(ordering_dependencies=["provision.node.web"]),
            ),
            "refresh_dependencies",
        ),
        (
            lambda plan, row: row.update(ordering_dependencies=["provision.node.missing"]),
            "complete plan",
        ),
    ],
)
def test_operation_rows_fail_closed_for_each_guarded_condition(change, error):
    plan = _semantic_plan()
    change(plan, plan["operations"][0])
    with pytest.raises(RaesPlanError, match=error):
        parse_plan(plan)


def test_operation_rows_reject_duplicate_resource_identity():
    plan = _semantic_plan()
    plan["operations"].append(deepcopy(plan["operations"][0]))
    with pytest.raises(RaesPlanError, match="duplicate resource identities"):
        parse_plan(plan)


def _selected_carrier():
    digest = "sha256:" + "1" * 64
    configuration_digest = "sha256:" + "2" * 64
    return {
        "schema_version": "realization-envelope/v1",
        "contract_id": "realization-envelope-v1",
        "id": "selected",
        "expression": {},
        "configuration": {"configuration_digest": configuration_digest},
        "concerns": [],
        "digest": digest,
    }, {
        "contract_id": "realization-envelope-v1",
        "envelope_id": "selected",
        "schema_version": "realization-envelope/v1",
        "digest": digest,
        "configuration_digest": configuration_digest,
    }


def test_runtime_selected_carrier_must_match_plan_identity():
    plan = _plan()
    carrier, identity = _selected_carrier()
    plan["backend_realization_envelope"] = carrier
    plan["realization_envelope"] = identity

    assert parse_plan(plan).raes_version == "12.0.0"

    plan["backend_realization_envelope"]["digest"] = "sha256:" + "3" * 64
    with pytest.raises(RaesPlanError, match="diverges"):
        parse_plan(plan)


@pytest.mark.parametrize("field", ["operations", "realization_authority", "realization_constraints"])
@pytest.mark.parametrize("value", [None, {}, "invalid", [False]])
def test_malformed_semantic_metadata_is_not_ignored(field, value):
    plan = _plan()
    plan[field] = value
    with pytest.raises(RaesPlanError, match=field):
        parse_plan(plan)


def test_old_producer_is_cleanup_only_and_input_is_not_rewritten():
    old = {
        "kind": "raes_provisioning_plan",
        "contract_version": "raes-provisioning-plan-v1",
        "raes_version": "2.0.0",
        "resources": {},
    }
    before = deepcopy(old)
    with pytest.raises(RaesPlanError):
        parse_plan(old)
    assert parse_plan(old, cleanup_only=True).raes_version == "2.0.0"
    assert old == before


@pytest.mark.parametrize("version", ["11.0.1", "10.7.2", "10.6.0", "10.2.0", "3.5.0"])
def test_previous_v2_producer_is_cleanup_only_with_current_checks(version):
    old = _plan()
    old["raes_version"] = version
    before = deepcopy(old)
    with pytest.raises(RaesPlanError):
        parse_plan(old)
    assert parse_plan(old, cleanup_only=True).raes_version == version
    assert old == before

    old["realization_authority"] = "invalid"
    with pytest.raises(RaesPlanError, match="realization_authority"):
        parse_plan(old, cleanup_only=True)


@pytest.mark.parametrize(
    "pair",
    [
        ("raes-provisioning-plan-v1", "2.9.0"),
        ("raes-provisioning-plan-v1", "3.5.0"),
        ("raes-provisioning-plan-v2", "3.4.0"),
    ],
)
def test_cleanup_does_not_accept_an_unreviewed_producer(pair):
    old = {
        "kind": "raes_provisioning_plan",
        "contract_version": pair[0],
        "raes_version": pair[1],
        "resources": {},
    }
    with pytest.raises(RaesPlanError):
        parse_plan(old, cleanup_only=True)


def test_old_cleanup_preserves_resource_names_and_public_key_secret_identity():
    old = _plan()
    old.update(contract_version="raes-provisioning-plan-v1", raes_version="2.0.0")
    old["resources"] = {
        "provision.node.web": {
            "address": "provision.node.web",
            "domain": "provisioning",
            "resource_type": "node",
            "payload": {"os_family": "linux", "spec": {"node": {"type": "vm"}}},
        },
        "provision.account.login": {
            "address": "provision.account.login",
            "domain": "provisioning",
            "resource_type": "account-placement",
            "payload": {
                "target_address": "provision.node.web",
                "spec": {"username": "operator", "auth_method": "publickey"},
            },
        },
    }
    before = deepcopy(old)
    view = parse_plan(old, cleanup_only=True)
    assert view.nodes[0].name == "web"
    assert view.accounts[0].auth_method == "key"
    assert view.raes_version == "2.0.0"
    assert old == before


@pytest.mark.parametrize(
    "divergent",
    [
        {"name": " web", "spec": {"node": {"type": "compute"}, "infrastructure": {}}},
        {"name": "web", "count": None, "spec": {"node": {"type": "compute"}, "infrastructure": {}}},
        {"name": "web", "spec": {"node": {"type": "compute"}, "infrastructure": {}, "extra": None}},
    ],
)
def test_operation_payload_equality_is_not_hidden_by_normalization(divergent):
    plan = _semantic_plan()
    plan["operations"][0]["payload"] = divergent
    with pytest.raises(RaesPlanError, match="operations diverge from resource payloads"):
        parse_plan(plan)


def test_operation_payload_equality_is_type_exact():
    """core-F1: a boolean never equals the integer it compares equal to in Python."""
    plan = _semantic_plan()
    plan["resources"]["provision.node.web"]["payload"]["count"] = 1
    plan["operations"][0]["payload"]["count"] = True
    with pytest.raises(RaesPlanError, match="operations diverge from resource payloads"):
        parse_plan(plan)


def test_explicit_null_resource_ordering_does_not_match_an_empty_operation_list():
    """core-F1: an explicit null ordering list stays distinct from omission."""
    plan = _semantic_plan()
    plan["resources"]["provision.node.web"]["ordering_dependencies"] = None
    with pytest.raises(RaesPlanError, match="ordering_dependencies diverge"):
        parse_plan(plan)
