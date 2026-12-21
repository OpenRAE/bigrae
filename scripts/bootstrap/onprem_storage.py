"""Dedicated P03 Ceph block and RGW object storage installation through deploy.py."""

from __future__ import annotations

import copy
import hashlib
import json
import shlex
import tempfile
from collections.abc import Mapping
from pathlib import Path

from installation.loader import load_root_config
from installation.onprem_inventory import PlatformHost
from installation.onprem_release import OnpremReleaseManifest
from installation.schema import RootConfig
from installation.settings_onprem import OnpremSettings

from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir
from gcp_process import ProcessRunner
from onprem_access import HostAccess, authenticated_access, reference_value
from onprem_artifacts import verified_manifest
from onprem_hosts import verify_all_hosts
from onprem_state import FoundationState, foundation_state
from onprem_storage_artifacts import (
    ROOK_CHART_ARCHIVE,
    STORAGE_CONFIGURATION_FILE,
    STORAGE_IMAGES_ARCHIVE,
    extract_rook_chart,
    load_storage_configuration,
    stage_storage_artifacts,
)
from onprem_storage_custody import StorageContractCustody, StorageCustody
from onprem_storage_kube import RookInstallInputs, install_and_converge_rook
from onprem_storage_probes import (
    configure_and_verify_replication_and_quotas,
    provision_and_verify_scoped_buckets,
    retain_and_verify_osd_encryption,
    verify_storage_admission_and_network,
)
from onprem_storage_tls import verify_rgw_tls_material
from onprem_types import JsonObject


def verify_disk_confirmation(*, deployment_name: str, confirm_disks: str, raw_disks_present: bool) -> None:
    """Require explicit deployment-name confirmation before initial destructive OSD disk preparation."""
    if raw_disks_present and confirm_disks != deployment_name:
        raise DeploymentInputError(
            "initial raw-disk Ceph preparation requires --confirm-disks matching deployment.name"
        )
    if confirm_disks and confirm_disks != deployment_name:
        raise DeploymentInputError("--confirm-disks does not match deployment.name")


def _strip_unset_range_fields(candidate: JsonObject) -> JsonObject:
    """Return a copy omitting default-null P12 range fields for pre-P12 predecessor matching."""
    stripped = copy.deepcopy(candidate)
    stripped["settings"].pop("range_hosts", None)
    for host in stripped["settings"].get("inventory", {}).get("range_hosts", []):
        if host.get("range_transit_address") is None:
            host.pop("range_transit_address", None)
        if host.get("range_interface") is None:
            host.pop("range_interface", None)
    return stripped


def _storage_settings_and_bindings(inputs: Path) -> tuple[RootConfig, OnpremSettings, str, frozenset[str]]:
    """Load dedicated settings and compute current plus pre-storage foundation bindings."""
    config = load_root_config(inputs / "bigrae.yaml")
    if config.backend != "onprem" or config.deployment.profile != "dedicated":
        raise DeploymentInputError("storage installation requires the dedicated on-prem installation contract")
    settings = OnpremSettings.model_validate(config.settings)
    if settings.foundation is None or settings.storage is None:
        raise DeploymentInputError("storage installation requires explicit foundation and storage settings")
    from onprem_state import canonical_config_binding

    full_dump = config.model_dump(mode="json")
    binding = canonical_config_binding(config)
    predecessor_candidates: list[JsonObject] = []
    for rec_ref in (full_dump["secrets"]["recovery_material"], "prompt"):
        for include_none in (True, False):
            candidate = copy.deepcopy(full_dump)
            candidate["secrets"]["recovery_material"] = rec_ref
            if include_none:
                candidate["settings"]["storage"] = None
            else:
                candidate["settings"].pop("storage", None)
            predecessor_candidates.append(candidate)
            if candidate["settings"].get("range_hosts") is None:
                predecessor_candidates.append(_strip_unset_range_fields(candidate))
    predecessors = frozenset(
        hashlib.sha256(json.dumps(candidate, sort_keys=True).encode()).hexdigest()
        for candidate in predecessor_candidates
    )
    return config, settings, binding, predecessors


