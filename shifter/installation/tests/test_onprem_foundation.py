"""Foundation input tests use the published synthetic host inventory."""

from __future__ import annotations

from copy import deepcopy

import pytest
import yaml

from installation.errors import InstallationConfigError
from installation.loader import validate_root_config_data


@pytest.fixture
def foundation_config(examples_dir):
    value = yaml.safe_load((examples_dir / "onprem.yaml").read_text())
    for index, host in enumerate(value["settings"]["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    value["settings"]["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    return value


def test_foundation_binds_typed_platform_inputs(foundation_config):
    config = validate_root_config_data(foundation_config)
    assert config.settings["foundation"]["operator_user"] == "installer"
    assert config.settings["inventory"]["platform_hosts"][0]["platform_address"] == "192.0.2.18"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("platform_address", "192.0.2.1"),
        ("platform_address", "192.0.2.17"),
        ("platform_address", "192.0.2.31"),
        ("platform_interface", "eth0;id"),
        ("platform_interface", "{{ lookup('env', 'HOME') }}"),
        ("name", "Platform_One"),
    ],
)
def test_foundation_refuses_unsafe_host_bindings(foundation_config, field, value):
    foundation_config["settings"]["inventory"]["platform_hosts"][0][field] = value
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(foundation_config)


def test_foundation_requires_all_three_platform_bindings(foundation_config):
    del foundation_config["settings"]["inventory"]["platform_hosts"][1]["platform_address"]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(foundation_config)


def test_foundation_refuses_duplicate_platform_addresses(foundation_config):
    hosts = foundation_config["settings"]["inventory"]["platform_hosts"]
    hosts[1]["platform_address"] = hosts[0]["platform_address"]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(foundation_config)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("operator_user", "-oProxyCommand=id"),
        ("operator_user", "root"),
        ("operator_cidrs", ["0.0.0.0/0"]),
        ("operator_cidrs", ["198.51.100.0/24"]),
        ("dns_servers", ["198.51.100.1"]),
        ("time_servers", ["203.0.113.1"]),
        ("dns_servers", []),
        ("time_servers", []),
        ("mtu", True),
        ("mtu", 1279),
        ("extra_args", "{{ bad }}"),
    ],
)
def test_foundation_refuses_unsafe_authority(foundation_config, field, value):
    foundation_config["settings"]["foundation"][field] = value
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(foundation_config)


def test_contract_only_example_still_valid(examples_dir):
    value = yaml.safe_load((examples_dir / "onprem.yaml").read_text())
    original = deepcopy(value)
    validate_root_config_data(value)
    assert value == original


@pytest.mark.parametrize(("field", "value"), [("service_cidr", "10.41.0.0/30"), ("pod_cidr", "10.40.0.0/24")])
def test_foundation_networks_fit_the_supplied_three_node_defaults(foundation_config, field, value):
    foundation_config["settings"]["network"][field] = value
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(foundation_config)
