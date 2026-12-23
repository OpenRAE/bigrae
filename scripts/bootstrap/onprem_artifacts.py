"""Copy and verify dedicated release bytes before host effects."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from installation.onprem_release import OnpremReleaseManifest, parse_release_manifest
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError, private_workdir
from gcp_provenance import DsseVerifier, ReleaseTrust, check_statement, default_verifier, sigstore_policy


def copy_verified(source: Path, destination: Path, digest: str) -> Path:
    """Hash the actual private copy, using regular non-symlink source files."""
    try:
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as incoming:
            if not stat.S_ISREG(os.fstat(incoming.fileno()).st_mode):
                raise DeploymentInputError("release payload must be a regular file")
            output = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            sha = hashlib.sha256()
            with os.fdopen(output, "wb") as outgoing:
                while block := incoming.read(1024 * 1024):
                    sha.update(block)
                    outgoing.write(block)
        if "sha256:" + sha.hexdigest() != digest:
            destination.unlink()
            raise DeploymentInputError("release payload does not match its approved digest")
        return destination
    except OSError:
        raise DeploymentInputError("release payload is unavailable or unsafe") from None


def verified_manifest(
    source: Path, workdir: Path, settings: OnpremSettings, *, verifier: DsseVerifier | None = None
) -> OnpremReleaseManifest:
    """Reuse the established Sigstore policy without a signature bypass."""
    from sigstore.errors import Error as SigstoreError
    from sigstore.models import Bundle

    manifest_path = copy_verified(
        source / "onprem-release.json", workdir / "onprem-release.json", settings.release_manifest_digest
    )
    if manifest_path.stat().st_size > 1024 * 1024:
        raise DeploymentInputError("dedicated release manifest exceeds its bound")
    manifest = parse_release_manifest(manifest_path.read_text())
    trust = ReleaseTrust(
        settings.release_trust.github_repository_id,
        settings.release_trust.github_owner_id,
        manifest.source_revision,
    )
    try:
        path = source / "onprem-release.sigstore.json"
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError
            data = handle.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError
        bundle = Bundle.from_json(data)
        payload_type, payload = (verifier or default_verifier()).verify_dsse(bundle, sigstore_policy(trust))
        check_statement(payload_type, payload, settings.release_manifest_digest)
    except (OSError, ValueError, SigstoreError):
        raise DeploymentInputError("dedicated release signature verification failed") from None
    return manifest


def stage_artifacts(source: Path, destination: Path, manifest: OnpremReleaseManifest) -> dict[str, Path]:
    """Stage the complete consumed payload; parsing P01 alone grants no execution."""
    if manifest.foundation is None:
        raise DeploymentInputError("dedicated bootstrap requires a complete foundation release")
    private_workdir(destination)
    pins = {
        "rke2.tar.gz": manifest.components.rke2,
        "rke2-images.tar.zst": manifest.foundation.rke2_images,
        "system-configuration.json": manifest.foundation.system_configuration,
    }
    return {name: copy_verified(source / name, destination / name, pin.digest) for name, pin in pins.items()}


def stage_openbao_artifacts(source: Path, destination: Path, manifest: OnpremReleaseManifest) -> dict[str, Path]:
    """Stage and digest-verify the complete OpenBao release payload before host effects."""
    if manifest.openbao is None:
        raise DeploymentInputError("OpenBao bootstrap requires complete OpenBao release artifacts")
    private_workdir(destination)
    pins = {
        "openbao-images.tar.zst": manifest.openbao.image_archive,
        "openbao-configuration.json": manifest.openbao.configuration,
    }
    return {name: copy_verified(source / name, destination / name, pin.digest) for name, pin in pins.items()}


def stage_messaging_artifacts(source: Path, destination: Path, manifest: OnpremReleaseManifest) -> dict[str, Path]:
    """Stage and digest-verify RabbitMQ and Redis release archives and configuration."""
    if manifest.messaging is None:
        raise DeploymentInputError("messaging bootstrap requires complete messaging release artifacts")
    private_workdir(destination)
    pins = {
        "rabbitmq-images.tar.zst": manifest.messaging.rabbitmq_image_archive,
        "redis-images.tar.zst": manifest.messaging.redis_image_archive,
        "messaging-configuration.json": manifest.messaging.configuration,
    }
    return {name: copy_verified(source / name, destination / name, pin.digest) for name, pin in pins.items()}


_RANGE_OS_ISO = "range-os.iso"
_PROXMOX_PACKAGES = "proxmox-packages.tar.gz"
_RANGE_HOST_CONFIG = "range-host-configuration.json"


def stage_range_artifacts(
    source: Path,
    destination: Path,
    manifest: OnpremReleaseManifest,
    *,
    settings: OnpremSettings,
    verifier: DsseVerifier | None = None,
) -> dict[str, Path]:
    """Stage and digest-verify Proxmox range-host media, packages, config, and approved KVM images."""
    if manifest.range_hosts is None:
        raise DeploymentInputError("range-host bootstrap requires complete range_hosts release artifacts")
    private_workdir(destination)
    images_dir = private_workdir(destination / "images")
    range_artifacts = manifest.range_hosts
    staged = {
        _RANGE_OS_ISO: copy_verified(
            source / _RANGE_OS_ISO, destination / _RANGE_OS_ISO, range_artifacts.range_os_iso.digest
        ),
        _PROXMOX_PACKAGES: copy_verified(
            source / _PROXMOX_PACKAGES,
            destination / _PROXMOX_PACKAGES,
            range_artifacts.proxmox_packages.digest,
        ),
        _RANGE_HOST_CONFIG: copy_verified(
            source / _RANGE_HOST_CONFIG,
            destination / _RANGE_HOST_CONFIG,
            range_artifacts.host_configuration.digest,
        ),
    }
    for image in range_artifacts.approved_images:
        filename = f"{image.image_id}.{image.format}"
        staged[f"images/{filename}"] = copy_verified(
            source / "images" / filename, images_dir / filename, image.artifact.digest
        )
        _verify_image_provenance(source / "images" / f"{filename}.sigstore.json", image, manifest, settings, verifier)
    return staged


def _verify_image_provenance(
    bundle_path: Path,
    image: object,
    manifest: OnpremReleaseManifest,
    settings: OnpremSettings,
    verifier: DsseVerifier | None,
) -> None:
    """Verify Sigstore DSSE provenance binding an approved guest image to release trust."""
    from sigstore.errors import Error as SigstoreError
    from sigstore.models import Bundle

    trust = ReleaseTrust(
        settings.release_trust.github_repository_id,
        settings.release_trust.github_owner_id,
        manifest.source_revision,
    )
    try:
        descriptor = os.open(bundle_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError
            data = handle.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError
        bundle = Bundle.from_json(data)
        payload_type, payload = (verifier or default_verifier()).verify_dsse(bundle, sigstore_policy(trust))
        check_statement(payload_type, payload, image.artifact.digest)  # type: ignore[attr-defined]
        actual_bundle_digest = "sha256:" + hashlib.sha256(data).hexdigest()
        if actual_bundle_digest != image.provenance_digest:  # type: ignore[attr-defined]
            raise ValueError
    except (OSError, ValueError, SigstoreError):
        raise DeploymentInputError("approved guest image provenance verification failed") from None