def _verified_storage_release(
    release: Path, workdir: Path, settings: OnpremSettings
) -> tuple[OnpremReleaseManifest, dict[str, Path], JsonObject, Path]:
    """Verify the signed release, tooling revision, storage payload digests, and Rook chart."""
    from gcp_deploy import GcpDeployError, check_tooling_revision

    manifest = verified_manifest(release, workdir, settings)
    try:
        check_tooling_revision(manifest.source_revision, repo_root=get_repo_root())
    except GcpDeployError:
        raise DeploymentInputError(
            "storage installation requires unmodified tooling at the admitted release revision"
        ) from None
    if manifest.foundation is None or manifest.foundation.probe_image is None or manifest.storage is None:
        raise DeploymentInputError("storage release requires complete foundation probe and storage artifacts")
    staged = stage_storage_artifacts(release, private_workdir(workdir / "storage-release"), manifest)
    configuration = load_storage_configuration(staged[STORAGE_CONFIGURATION_FILE])
    chart_dir = extract_rook_chart(
        staged[ROOK_CHART_ARCHIVE], private_workdir(workdir / "rook-chart"), manifest.components.rook.version
    )
    return manifest, staged, configuration, chart_dir


def _admit_hosts_and_resolve_devices(
    settings: OnpremSettings,
    access: Mapping[str, HostAccess],
    state: FoundationState,
    storage_custody: StorageCustody,
    *,
    deployment_name: str,
    confirm_disks: str,
) -> dict[str, str]:
    """Re-verify every host and resolve each reserved data disk serial to its exact kernel device."""
    observer = (get_repo_root() / "scripts/bootstrap/onprem/observe_host.py").read_text(encoding="utf-8")
    observations = {
        name: json.loads(host.run(["python3", "-"], input_text=observer).stdout) for name, host in access.items()
    }
    retained = storage_custody.retained_disks()
    hosts: list[PlatformHost] = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
    raw_present = any(host.name not in retained for host in hosts)
    verify_disk_confirmation(
        deployment_name=deployment_name, confirm_disks=confirm_disks, raw_disks_present=raw_present
    )
    allow_resume = bool(storage_custody.value["disks_confirmed"]) and raw_present and confirm_disks == deployment_name
    verify_all_hosts(
        settings,
        observations,
        installation_id=state.installation_id,
        retained_disks=retained,
        allow_confirmed_luks_resume=allow_resume,
    )
    if raw_present:
        storage_custody.confirm_disks()
    devices: dict[str, str] = {}
    for host in hosts:
        disks = [
            d
            for d in observations[host.name]["disks"]
            if isinstance(d, dict) and d.get("serial") == host.data_disk_serial
        ]
        if len(disks) != 1 or not isinstance(disks[0].get("name"), str):
            raise DeploymentInputError("reserved platform data disk could not be resolved unambiguously")
        devices[host.name] = "/dev/" + str(disks[0]["name"])
    return devices


def _import_storage_images(
    access: Mapping[str, HostAccess],
    settings: OnpremSettings,
    image_archive: Path,
    expected_digest: str,
) -> None:
    """Upload, digest-verify as root without symlinks, and import storage images on every platform host."""
    remote_archive = "/var/lib/rancher/rke2/agent/images/storage-release.tar.zst"
    expected_hex = expected_digest.removeprefix("sha256:")
    verify_and_stage_py = (
        "import hashlib, os, stat, sys; "
        "src, dst, exp = sys.argv[1], sys.argv[2], sys.argv[3]; "
        "fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW); "
        "st = os.fstat(fd); "
        "assert stat.S_ISREG(st.st_mode); "
        "h = hashlib.sha256(); "
        "f = os.fdopen(fd, 'rb'); "
        "data = f.read(); f.close(); "
        "h.update(data); "
        "assert h.hexdigest() == exp; "
        "out = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600); "
        "os.fchmod(out, 0o600); "
        "of = os.fdopen(out, 'wb'); of.write(data); of.flush(); os.fsync(of.fileno()); of.close()"
    )
    check_existing_py = (
        "import hashlib, os, stat, sys; "
        "p, exp = sys.argv[1], sys.argv[2]; "
        "fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW); "
        "st = os.fstat(fd); "
        "ok = stat.S_ISREG(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o600; "
        "f = os.fdopen(fd, 'rb'); h = hashlib.file_digest(f, 'sha256').hexdigest() if ok else ''; f.close(); "
        "print('present' if ok and h == exp else 'missing')"
    )
    for host in sorted(settings.inventory.platform_hosts, key=lambda item: item.name):
        target = access[host.name]
        existing = target.run(["python3", "-c", check_existing_py, remote_archive, expected_hex], check=False)
        if existing.returncode != 0 or existing.stdout.strip() != "present":
            stage_dir = target.runner.run(
                ["ssh", "-F", str(target.config), target.host, "umask 077 && mktemp -d"],
                sensitive=True,
                timeout=30,
            ).stdout.strip()
            staged_file = f"{stage_dir}/storage-images.tar.zst"
            try:
                target.runner.run(
                    ["scp", "-F", str(target.config), str(image_archive), f"{target.host}:{staged_file}"],
                    sensitive=True,
                    timeout=900,
                )
                target.run(["python3", "-c", verify_and_stage_py, staged_file, remote_archive, expected_hex])
            finally:
                target.run(["rm", "-rf", "--", stage_dir], check=False)
        target.run(
            [
                "sh",
                "-c",
                f"zstd -dc {shlex.quote(remote_archive)} | /var/lib/rancher/rke2/bin/ctr "
                "--address /run/k3s/containerd/containerd.sock -n k8s.io images import -",
            ]
        )


