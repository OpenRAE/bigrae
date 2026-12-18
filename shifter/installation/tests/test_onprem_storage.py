"""Storage contract tests use synthetic host, endpoint, and artifact identities."""

from __future__ import annotations

import copy
import json

import jsonschema
import pytest
import yaml

from installation.errors import InstallationConfigError
from installation.loader import validate_root_config_data
from installation.publication import build_contract_artifact, check_publication
from installation.registry import get_backend_bundle


@pytest.fixture
def storage_config(examples_dir):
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
    value["settings"]["storage"] = {
        "rgw_hostname": "objects.example.invalid",
        "rgw_tls_cert_ref": "file:trust/rgw-cert.pem",
        "rgw_tls_key_ref": "file:trust/rgw-key.pem",
        "block_pool_quota_gib": 128,
        "object_pool_quota_gib": 64,
        "nearfull_percent": 80,
        "backfillfull_percent": 85,
        "full_percent": 90,
        "buckets": [
            {"duty": "uploads", "name": "synthetic-uploads", "max_size_gib": 16, "max_objects": 10000},
            {"duty": "artifacts", "name": "synthetic-artifacts", "max_size_gib": 32, "max_objects": 5000},
        ],
    }
    return value


def test_storage_binds_typed_quotas_references_and_published_schema(storage_config):
    config = validate_root_config_data(storage_config)
    assert config.settings["storage"]["rgw_hostname"] == "objects.example.invalid"
    assert len(config.settings["storage"]["buckets"]) == 2
    bundle = get_backend_bundle("onprem")
    assert bundle is not None
    normalized = bundle.validate_settings(storage_config["settings"])
    schema = build_contract_artifact()["backends"]["onprem"]["settings_schema"]
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(normalized)
    assert not check_publication()


def test_storage_requires_explicit_foundation_bindings(storage_config):
    del storage_config["settings"]["foundation"]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(storage_config)


def test_storage_refuses_rgw_hostname_matching_application_domain(storage_config):
    storage_config["settings"]["storage"]["rgw_hostname"] = storage_config["deployment"]["domain"]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(storage_config)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("rgw_hostname", "192.0.2.25"),
        ("rgw_hostname", "UPPER.example.invalid"),
        ("rgw_hostname", "singlelabel"),
        ("rgw_hostname", "bad.123"),
        ("rgw_tls_cert_ref", "-----BEGIN CERTIFICATE-----"),
        ("rgw_tls_key_ref", "openbao:secret/rgw"),
        ("rgw_tls_key_ref", "file:trust/rgw-cert.pem"),
        ("rgw_tls_cert_ref", "file:trust/installation-ca.pem"),
        ("block_pool_quota_gib", 0),
        ("block_pool_quota_gib", True),
        ("nearfull_percent", 85),
        ("backfillfull_percent", 90),
        ("full_percent", 96),
        ("buckets", []),
        ("unknown_chart_values", {"privileged": True}),
    ],
)
def test_storage_refuses_unsafe_or_unordered_inputs(storage_config, field, value):
    storage_config["settings"]["storage"][field] = value
    with pytest.raises(InstallationConfigError) as error:
        validate_root_config_data(storage_config)
    assert "privileged" not in str(error.value)


def test_storage_refuses_duplicate_bucket_duties_names_or_overbudget_quotas(storage_config):
    duplicate_duty = copy.deepcopy(storage_config)
    duplicate_duty["settings"]["storage"]["buckets"][1]["duty"] = "uploads"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(duplicate_duty)

    duplicate_name = copy.deepcopy(storage_config)
    duplicate_name["settings"]["storage"]["buckets"][1]["name"] = "synthetic-uploads"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(duplicate_name)

    ip_bucket = copy.deepcopy(storage_config)
    ip_bucket["settings"]["storage"]["buckets"][0]["name"] = "192-0-2-10"
    assert validate_root_config_data(ip_bucket)
    bad_bucket = copy.deepcopy(storage_config)
    bad_bucket["settings"]["storage"]["buckets"][0]["name"] = "Bad_Bucket"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(bad_bucket)

    over_budget = copy.deepcopy(storage_config)
    over_budget["settings"]["storage"]["buckets"][1]["max_size_gib"] = 60
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(over_budget)

    for valid_duty in ("a", "image-cache", "s3-v2", "a" + "b" * 31):
        accepted = copy.deepcopy(storage_config)
        accepted["settings"]["storage"]["buckets"][0]["duty"] = valid_duty
        assert validate_root_config_data(accepted)

    for invalid_duty in ("image_cache", "uploads-", "-uploads", "1uploads", "Uploads", "a" + "b" * 32):
        rejected = copy.deepcopy(storage_config)
        rejected["settings"]["storage"]["buckets"][0]["duty"] = invalid_duty
        with pytest.raises(InstallationConfigError):
            validate_root_config_data(rejected)


def test_release_manifest_accepts_complete_storage_artifacts_and_rejects_unknown_fields(examples_dir):
    from installation.onprem_release import OnpremReleaseManifest, parse_release_manifest, render_release_manifest

    data = json.loads((examples_dir / "onprem-release.json").read_text())
    pin = data["components"]["rook"]
    data["storage"] = {
        "rook_chart": copy.deepcopy(pin),
        "storage_images": copy.deepcopy(pin),
        "storage_configuration": copy.deepcopy(pin),
    }
    manifest = parse_release_manifest(json.dumps(data))
    assert manifest.storage is not None
    assert json.loads(render_release_manifest(manifest)) == data
    jsonschema.Draft202012Validator(OnpremReleaseManifest.model_json_schema()).validate(data)

    bad = copy.deepcopy(data)
    bad["storage"]["extra_pin"] = copy.deepcopy(pin)
    with pytest.raises(InstallationConfigError):
        parse_release_manifest(json.dumps(bad))
