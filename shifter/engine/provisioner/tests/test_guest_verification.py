"""Every range backend runs one guest verification sequence in a fixed order (#2870)."""

from dataclasses import replace

import pytest

from realization.guest import GuestVerificationOps, verify_realized_guests
from realization.plan.reader import RaesPlanContent
from tests.test_raes_gcp_apply import _plan_with_domain

_SOURCE = RaesPlanContent("kit", "file", "node.member", address="content.kit", path="/opt/kit", source_name="kit")
_OUTPUTS = [{"uuid": "node.member#0"}]
_OS = [{"instance_key": "node.member#0", "family": "windows", "distribution": "windows", "version": "2022"}]


def _ops(order: list[str], **overrides) -> GuestVerificationOps:
    def step(name, result=None):
        return lambda *_args, **_kwargs: order.append(name) or result

    ops = GuestVerificationOps(
        directory_realizer=step("directory"),
        directory_secret_ops=object(),
        content_delivery_realizer=step("content"),
        composition_verifier=step("composition", frozenset()),
        operating_system_observer=step("os", _OS),
        host_readiness_verifier=step("readiness"),
        observe_substrates=step("substrate", [{"instance_key": "node.member#0", "value": "virtual-machine"}]),
        runtime_plugin=step("plugin"),
    )
    return replace(ops, **overrides)


@pytest.fixture
def order(monkeypatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(
        "realization.guest.verification.observe_participant_host_keys",
        lambda *_args, **_kwargs: calls.append("host_keys"),
    )
    monkeypatch.setattr("realization.guest.verification.validate_operating_systems", lambda *_args: None)
    return calls


def test_the_sequence_runs_each_step_once_in_order(order):
    plan = replace(_plan_with_domain(), content=(_SOURCE,))

    result = verify_realized_guests(7, plan, _OUTPUTS, [], _ops(order))

    assert order == ["directory", "content", "plugin", "readiness", "host_keys", "composition", "os", "substrate"]
    assert result == {
        "composition_verified_addresses": ["account.admin", "account.service", "content.kit"],
        "operating_systems": _OS,
        "compute_substrates": [{"instance_key": "node.member#0", "value": "virtual-machine"}],
    }


def test_a_plan_without_directory_content_or_plugin_skips_those_steps(order):
    plan = replace(_plan_with_domain(), domains=(), accounts=())

    verify_realized_guests(7, plan, _OUTPUTS, None, _ops(order, runtime_plugin=None))

    assert order == ["readiness", "host_keys", "composition", "os", "substrate"]


def test_incomplete_composition_proof_fails_after_every_observation(order):
    unproven = replace(_SOURCE, address="content.unproven", source_name=None)
    plan = replace(_plan_with_domain(), content=(_SOURCE, unproven))

    with pytest.raises(ValueError, match="coverage is incomplete"):
        verify_realized_guests(7, plan, _OUTPUTS, [], _ops(order))

    assert order[-1] == "substrate"
