"""Release integrity must fail before SSH or host changes."""

import hashlib
import json
from pathlib import Path

import pytest
from installation.onprem_release import parse_release_manifest

from gcp_inputs import DeploymentInputError

EXAMPLE = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem-release.json"


def test_synthetic_contract_manifest_cannot_bootstrap(tmp_path):
    from onprem_artifacts import stage_artifacts

    manifest = parse_release_manifest(EXAMPLE.read_text())
    with pytest.raises(DeploymentInputError):
        stage_artifacts(tmp_path, tmp_path / "private", manifest)


def test_tampered_payload_refused(tmp_path):
    from onprem_artifacts import stage_artifacts

    value = json.loads(EXAMPLE.read_text())
    value["foundation"] = dict.fromkeys(("rke2_images", "system_configuration"), value["components"]["rke2"])
    for name in ("rke2.tar.gz", "rke2-images.tar.zst", "system-configuration.json"):
        (tmp_path / name).write_bytes(b"tampered payload")
    with pytest.raises(DeploymentInputError):
        stage_artifacts(tmp_path, tmp_path / "private", parse_release_manifest(json.dumps(value)))


def test_staged_bytes_have_verified_identity_and_private_custody(tmp_path):
    from onprem_artifacts import stage_artifacts

    value = json.loads(EXAMPLE.read_text())
    pin = {**value["components"]["rke2"], "digest": "sha256:" + hashlib.sha256(b"approved").hexdigest()}
    value["components"]["rke2"] = pin
    value["foundation"] = dict.fromkeys(("rke2_images", "system_configuration"), pin)
    for name in ("rke2.tar.gz", "rke2-images.tar.zst", "system-configuration.json"):
        (tmp_path / name).write_bytes(b"approved")
    staged = stage_artifacts(tmp_path, tmp_path / "private", parse_release_manifest(json.dumps(value)))
    assert set(staged) == {"rke2.tar.gz", "rke2-images.tar.zst", "system-configuration.json"}
    for path in staged.values():
        assert path.read_bytes() == b"approved"
        assert path.stat().st_mode & 0o777 == 0o600


def test_payload_symlink_refused(tmp_path):
    from onprem_artifacts import stage_artifacts

    value = json.loads(EXAMPLE.read_text())
    value["foundation"] = dict.fromkeys(("rke2_images", "system_configuration"), value["components"]["rke2"])
    (tmp_path / "rke2.tar.gz").symlink_to(EXAMPLE)
    with pytest.raises(DeploymentInputError):
        stage_artifacts(tmp_path, tmp_path / "private", parse_release_manifest(json.dumps(value)))
