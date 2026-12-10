from __future__ import annotations

import pytest

from cms.post_deploy_smoke.probe import probe_ssh_endpoint
from cms.post_deploy_smoke.smoke_runner import select_probe_target
from cms.post_deploy_smoke.variants import VARIANTS, parse_variant, scenario_id_for


def test_parse_variant_linux() -> None:
    variant = parse_variant("linux")
    assert variant.scenario_id == "smoke-linux"
    assert variant.primary_protocol == "ssh"
    assert variant.probe_target_node == "attacker"


def test_scenario_id_for_aws_uses_portable_linux_variant() -> None:
    # AWS EC2 ranges use portable addressing; the linux smoke resolves to the
    # portable smoke-linux-aws pack there, and to the authored smoke-linux on GCP.
    linux = parse_variant("linux")
    assert scenario_id_for(linux, "aws") == "smoke-linux-aws"
    assert scenario_id_for(linux, "gcp") == "smoke-linux"
    # A variant with no AWS override falls through unchanged on every backend.
    windows = parse_variant("windows")
    assert scenario_id_for(windows, "aws") == "smoke-windows"
    assert scenario_id_for(windows, "gcp") == "smoke-windows"


def test_parse_variant_windows() -> None:
    variant = parse_variant("windows")
    assert variant.scenario_id == "smoke-windows"
    assert variant.primary_protocol == "rdp"
    assert variant.probe_target_node == "victim"


def test_variants_require_no_agent() -> None:
    # The smoke is platform-only: no variant carries an agent requirement.
    for variant in VARIANTS.values():
        assert not hasattr(variant, "required_agent_keys")


def test_probe_ssh_failure() -> None:
    with pytest.raises(RuntimeError, match="SSH endpoint unreachable"):
        probe_ssh_endpoint("10.0.0.1", 22, connect_fn=lambda _h, _p, _t: False)


def test_parse_variant_unknown() -> None:
    with pytest.raises(ValueError, match="unknown smoke variant"):
        parse_variant("bogus")


def test_select_probe_target_linux_ssh_attacker() -> None:
    instances = {"attacker": "attacker-1", "victim": "victim-1"}
    assert select_probe_target(VARIANTS["linux"], instances) == ("ssh", "attacker-1")


def test_select_probe_target_windows_rdp_victim() -> None:
    instances = {"attacker": "a", "victim": "w"}
    assert select_probe_target(VARIANTS["windows"], instances) == ("rdp", "w")


def test_select_probe_target_missing_node_raises() -> None:
    with pytest.raises(ValueError, match="expected a 'attacker' node"):
        select_probe_target(VARIANTS["linux"], {"victim": "v"})
