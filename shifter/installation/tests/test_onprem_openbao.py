"""Dedicated OpenBao contract and release schema tests using synthetic inputs."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import jsonschema
import pytest
import yaml

from installation.errors import InstallationConfigError
from installation.loader import validate_root_config_data
from installation.onprem_release import OnpremReleaseManifest, parse_release_manifest, render_release_manifest
from installation.publication import build_contract_artifact, check_publication, serialize_artifact
from installation.registry import get_backend_bundle


@pytest.fixture
def openbao_config(examples_dir: Path) -> dict[str, object]:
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
    value["settings"]["openbao"] = {
        "data_size_gib": 16,
        "audit_size_gib": 8,
        "jwt_audience": "https://openbao.bigrae.internal",
        "token_ttl_seconds": 900,
        "token_max_ttl_seconds": 3600,
        "kv_max_versions": 4,
        "pki": {
            "intermediate_common_name": "BigRAE Dedicated Intermediate Authority",
            "intermediate_ttl_hours": 26280,
            "leaf_ttl_hours": 720,
            "leaf_max_ttl_hours": 2160,
            "renew_before_hours": 168,
            "overlap_hours": 48,
            "roles": [
                {
                    "name": "postgresql-server",
                    "allowed_dns_names": [
                        "pg-rw.shifter-platform.svc",
                        "pg-rw.shifter-platform.svc.cluster.local",
                    ],
                    "allowed_ip_sans": ["10.41.0.20"],
                    "server_flag": True,
                    "client_flag": False,
                },
                {
                    "name": "messaging-server",
                    "allowed_dns_names": ["rabbitmq.shifter-platform.svc.cluster.local"],
                    "allowed_ip_sans": [],
                    "server_flag": True,
                    "client_flag": True,
                },
            ],
        },
        "jwt_roles": [
            {
                "name": "database-operator",
                "namespace": "shifter-platform",
                "service_account": "postgresql-cert-manager",
                "kv_read_duties": ["postgresql"],
                "pki_issue_roles": ["postgresql-server"],
            },
            {
                "name": "messaging-runtime",
                "namespace": "shifter-platform",
                "service_account": "rabbitmq-server",
                "kv_read_duties": ["rabbitmq", "redis"],
                "pki_issue_roles": ["messaging-server"],
            },
        ],
    }
    return value


def test_openbao_settings_validate_and_match_published_contract(openbao_config: dict[str, object]) -> None:
    config = validate_root_config_data(openbao_config)
    assert config.settings["openbao"]["jwt_audience"] == "https://openbao.bigrae.internal"
    bundle = get_backend_bundle("onprem")
    assert bundle is not None
    normalized = bundle.validate_settings(openbao_config["settings"])
    schema = build_contract_artifact()["backends"]["onprem"]["settings_schema"]
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(normalized)
    assert not check_publication()


def test_openbao_requires_foundation_bindings(openbao_config: dict[str, object]) -> None:
    del openbao_config["settings"]["foundation"]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(openbao_config)


@pytest.mark.parametrize(
    "audience",
    [
        "api",
        "kubernetes.default.svc",
        "https://kubernetes.default.svc",
        "https://kubernetes.default.svc.cluster.local",
        "https://kubernetes.default.svc/",
        "bad audience",
    ],
)
def test_openbao_refuses_kubernetes_api_or_malformed_jwt_audience(
    openbao_config: dict[str, object], audience: str
) -> None:
    openbao_config["settings"]["openbao"]["jwt_audience"] = audience  # type: ignore[index]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(openbao_config)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("data_size_gib", 3),
        ("data_size_gib", True),
        ("audit_size_gib", 1),
        ("token_ttl_seconds", 30),
        ("token_max_ttl_seconds", 600),
        ("kv_max_versions", 1),
        ("kv_max_versions", 32),
        ("unknown_escape_hatch", "sensitive-sentinel"),
    ],
)
def test_openbao_refuses_unsafe_top_level_bounds_and_sanitizes_errors(
    openbao_config: dict[str, object], field: str, value: object
) -> None:
    openbao_config["settings"]["openbao"][field] = value  # type: ignore[index]
    with pytest.raises(InstallationConfigError) as exc:
        validate_root_config_data(openbao_config)
    assert "sensitive-sentinel" not in str(exc.value)


@pytest.mark.parametrize(
    ("mutator",),
    [
        (lambda pki: pki.update(leaf_ttl_hours=3000),),
        (lambda pki: pki.update(intermediate_ttl_hours=2160),),
        (lambda pki: pki.update(renew_before_hours=720),),
        (lambda pki: pki.update(overlap_hours=200),),
        (lambda pki: pki["roles"][0].update(allowed_dns_names=["*.shifter-platform.svc"]),),
        (lambda pki: pki["roles"][0].update(allowed_dns_names=["-bad.svc"]),),
        (lambda pki: pki["roles"][0].update(allowed_ip_sans=["198.51.100.10"]),),
        (lambda pki: pki["roles"][0].update(allowed_ip_sans=["203.0.113.20"]),),
        (lambda pki: pki["roles"][0].update(allowed_dns_names=["dup.svc.local", "dup.svc.local"]),),
        (lambda pki: pki["roles"][0].update(allowed_ip_sans=["10.41.0.20", "10.41.0.20"]),),
        (lambda pki: pki["roles"][0].update(server_flag=False, client_flag=False),),
        (lambda pki: pki["roles"].append(deepcopy(pki["roles"][0])),),
    ],
)
def test_openbao_refuses_unsafe_pki_lifetimes_wildcards_or_untrusted_sans(
    openbao_config: dict[str, object], mutator: object
) -> None:
    mutator(openbao_config["settings"]["openbao"]["pki"])  # type: ignore[index, operator]
    with pytest.raises(InstallationConfigError) as exc:
        validate_root_config_data(openbao_config)
    assert "Extra inputs are not permitted" not in str(exc.value)
    assert any(issue.path.startswith("settings") for issue in exc.value.issues)


@pytest.mark.parametrize(
    ("mutator",),
    [
        (lambda roles: roles[0].update(name="foundation-operator"),),
        (lambda roles: roles[0].update(service_account="default"),),
        (lambda roles: roles[0].update(namespace="kube-system"),),
        (lambda roles: roles[0].update(namespace="bigrae-system"),),
        (lambda roles: roles[0].update(namespace="bigrae-openbao"),),
        (lambda roles: roles[0].update(kv_read_duties=[], pki_issue_roles=[]),),
        (lambda roles: roles[0].update(kv_read_duties=["postgresql", "postgresql"]),),
        (lambda roles: roles[0].update(pki_issue_roles=["postgresql-server", "postgresql-server"]),),
        (lambda roles: roles[0].update(pki_issue_roles=["undeclared-role"]),),
        (lambda roles: roles[0].update(kv_read_duties=["../secret"]),),
        (lambda roles: roles.append({**deepcopy(roles[0]), "name": "duplicate-subject"}),),
        (lambda roles: roles.append({**deepcopy(roles[0]), "service_account": "another-sa"}),),
    ],
)
def test_openbao_refuses_broad_or_conflicting_jwt_roles(openbao_config: dict[str, object], mutator: object) -> None:
    mutator(openbao_config["settings"]["openbao"]["jwt_roles"])  # type: ignore[index, operator]
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(openbao_config)


def test_release_manifest_accepts_openbao_artifacts_and_matches_published_schema(examples_dir: Path) -> None:
    manifest_payload = json.loads((examples_dir / "onprem-release.json").read_text())
    pin = {
        "version": "2.7.3",
        "origin": "https://releases.example.invalid/openbao-artifact",
        "architecture": "amd64",
        "digest": "sha256:" + "c" * 64,
    }
    manifest_payload["openbao"] = {
        "image_archive": deepcopy(pin),
        "configuration": deepcopy(pin),
    }
    manifest = parse_release_manifest(json.dumps(manifest_payload))
    assert manifest.openbao is not None
    assert manifest.openbao.image_archive.version == "2.7.3"
    assert json.loads(render_release_manifest(manifest)) == manifest_payload

    schema_path = examples_dir.parent / "published_contract/onprem-release.schema.json"
    assert schema_path.read_text() == serialize_artifact(OnpremReleaseManifest.model_json_schema())
    jsonschema.Draft202012Validator(json.loads(schema_path.read_text())).validate(manifest_payload)

    bad_payload = deepcopy(manifest_payload)
    bad_payload["openbao"]["extra"] = "sensitive-sentinel"
    with pytest.raises(InstallationConfigError) as exc:
        parse_release_manifest(json.dumps(bad_payload))
    assert "sensitive-sentinel" not in str(exc.value)