def run_storage(
    inputs: Path,
    release: Path,
    state_root: Path,
    *,
    confirm_disks: str = "",
    runner: ProcessRunner | None = None,
) -> None:
    """Install and verify Rook/Ceph block and RGW object storage on an admitted P02 cluster."""
    runner = runner or ProcessRunner()
    config, settings, binding, predecessor_binding = _storage_settings_and_bindings(inputs)
    if settings.storage is None:
        raise DeploymentInputError("storage installation requires settings.storage")
    ca_pem = reference_value(settings.ca_bundle_ref, inputs)
    cert_pem = reference_value(settings.storage.rgw_tls_cert_ref, inputs)
    key_pem = reference_value(settings.storage.rgw_tls_key_ref, inputs)
    verify_rgw_tls_material(
        ca_pem=ca_pem, cert_pem=cert_pem, key_pem=key_pem, rgw_hostname=settings.storage.rgw_hostname
    )
    recovery_material = reference_value(config.secrets.get("recovery_material", ""), inputs)
    if len(recovery_material.strip()) < 32:
        raise DeploymentInputError("recovery_material must be at least 32 characters for offline key wrapping")

    with (
        foundation_state(state_root, binding=binding, predecessor_binding=predecessor_binding) as state,
        tempfile.TemporaryDirectory(dir=state_root) as temporary,
    ):
        workdir = private_workdir(Path(temporary))
        contract_custody = StorageContractCustody(state)
        storage_custody = contract_custody.storage
        manifest, staged, configuration, chart_dir = _verified_storage_release(release, workdir, settings)
        access = authenticated_access(settings, inputs, workdir, config.secrets["operator_ssh_key"], runner)
        devices = _admit_hosts_and_resolve_devices(
            settings,
            access,
            state,
            storage_custody,
            deployment_name=config.deployment.name,
            confirm_disks=confirm_disks,
        )
        if manifest.storage is None:
            raise DeploymentInputError("dedicated storage installation requires a complete storage release")
        _import_storage_images(access, settings, staged[STORAGE_IMAGES_ARCHIVE], manifest.storage.storage_images.digest)
        primary = access[min(settings.inventory.platform_hosts, key=lambda h: h.name).name]
        ceph_image = install_and_converge_rook(
            primary,
            settings,
            contract_custody,
            RookInstallInputs(
                manifest=manifest,
                configuration=configuration,
                chart_dir=chart_dir,
                workdir=workdir,
                runner=runner,
                host_devices=devices,
                tls_material=(ca_pem, cert_pem, key_pem),
            ),
        )
        obs, host_osds = configure_and_verify_replication_and_quotas(primary, settings)
        storage_custody.record_cluster(obs.fsid)
        retain_and_verify_osd_encryption(
            primary,
            access,
            settings,
            storage_custody,
            host_osds=host_osds,
            recovery_material=recovery_material,
        )
        provision_and_verify_scoped_buckets(
            primary,
            settings,
            ca_pem=ca_pem,
            python_probe_image=ceph_image,
        )
        if manifest.foundation is None or manifest.foundation.probe_image is None:
            raise DeploymentInputError("dedicated storage installation requires the release probe image")
        verify_storage_admission_and_network(
            primary,
            settings,
            ceph_image=ceph_image,
            probe_pin=manifest.foundation.probe_image,
        )
        storage_custody.mark_ready(expected_hosts={h.name for h in settings.inventory.platform_hosts})
        state.checkpoint("ready")
