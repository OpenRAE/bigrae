"""Behavioral contract tests; all host and artifact identities are synthetic."""

from __future__ import annotations

import json
import traceback
from pathlib import Path

import jsonschema
import pytest

from installation import cli
from installation.contract import BackendMaturity
from installation.errors import InstallationConfigError
from installation.loader import validate_root_config_data
from installation.publication import build_contract_artifact, validate_published_bundle
from installation.registry import get_backend_bundle


def host(name, address, **extra):
    return {
        "name": name,
        "hardware_id": f"synthetic-{name}",
        "management_address": address,
        "ssh_host_key_sha256": "SHA256:" + "A" * 43,
        "boot_disk_serial": f"{name}-boot",
        **extra,
    }


@pytest.fixture
def onprem_config():
    platform = [host(f"platform-{i}", f"192.0.2.{i}", data_disk_serial=f"platform-{i}-data") for i in range(1, 4)]
    range_host = host(
        "range-1",
        "192.0.2.4",
        data_disk_serials=["range-1-data-a", "range-1-data-b"],
        vcpu_limit=16,
        memory_gib_limit=64,
        range_limit=2,
        network_slot_limit=8,
    )
    backup = host("backup-1", "192.0.2.5", data_disk_serial="backup-1-data")
    return {
        "backend": "onprem",
        "deployment": {"name": "synthetic", "domain": "portal.example.invalid", "profile": "dedicated"},
        "secrets": {"operator_ssh_key": "env:INSTALL_SSH_KEY", "recovery_material": "prompt"},
        "settings": {
            "inventory": {"platform_hosts": platform, "range_hosts": [range_host], "backup_host": backup},
            "network": {
                "management_cidr": "192.0.2.0/28",
                "platform_cidr": "192.0.2.16/28",
                "participant_cidr": "198.51.100.0/24",
                "range_transit_cidr": "203.0.113.0/24",
                "pod_cidr": "10.40.0.0/16",
                "service_cidr": "10.41.0.0/16",
                "platform_vip": "192.0.2.17",
                "range_pool_start": "203.0.113.10",
                "range_pool_end": "203.0.113.100",
            },
            "ca_bundle_ref": "file:trust/installation-ca.pem",
            "release_manifest_digest": "sha256:" + "a" * 64,
            "release_trust": {"github_repository_id": "123456", "github_owner_id": "654321"},
        },
    }


def test_contract_recognition_has_no_execution_authority(onprem_config):
    config = validate_root_config_data(onprem_config)
    assert config.backend == "onprem"
    bundle = get_backend_bundle("onprem")
    assert bundle.maturity is BackendMaturity.EXPERIMENTAL
    assert bundle.supported_profiles == frozenset({"dedicated"})
    assert not bundle.capabilities
    assert bundle.deploy is bundle.teardown is None
    assert not bundle.generated_outputs
    assert not bundle.health_checks
    record = build_contract_artifact()["backends"]["onprem"]
    assert not validate_published_bundle(record)
    assert record["settings_schema"]["additionalProperties"] is False


@pytest.mark.parametrize("profile", ["dev", "prod", "proof"])
def test_other_profiles_refused(onprem_config, profile):
    onprem_config["deployment"]["profile"] = profile
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(onprem_config)


@pytest.mark.parametrize(
    "path,value",
    [
        (("inventory", "platform_hosts"), []),
        (("inventory", "range_hosts"), []),
        (("inventory", "range_hosts", 0, "vcpu_limit"), True),
        (("inventory", "range_hosts", 0, "memory_gib_limit"), 0),
        (("network", "platform_vip"), "2001:db8::1"),
        (("network", "platform_vip"), 3221226001),
        (("network", "management_cidr"), "2001:db8::/64"),
        (("ca_bundle_ref",), "https://user:password@example.invalid/ca"),
        (("inventory", "platform_hosts", 0, "ssh_host_key_sha256"), "ignore"),
        (("inventory", "platform_hosts", 0, "password"), "sensitive-sentinel"),
    ],
)
def test_structural_python_and_published_schema_parity(onprem_config, path, value):
    target = onprem_config["settings"]
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    bundle = get_backend_bundle("onprem")
    assert bundle is not None, "onprem contract must be registered"
    assert bundle.settings_issues(onprem_config["settings"])
    schema = build_contract_artifact()["backends"]["onprem"]["settings_schema"]
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    assert list(validator.iter_errors(onprem_config["settings"]))


@pytest.mark.parametrize(
    "path,value",
    [
        (("inventory", "backup_host", "hardware_id"), "synthetic-platform-1"),
        (("inventory", "backup_host", "management_address"), "192.0.2.1"),
        (("inventory", "backup_host", "name"), "platform-1"),
        (("inventory", "range_hosts", 0, "data_disk_serials"), ["range-1-boot", "other"]),
        (("inventory", "platform_hosts", 0, "data_disk_serial"), "platform-1-boot"),
        (("inventory", "backup_host", "data_disk_serial"), "backup-1-boot"),
        (("inventory", "range_hosts", 0, "data_disk_serials"), ["same", "same"]),
        (("network", "participant_cidr"), "192.0.2.0/24"),
        (("network", "platform_vip"), "192.0.2.16"),
        (("network", "platform_vip"), "192.0.2.31"),
        (("network", "platform_vip"), "192.0.2.5"),
        (("network", "range_pool_start"), "192.0.2.10"),
        (("network", "range_pool_end"), "203.0.113.255"),
        (("network", "range_pool_start"), "203.0.113.101"),
        (("inventory", "backup_host", "management_address"), "198.51.100.1"),
        (("network", "management_cidr"), "192.0.2.7/28"),
        (("inventory", "backup_host", "management_address"), "192.0.2.0"),
    ],
)
def test_semantic_ownership_and_network_refusal(onprem_config, path, value):
    target = onprem_config["settings"]
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(onprem_config)


