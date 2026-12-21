"""Versioned dedicated release data. Parsing neither downloads nor qualifies artifacts."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import Field, ValidationError

from .contract import _config_issues_from_validation_error, _ContractModel
from .errors import ConfigIssue, InstallationConfigError
from .settings_onprem import Digest

# Native package versions include Debian epochs, revisions and tildes.
_VERSION = r"^[0-9][0-9A-Za-z.+:~_-]{0,127}$"
_ORIGIN = r"^(?:https|oci)://[a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?/[A-Za-z0-9._~:/+%-]+$"


class ArtifactPin(_ContractModel):
    """An exact artifact identity, its origin and selected machine architecture."""

    version: str = Field(pattern=_VERSION)
    origin: str = Field(pattern=_ORIGIN)
    architecture: Literal["amd64"]
    digest: Digest


class DedicatedComponents(_ContractModel):
    """Complete stack pins; no customer inventory, secrets, or private pack assets."""

    platform_os: ArtifactPin
    range_os: ArtifactPin
    backup_os: ArtifactPin
    proxmox: ArtifactPin
    ansible: ArtifactPin
    rke2: ArtifactPin
    cilium: ArtifactPin
    kube_vip: ArtifactPin
    traefik: ArtifactPin
    rook: ArtifactPin
    ceph: ArtifactPin
    cloudnative_pg: ArtifactPin
    postgresql: ArtifactPin
    rabbitmq: ArtifactPin
    redis: ArtifactPin
    openbao: ArtifactPin
    keycloak: ArtifactPin
    openfga: ArtifactPin
    registry: ArtifactPin
    restic: ArtifactPin
    rest_server: ArtifactPin
    prometheus: ArtifactPin
    alertmanager: ArtifactPin
    application_chart: ArtifactPin
    portal: ArtifactPin
    provisioner: ArtifactPin
    guacd: ArtifactPin
    guacamole_client: ArtifactPin


class FoundationArtifacts(_ContractModel):
    """Complete offline RKE2 payload and reviewed system-workload contracts."""

    rke2_images: ArtifactPin
    system_configuration: ArtifactPin
    probe_image: ArtifactPin | None = None
    coredns_chart: ArtifactPin | None = None


class StorageArtifacts(_ContractModel):
    """Complete verified Rook chart, storage image archive, and reviewed workload configuration."""

    rook_chart: ArtifactPin
    storage_images: ArtifactPin
    storage_configuration: ArtifactPin


class OpenbaoArtifacts(_ContractModel):
    """Verified OpenBao container archive and reviewed server configuration."""

    image_archive: ArtifactPin
    configuration: ArtifactPin


class DatabaseArtifacts(_ContractModel):
    """Verified CloudNativePG chart, image archive, and reviewed database configuration."""

    cnpg_chart: ArtifactPin
    database_images: ArtifactPin
    database_configuration: ArtifactPin


class OnpremReleaseManifest(_ContractModel):
    """Release-owned pins, independent of operator host intent and qualification."""

    schema_id: Literal["bigrae.onprem-release.v1"] = Field(alias="schema")
    version: str = Field(pattern=_VERSION)
    source_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    backend: Literal["onprem"]
    profile: Literal["dedicated"]
    components: DedicatedComponents
    foundation: FoundationArtifacts | None = None
    storage: StorageArtifacts | None = None
    openbao: OpenbaoArtifacts | None = None
    database: DatabaseArtifacts | None = None


def _unique_mapping(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON keys before validating the manifest."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON mapping key")
        result[key] = value
    return result


def parse_release_manifest(text: str) -> OnpremReleaseManifest:
    """Parse release JSON through the sanitized installation error boundary."""
    try:
        payload = json.loads(text, object_pairs_hook=_unique_mapping)
    except (ValueError, RecursionError):
        raise InstallationConfigError([ConfigIssue("release", "manifest is not valid JSON")]) from None
    try:
        return OnpremReleaseManifest.model_validate(payload)
    except ValidationError as exc:
        raise InstallationConfigError(_config_issues_from_validation_error(exc, prefix="release")) from None


def render_release_manifest(manifest: OnpremReleaseManifest) -> str:
    """Render deterministic bytes for release distribution and digest binding."""
    return (
        json.dumps(manifest.model_dump(mode="json", by_alias=True, exclude_none=True), indent=2, sort_keys=True) + "\n"
    )
