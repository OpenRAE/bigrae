"""Verify, stage, and extract signed P05 CloudNativePG release artifacts."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

import yaml
from installation.onprem_release import OnpremReleaseManifest

from gcp_inputs import DeploymentInputError, private_workdir
from onprem_artifacts import copy_verified
from onprem_policy import _IMAGE
from onprem_types import JsonObject

CNPG_CHART_ARCHIVE = "cloudnative-pg.tgz"
DATABASE_IMAGES_ARCHIVE = "database-images.tar.zst"
DATABASE_CONFIGURATION_FILE = "database-configuration.json"
REQUIRED_IMAGE_DUTIES = frozenset({"cnpg_operator", "postgres"})
_CONFIG_KEYS = frozenset({"images", "operator_values"})


def stage_database_artifacts(release_dir: Path, stage_dir: Path, manifest: OnpremReleaseManifest) -> dict[str, Path]:
    """Stream-copy and digest-verify all three database release artifacts into a private staging directory."""
    if manifest.database is None:
        raise DeploymentInputError("database release requires complete database artifacts")
    private_workdir(stage_dir)
    pins = {
        CNPG_CHART_ARCHIVE: manifest.database.cnpg_chart.digest,
        DATABASE_IMAGES_ARCHIVE: manifest.database.database_images.digest,
        DATABASE_CONFIGURATION_FILE: manifest.database.database_configuration.digest,
    }
    return {
        filename: copy_verified(release_dir / filename, stage_dir / filename, expected_digest)
        for filename, expected_digest in pins.items()
    }


def load_database_configuration(path: Path) -> JsonObject:
    """Parse and validate reviewed database-configuration.json with digest-pinned image references."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise DeploymentInputError("database configuration is not valid JSON") from None
    if not isinstance(payload, dict) or set(payload) != _CONFIG_KEYS:
        raise DeploymentInputError("database configuration must contain only images and operator_values")
    images = payload["images"]
    if not isinstance(images, dict) or set(images) != REQUIRED_IMAGE_DUTIES:
        raise DeploymentInputError("database configuration images must name cnpg_operator and postgres")
    for duty, image in images.items():
        if not isinstance(image, str) or _IMAGE.fullmatch(image) is None:
            raise DeploymentInputError(f"database image for {duty} must be pinned by sha256 digest")
    operator_values = payload["operator_values"]
    if not isinstance(operator_values, dict):
        raise DeploymentInputError("database configuration operator_values must be a mapping")
    return payload


def extract_cnpg_chart(archive: Path, destination: Path, expected_version: str) -> Path:
    """Safely extract the verified CloudNativePG Helm chart archive without traversal or symlinks."""
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest_root = destination.resolve()
    try:
        with tarfile.open(archive, mode="r:gz") as handle:
            for member in handle.getmembers():
                if member.issym() or member.islnk() or member.isdev():
                    raise DeploymentInputError("CloudNativePG chart archive contains forbidden special entries")
                target = (dest_root / member.name).resolve()
                if not target.is_relative_to(dest_root):
                    raise DeploymentInputError("CloudNativePG chart archive escapes its staging directory")
            handle.extractall(dest_root, filter="data")
    except (tarfile.TarError, OSError):
        raise DeploymentInputError("CloudNativePG chart archive could not be extracted") from None
    chart_yaml_candidates = list(dest_root.glob("*/Chart.yaml")) + (
        [dest_root / "Chart.yaml"] if (dest_root / "Chart.yaml").is_file() else []
    )
    if len(chart_yaml_candidates) != 1:
        raise DeploymentInputError("CloudNativePG chart archive must contain exactly one Chart.yaml")
    try:
        chart_doc = yaml.safe_load(chart_yaml_candidates[0].read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        raise DeploymentInputError("CloudNativePG Chart.yaml is not valid YAML") from None
    if not isinstance(chart_doc, dict) or chart_doc.get("version") != expected_version:
        raise DeploymentInputError("CloudNativePG chart version does not match release manifest")
    return chart_yaml_candidates[0].parent