@pytest.mark.parametrize(
    "reference", ["raw-value", "https://user:password@example.invalid/key", "-----BEGIN KEY-----", "env:KEY\nvalue"]
)
def test_secret_payload_refusal(onprem_config, reference):
    onprem_config["secrets"]["operator_ssh_key"] = reference
    with pytest.raises(InstallationConfigError) as error:
        validate_root_config_data(onprem_config)
    assert reference not in str(error.value)


def test_recovery_material_cannot_depend_on_the_cluster_secret_store(onprem_config):
    onprem_config["secrets"]["recovery_material"] = "openbao:secret/recovery"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(onprem_config)


def test_root_level_reference_filename_is_valid(onprem_config):
    onprem_config["secrets"]["operator_ssh_key"] = "file:operator-key.pem"
    validate_root_config_data(onprem_config)


def test_reserved_virtual_ip_is_rejected(onprem_config):
    onprem_config["settings"]["network"]["platform_cidr"] = "240.0.0.0/24"
    onprem_config["settings"]["network"]["platform_vip"] = "240.0.0.1"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(onprem_config)


def test_unknown_nested_key_is_not_a_diagnostic(onprem_config, write_config, capsys):
    sentinel = "private-diagnostic-sentinel"
    onprem_config["settings"]["inventory"]["platform_hosts"][0][sentinel] = sentinel
    path = write_config(onprem_config)
    assert cli.main(["validate", str(path)]) == 1
    output = capsys.readouterr()
    assert sentinel not in output.out + output.err
    assert cli.main(["doctor", str(path), "--json"]) == 1
    assert sentinel not in capsys.readouterr().out


def test_synthetic_examples_use_canonical_loader():
    from installation.loader import load_root_config
    from installation.onprem_release import parse_release_manifest, render_release_manifest

    root = Path(__file__).resolve().parents[1]
    config = load_root_config(root / "examples/onprem.yaml")
    text = (root / "examples/onprem-release.json").read_text()
    manifest = parse_release_manifest(text)
    assert render_release_manifest(manifest) == text
    import hashlib

    assert config.settings["release_manifest_digest"] == "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def test_valid_settings_schema_parity(onprem_config):
    bundle = get_backend_bundle("onprem")
    assert bundle is not None
    normalized = bundle.validate_settings(onprem_config["settings"])
    assert json.loads(json.dumps(normalized)) == normalized
    schema = build_contract_artifact()["backends"]["onprem"]["settings_schema"]
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(normalized)


@pytest.mark.parametrize("surface", ["root-key", "secret-key", "nested-key", "duplicate", "tag", "domain"])
def test_root_diagnostics_do_not_repeat_untrusted_text(onprem_config, write_config, surface):
    from installation.loader import load_root_config

    sentinel = "private-diagnostic-sentinel"
    if surface == "root-key":
        onprem_config[sentinel] = True
    elif surface == "secret-key":
        onprem_config["secrets"][sentinel] = "prompt"
    elif surface == "nested-key":
        onprem_config["settings"]["inventory"]["backup_host"][sentinel] = sentinel
    elif surface == "domain":
        onprem_config["deployment"]["domain"] = "_" + sentinel + ".example.invalid"
    if surface == "duplicate":
        path = write_config(raw=f"{sentinel}: first\n{sentinel}: second\n")
    elif surface == "tag":
        path = write_config(raw=f"value: !{sentinel} test\n")
    else:
        path = write_config(onprem_config)
    with pytest.raises(InstallationConfigError) as error:
        load_root_config(path)
    assert sentinel not in str(error.value)
    assert sentinel not in "".join(traceback.format_exception(error.value))


def test_non_string_keys_are_not_diagnostic_locations(onprem_config):
    key = 12345678901234567890
    onprem_config["settings"][key] = "synthetic"
    with pytest.raises(InstallationConfigError) as error:
        validate_root_config_data(onprem_config)
    assert str(key) not in str(error.value)


def test_doctor_checks_the_selected_root_file(onprem_config, write_config):
    from installation.doctor import CommandOutcome, DoctorProbes, run_doctor

    path = write_config(onprem_config, name="bigrae.yaml")
    commands = []

    def check_requested_config(argv, cwd):
        commands.append(argv)
        return CommandOutcome(returncode=0 if Path(argv[-1]).resolve() == path.resolve() else 1)

    report = run_doctor(path, probes=DoctorProbes(tool_probe=lambda name: True, command_runner=check_requested_config))
    assert commands
    assert report.ok
