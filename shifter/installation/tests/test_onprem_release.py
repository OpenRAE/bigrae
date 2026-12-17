"""Synthetic release pins establish schema behavior, never qualified support."""

import copy
import json
from pathlib import Path

import jsonschema
import pytest

from installation.errors import InstallationConfigError


def manifest_data():
    names = (
        "platform_os",
        "range_os",
        "backup_os",
        "proxmox",
        "ansible",
        "rke2",
        "cilium",
        "kube_vip",
        "traefik",
        "rook",
        "ceph",
        "cloudnative_pg",
        "postgresql",
        "rabbitmq",
        "redis",
        "openbao",
        "keycloak",
        "openfga",
        "registry",
        "restic",
        "rest_server",
        "prometheus",
        "alertmanager",
        "application_chart",
        "portal",
        "provisioner",
        "guacd",
        "guacamole_client",
    )
    pin = {
        "version": "1.0.0",
        "origin": "https://releases.example.invalid/synthetic",
        "architecture": "amd64",
        "digest": "sha256:" + "a" * 64,
    }
    return {
        "schema": "bigrae.onprem-release.v1",
        "version": "0.0.0",
        "source_revision": "a" * 40,
        "backend": "onprem",
        "profile": "dedicated",
        "components": {name: copy.deepcopy(pin) for name in names},
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", "latest"),
        ("version", ">=1.0"),
        ("digest", "sha256:abc"),
        ("origin", "https://user:password@example.invalid/image"),
        ("architecture", "unknown"),
        ("sensitive-sentinel", "sensitive-sentinel"),
    ],
)
def test_pins_rejected_by_parser_and_published_schema(field, value):
    from installation.onprem_release import OnpremReleaseManifest, parse_release_manifest

    data = manifest_data()
    data["components"]["proxmox"][field] = value
    with pytest.raises(InstallationConfigError) as error:
        parse_release_manifest(json.dumps(data))
    assert "sensitive-sentinel" not in str(error.value)
    validator = jsonschema.Draft202012Validator(OnpremReleaseManifest.model_json_schema())
    assert list(validator.iter_errors(data))


def test_native_package_version_and_canonical_roundtrip():
    from installation.onprem_release import parse_release_manifest, render_release_manifest

    data = manifest_data()
    data["components"]["proxmox"]["version"] = "2:9.1.1-1+deb13u1"
    manifest = parse_release_manifest(json.dumps(data))
    assert json.loads(render_release_manifest(manifest)) == data


@pytest.mark.parametrize("data", ["not-json sensitive-sentinel", "[]", '{"sensitive-sentinel":true}'])
def test_manifest_diagnostics_are_sanitized(data):
    from installation.onprem_release import parse_release_manifest

    with pytest.raises(InstallationConfigError) as error:
        parse_release_manifest(data)
    assert "sensitive-sentinel" not in str(error.value)


def test_complete_stack_required():
    from installation.onprem_release import parse_release_manifest

    data = manifest_data()
    del data["components"]["openbao"]
    with pytest.raises(InstallationConfigError):
        parse_release_manifest(json.dumps(data))


def test_published_release_schema_matches_canonical_model():
    from installation.onprem_release import OnpremReleaseManifest
    from installation.publication import serialize_artifact

    path = Path(__file__).resolve().parents[1] / "published_contract/onprem-release.schema.json"
    assert path.read_text() == serialize_artifact(OnpremReleaseManifest.model_json_schema())


@pytest.mark.parametrize("key", ["version", "private-sentinel"])
def test_duplicate_json_keys_are_rejected_without_repeating_the_key(key):
    from installation.onprem_release import parse_release_manifest

    text = json.dumps(manifest_data())
    text = "{" + json.dumps(key) + ': "1.0",' + json.dumps(key) + ': "2.0",' + text[1:]
    with pytest.raises(InstallationConfigError) as error:
        parse_release_manifest(text)
    assert "private-sentinel" not in str(error.value)
    assert "JSON" in str(error.value)
