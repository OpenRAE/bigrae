"""Dedicated P12 Proxmox range-host bootstrap orchestrator."""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from installation.loader import load_root_config
from installation.onprem_inventory import RangeHost
from installation.onprem_release import OnpremReleaseManifest
from installation.schema import RootConfig
from installation.settings_onprem import OnpremSettings

import gcp_deploy
from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir, write_private_file
from gcp_process import ProcessRunner, isolated_env
from onprem_access import HostAccess, authenticated_access, reference_value
from onprem_artifacts import stage_range_artifacts, verified_manifest
from onprem_bootstrap import ansible_environment
from onprem_range_client import (
    RUNTIME_ROLE_PRIVILEGES,
    HttpsProxmoxTransport,
    ProxmoxApiClient,
    verify_runtime_role_privileges,
    verify_runtime_token_confinement,
)
from onprem_range_custody import RangeHostCustodyState
from onprem_range_hosts import resolve_mirror_disks, verify_all_range_hosts
from onprem_state import FoundationState, foundation_state


@dataclass(frozen=True)
class RangeRunOptions:
    """Validated CLI inputs for one `onprem-range` operation."""

    inputs: Path
    release: Path
    state_root: Path
    mode: str = "bootstrap"
    confirm_disks: str = ""
    previous_release_digest: str | None = None


def _dedicated_range_settings(inputs: Path) -> tuple[RootConfig, OnpremSettings, str]:
    """Load the dedicated on-prem contract and require explicit range_hosts settings."""
    config = load_root_config(inputs / "bigrae.yaml")
    if config.backend != "onprem" or config.deployment.profile != "dedicated":
        raise DeploymentInputError("range-host bootstrap requires the dedicated on-prem installation contract")
    settings = OnpremSettings.model_validate(config.settings)
    if settings.range_hosts is None:
        raise DeploymentInputError("range-host bootstrap requires explicit range_hosts settings")
    binding = hashlib.sha256(json.dumps(config.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()
    return config, settings, binding


def _predecessor_bindings(config: RootConfig, previous_release_digest: str | None) -> tuple[str, ...]:
    """Compute omitted and explicit-null predecessor bindings when extending a prior journal."""
    if not previous_release_digest:
        return ()
    omitted = config.model_dump(mode="json")
    prior_omitted = dict(omitted["settings"])
    prior_omitted.pop("range_hosts", None)
    prior_omitted["release_manifest_digest"] = previous_release_digest
    for host in prior_omitted.get("inventory", {}).get("range_hosts", []):
        host.pop("range_transit_address", None)
        host.pop("range_interface", None)
    omitted["settings"] = prior_omitted

    null_form = config.model_dump(mode="json")
    prior_null = dict(null_form["settings"])
    prior_null["range_hosts"] = None
    prior_null["release_manifest_digest"] = previous_release_digest
    for host in prior_null.get("inventory", {}).get("range_hosts", []):
        host["range_transit_address"] = None
        host["range_interface"] = None
    null_form["settings"] = prior_null

    return tuple(hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest() for doc in (omitted, null_form))


_TRUSTED_SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def _resolve_ansible_playbook() -> str:
    """Resolve ansible-playbook from a fixed system PATH, refusing caller-injected executables."""
    resolved = shutil.which("ansible-playbook", path=_TRUSTED_SYSTEM_PATH)
    if resolved is None or not Path(resolved).is_absolute():
        raise DeploymentInputError("ansible-playbook is unavailable in trusted system paths")
    return resolved


def _verified_range_release(
    release: Path, workdir: Path, settings: OnpremSettings, runner: ProcessRunner
) -> tuple[OnpremReleaseManifest, dict[str, Path]]:
    """Verify signed release, tooling revision, staged range artifacts, image provenance, and Ansible version."""
    manifest = verified_manifest(release, workdir, settings)
    try:
        gcp_deploy.check_tooling_revision(manifest.source_revision, repo_root=get_repo_root())
    except gcp_deploy.GcpDeployError:
        raise DeploymentInputError(
            "range-host bootstrap requires unmodified tooling at the admitted release revision"
        ) from None
    staged = stage_range_artifacts(release, private_workdir(workdir / "range-release"), manifest, settings=settings)
    ansible_bin = _resolve_ansible_playbook()
    version = runner.run(
        [ansible_bin, "--version"],
        env=isolated_env(runner.base_env, ansible_environment(workdir, runner)),
        sensitive=True,
        timeout=30,
    ).stdout
    if not version.startswith(f"ansible-playbook [core {manifest.components.ansible.version}]"):
        raise DeploymentInputError("Ansible does not match the admitted release version")
    return manifest, staged


def _active_token_id(host_name: str, settings: OnpremSettings, custody: RangeHostCustodyState) -> str:
    """Return the retained active token ID, or the configured initial token ID for a fresh host."""
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    existing = custody.retained_hosts().get(host_name)
    if existing is not None and existing.get("runtime_token_id"):
        return str(existing["runtime_token_id"]).split("!", 1)[-1]
    return range_cfg.runtime_token_id


def _mirror_by_id_devices(host: RangeHost, observed: Mapping[str, object]) -> list[str]:
    """Resolve each declared mirror serial to its verified persistent /dev/disk/by-id path."""
    resolved = resolve_mirror_disks(host, observed)
    devices: list[str] = []
    for serial in host.data_disk_serials:
        disk = resolved[serial]
        by_id = disk.get("by_id_paths")
        if not isinstance(by_id, list) or not by_id or not isinstance(by_id[0], str):
            raise DeploymentInputError("range host mirror disk has no verified /dev/disk/by-id path")
        devices.append(by_id[0])
    return devices


@dataclass(frozen=True)
class _HostConfigContext:
    """Shared context for running the range-host Ansible role."""

    settings: OnpremSettings
    state: FoundationState
    workdir: Path
    inputs: Path
    runner: ProcessRunner
    confirm_disks: bool


def _configure_range_host(
    ctx: _HostConfigContext,
    host: RangeHost,
    observed: Mapping[str, object],
    access: HostAccess,
    *,
    active_token_id: str,
    retained_pool_guid: str,
    allow_existing_sdn: bool = False,
) -> None:
    """Run the isolated Ansible role with verified mirror devices, unlock custody, and active token ID."""
    settings, state, workdir = ctx.settings, ctx.state, ctx.workdir
    inputs, runner, confirm_disks = ctx.inputs, ctx.runner, ctx.confirm_disks
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    verify_runtime_role_privileges(RUNTIME_ROLE_PRIVILEGES)
    directory = private_workdir(workdir / host.name)
    owner = {"installation_id": state.installation_id, "hardware_id": host.hardware_id}
    owner_file = write_private_file(directory / "owner.json", json.dumps(owner))
    unlock_raw = reference_value(range_cfg.zfs_unlock_key_ref, inputs)
    unlock_bytes = unlock_raw.encode("utf-8")
    if len(unlock_bytes) < 32:
        raise DeploymentInputError("ZFS unlock key material must be at least 32 bytes")
    unlock_sha256 = hashlib.sha256(unlock_bytes).hexdigest()
    unlock_file = write_private_file(directory / "zfs-unlock.key", unlock_raw)
    vnet_names = [f"{range_cfg.vnet_prefix}{slot}" for slot in range(host.network_slot_limit)]
    mirror_devices = _mirror_by_id_devices(host, observed)
    variables = {
        "ansible_host": str(host.management_address),
        "ansible_user": range_cfg.operator_user,
        "ansible_ssh_common_args": shlex.join(["-F", str(access.config)]),
        "range_installation_id": state.installation_id,
        "range_hardware_id": host.hardware_id,
        "range_owner_file": str(owner_file),
        "range_zfs_unlock_key_file": str(unlock_file),
        "range_zfs_unlock_key_sha256": unlock_sha256,
        "range_zfs_pool_name": range_cfg.zfs_pool_name,
        "range_zfs_dataset_name": range_cfg.zfs_dataset_name,
        "range_mirror_devices": mirror_devices,
        "range_retained_pool_guid": retained_pool_guid,
        "range_confirm_disks": confirm_disks,
        "range_vm_pool_id": range_cfg.vm_pool_id,
        "range_storage_id": range_cfg.storage_id,
        "range_template_storage_id": range_cfg.template_storage_id,
        "range_runtime_user": range_cfg.runtime_user,
        "range_runtime_token_id": active_token_id,
        "range_runtime_role_id": range_cfg.runtime_role_id,
        "range_runtime_privileges": " ".join(sorted(RUNTIME_ROLE_PRIVILEGES)),
        "range_zone_name": range_cfg.zone_name,
        "range_vnet_names": vnet_names,
        "range_allow_existing_sdn": allow_existing_sdn,
    }
    inventory = write_private_file(
        directory / "inventory.json", json.dumps({"range_hosts": {"hosts": {host.name: variables}}})
    )
    source = get_repo_root() / "scripts/bootstrap/onprem"
    ansible_bin = _resolve_ansible_playbook()
    state.checkpoint("range-starting-" + host.name)
    runner.run(
        [ansible_bin, "-i", str(inventory), str(source / "range_host.yaml")],
        env=isolated_env(runner.base_env, ansible_environment(workdir, runner)),
        sensitive=True,
        timeout=1800,
    )
    state.checkpoint("range-configured-" + host.name)


def _observe_range_hosts(access: Mapping[str, HostAccess]) -> dict[str, dict[str, object]]:
    """Run the read-only probe across all admitted range hosts."""
    observer = (get_repo_root() / "scripts/bootstrap/onprem/observe_range_host.py").read_text(encoding="utf-8")
    return {name: json.loads(host.run(["python3", "-"], input_text=observer).stdout) for name, host in access.items()}


def _read_remote_token_header(access: HostAccess, token_id: str) -> str:
    """Read a newly minted private token secret JSON from the host without echoing it."""
    raw = access.run(["cat", f"/etc/bigrae/runtime-token-{token_id}.json"]).stdout
    try:
        parsed = json.loads(raw)
        full_id = str(parsed["full-tokenid"])
        value = str(parsed["value"])
        if not full_id or not value:
            raise ValueError
        return f"{full_id}={value}"
    except (ValueError, KeyError, TypeError):
        raise DeploymentInputError("runtime Proxmox API token secret file is malformed") from None


def _build_api_client(
    host: RangeHost,
    settings: OnpremSettings,
    inputs: Path,
    workdir: Path,
    token_header: str,
) -> tuple[ProxmoxApiClient, str]:
    """Build a CA/hostname-verified TLS 1.2+ Proxmox API client and return its CA SHA-256."""
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    ca_pem = reference_value(range_cfg.api_ca_bundle_ref, inputs)
    ca_sha = hashlib.sha256(ca_pem.encode("utf-8")).hexdigest()
    ca_file = write_private_file(workdir / f"{host.name}-ca.pem", ca_pem)
    transport = HttpsProxmoxTransport(str(host.management_address), range_cfg.api_port, ca_file)
    return ProxmoxApiClient(transport, token_header), ca_sha


def _grant_token_acls(host: RangeHost, access: HostAccess, settings: OnpremSettings, token_id: str) -> None:
    """Grant least-privilege ACLs directly to a privilege-separated Proxmox API token."""
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    full_token = f"{range_cfg.runtime_user}!{token_id}"
    paths = [
        f"/pool/{range_cfg.vm_pool_id}",
        f"/storage/{range_cfg.storage_id}",
        *[f"/sdn/zones/{range_cfg.zone_name}/{range_cfg.vnet_prefix}{slot}" for slot in range(host.network_slot_limit)],
    ]
    for path in paths:
        access.run(
            ["pveum", "acl", "modify", path, "-token", full_token, "-role", range_cfg.runtime_role_id],
        )


def _verify_acl_entries(
    access: HostAccess,
    range_cfg: object,
    allowed_paths: set[str],
    token_id: str,
    expected_tokens: set[str],
) -> None:
    """Require exact scoped ACL rows for both backing user and active token with zero extra grants."""
    runtime_user = str(range_cfg.runtime_user)  # type: ignore[attr-defined]
    role_id = str(range_cfg.runtime_role_id)  # type: ignore[attr-defined]
    full_token = f"{runtime_user}!{token_id}"
    allowed_ugids = {runtime_user, *(f"{runtime_user}!{tid}" for tid in expected_tokens)}
    entries = json.loads(access.run(["pveum", "acl", "list", "--output-format", "json"]).stdout)
    if not isinstance(entries, list):
        raise DeploymentInputError("Proxmox ACL readback returned an unexpected shape")
    observed_user_paths: set[str] = set()
    observed_token_paths: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        ugid = str(entry.get("ugid", ""))
        if ugid != runtime_user and not ugid.startswith(f"{runtime_user}!"):
            continue
        path = str(entry.get("path", ""))
        if ugid not in allowed_ugids or path not in allowed_paths or str(entry.get("roleid", "")) != role_id:
            raise DeploymentInputError("runtime Proxmox user or token has undeclared ACL authority")
        if ugid == runtime_user:
            observed_user_paths.add(path)
        elif ugid == full_token:
            observed_token_paths.add(path)
    if observed_user_paths != allowed_paths or observed_token_paths != allowed_paths:
        raise DeploymentInputError("runtime Proxmox user or token is missing required scoped ACL grants")


def _verify_exact_runtime_acls(
    host: RangeHost,
    access: HostAccess,
    settings: OnpremSettings,
    token_id: str,
    *,
    allowed_token_ids: set[str] | None = None,
) -> None:
    """Verify exact required ACLs, no sibling tokens, privsep=1, live role allowlist, and group-free user."""
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    expected_tokens = allowed_token_ids if allowed_token_ids is not None else {token_id}
    allowed_paths = {
        f"/pool/{range_cfg.vm_pool_id}",
        f"/storage/{range_cfg.storage_id}",
        *[f"/sdn/zones/{range_cfg.zone_name}/{range_cfg.vnet_prefix}{slot}" for slot in range(host.network_slot_limit)],
    }
    _verify_acl_entries(access, range_cfg, allowed_paths, token_id, expected_tokens)
    roles = json.loads(access.run(["pveum", "role", "list", "--output-format", "json"]).stdout)
    role_match = [r for r in roles if isinstance(r, dict) and r.get("roleid") == range_cfg.runtime_role_id]
    if len(role_match) != 1:
        raise DeploymentInputError("runtime Proxmox role is missing or ambiguous")
    live_privs = {item.strip() for item in str(role_match[0].get("privs", "")).split(",") if item.strip()}
    if live_privs != set(RUNTIME_ROLE_PRIVILEGES):
        raise DeploymentInputError("runtime Proxmox role privileges drifted from the reviewed allowlist")
    users = json.loads(access.run(["pveum", "user", "list", "--output-format", "json"]).stdout)
    user_match = [u for u in users if isinstance(u, dict) and u.get("userid") == range_cfg.runtime_user]
    if len(user_match) != 1 or str(user_match[0].get("groups", "")).strip():
        raise DeploymentInputError("runtime Proxmox user is missing or has group membership")
    shadow_check = access.run(
        [
            "python3",
            "-c",
            "import pathlib,sys; p=pathlib.Path('/etc/pve/priv/shadow.cfg'); "
            "u=sys.argv[1].split('@',1)[0]+':'; "
            "lines=p.read_text().splitlines() if p.exists() else []; "
            "sys.exit(1 if any(l.startswith(u) for l in lines) else 0)",
            range_cfg.runtime_user,
        ],
        check=False,
    )
    if shadow_check.returncode != 0:
        raise DeploymentInputError("runtime Proxmox backing user must not hold a password credential")
    tokens = json.loads(
        access.run(["pveum", "user", "token", "list", range_cfg.runtime_user, "--output-format", "json"]).stdout
    )
    observed_token_ids = {str(t.get("tokenid")) for t in tokens if isinstance(t, dict) and t.get("tokenid")}
    if observed_token_ids != expected_tokens:
        raise DeploymentInputError("runtime Proxmox user has undeclared sibling API tokens")
    tok_match = [t for t in tokens if isinstance(t, dict) and t.get("tokenid") == token_id]
    if len(tok_match) != 1 or int(tok_match[0].get("privsep", 0)) != 1:
        raise DeploymentInputError("runtime Proxmox API token does not enforce privsep=1")


def _rotate_host_token(
    host: RangeHost,
    access: HostAccess,
    settings: OnpremSettings,
    inputs: Path,
    workdir: Path,
    custody: RangeHostCustodyState,
) -> None:
    """Execute recoverable create-grant-verify-custody-revoke token rotation."""
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    existing = custody.retained_hosts().get(host.name)
    if existing is None:
        raise DeploymentInputError("token rotation requires an existing retained range-host custody record")
    pending = custody.pending_for(host.name)
    if (
        pending
        and pending.get("kind") == "token-rotation"
        and pending.get("target_token_id")
        and pending.get("previous_token_id")
    ):
        next_token_id = pending["target_token_id"]
        old_token_id = pending["previous_token_id"]
    else:
        old_token_id = str(existing["runtime_token_id"]).split("!", 1)[-1]
        next_token_id = f"{range_cfg.runtime_token_id}-rot"
        if old_token_id == next_token_id:
            next_token_id = range_cfg.runtime_token_id
        custody.record_pending(
            host.name,
            {"kind": "token-rotation", "target_token_id": next_token_id, "previous_token_id": old_token_id},
            stage="range-token-rotate-intent-" + host.name,
        )
    secret_path = f"/etc/bigrae/runtime-token-{next_token_id}.json"
    token_list_raw = access.run(
        ["pveum", "user", "token", "list", range_cfg.runtime_user, "--output-format", "json"]
    ).stdout
    existing_ids = {
        str(item.get("tokenid"))
        for item in json.loads(token_list_raw)
        if isinstance(item, dict) and item.get("tokenid")
    }
    secret_exists = access.run(["test", "-f", secret_path], check=False).returncode == 0
    if next_token_id in existing_ids and not secret_exists:
        # One-time secret was lost before durable write: remove and mint cleanly.
        access.run(["pveum", "user", "token", "remove", range_cfg.runtime_user, next_token_id])
        existing_ids.discard(next_token_id)
    if next_token_id not in existing_ids:
        created = access.run(
            [
                "pveum",
                "user",
                "token",
                "add",
                range_cfg.runtime_user,
                next_token_id,
                "--privsep",
                "1",
                "--output-format",
                "json",
            ]
        ).stdout
        access.run(["tee", secret_path], input_text=created)
        access.run(["chmod", "0600", secret_path])
    _grant_token_acls(host, access, settings, next_token_id)
    allowed_tokens = {next_token_id, old_token_id} if old_token_id in existing_ids else {next_token_id}
    _verify_exact_runtime_acls(host, access, settings, next_token_id, allowed_token_ids=allowed_tokens)
    token_header = _read_remote_token_header(access, next_token_id)
    client, ca_sha = _build_api_client(host, settings, inputs, workdir, token_header)
    verify_runtime_token_confinement(
        client,
        node=host.name,
        vm_pool_id=range_cfg.vm_pool_id,
        storage_id=range_cfg.storage_id,
        zone_name=range_cfg.zone_name,
    )
    updated = {
        **existing,
        "runtime_token_id": f"{range_cfg.runtime_user}!{next_token_id}",
        "api_ca_sha256": ca_sha,
    }
    custody.record_host(host.name, updated, stage="range-token-rotated-" + host.name)
    if old_token_id != next_token_id:
        post_list_raw = access.run(
            ["pveum", "user", "token", "list", range_cfg.runtime_user, "--output-format", "json"]
        ).stdout
        post_ids = {
            str(item.get("tokenid"))
            for item in json.loads(post_list_raw)
            if isinstance(item, dict) and item.get("tokenid")
        }
        if old_token_id in post_ids:
            access.run(["pveum", "user", "token", "remove", range_cfg.runtime_user, old_token_id])
            verify_raw = access.run(
                ["pveum", "user", "token", "list", range_cfg.runtime_user, "--output-format", "json"]
            ).stdout
            verify_ids = {
                str(item.get("tokenid"))
                for item in json.loads(verify_raw)
                if isinstance(item, dict) and item.get("tokenid")
            }
            if old_token_id in verify_ids:
                raise DeploymentInputError("previous runtime Proxmox API token could not be revoked")
        access.run(["rm", "-f", f"/etc/bigrae/runtime-token-{old_token_id}.json"])
    custody.clear_pending(host.name, stage="range-token-rotate-complete-" + host.name)


def _import_host_images(
    host: RangeHost,
    access: HostAccess,
    settings: OnpremSettings,
    manifest: OnpremReleaseManifest,
    staged: Mapping[str, Path],
    custody: RangeHostCustodyState,
) -> None:
    """Transfer digest-verified images over SSH, verify on-host digest and Proxmox volume readback."""
    range_cfg = settings.range_hosts
    assert range_cfg is not None and manifest.range_hosts is not None
    existing = custody.retained_hosts().get(host.name)
    if existing is None:
        raise DeploymentInputError("image import requires an existing retained range-host custody record")
    installed_records: list[dict[str, object]] = []
    for image in manifest.range_hosts.approved_images:
        filename = f"{image.image_id}.{image.format}"
        local_path = staged[f"images/{filename}"]
        with local_path.open("rb") as handle:
            actual_sha = hashlib.file_digest(handle, "sha256").hexdigest()
        if "sha256:" + actual_sha != image.artifact.digest:
            raise DeploymentInputError("staged guest image digest verification failed before import")
        expected_vol = f"{range_cfg.template_storage_id}:{image.storage_content}/{filename}"
        remote_target = access.run(["pvesm", "path", expected_vol]).stdout.strip()
        if not remote_target.startswith("/"):
            raise DeploymentInputError("template storage did not resolve to an absolute local volume path")
        existing_check = access.run(["sha256sum", remote_target], check=False)
        existing_sha = (
            existing_check.stdout.strip().split()[0]
            if existing_check.returncode == 0 and existing_check.stdout.strip()
            else ""
        )
        if existing_sha != actual_sha:
            remote_tmp = f"{remote_target}.bigrae-tmp"
            access.run(["mkdir", "-p", str(Path(remote_target).parent)])
            access.runner.run(
                ["scp", "-F", str(access.config), str(local_path), f"{access.host}:{remote_tmp}"],
                sensitive=True,
                timeout=1800,
            )
            tmp_readback = access.run(["sha256sum", remote_tmp]).stdout.strip().split()[0]
            if tmp_readback != actual_sha:
                access.run(["rm", "-f", remote_tmp], check=False)
                raise DeploymentInputError("staged remote guest image digest mismatch; active volume preserved")
            access.run(["mv", "-f", remote_tmp, remote_target])
        readback = access.run(["sha256sum", remote_target]).stdout.strip().split()[0]
        if readback != actual_sha:
            raise DeploymentInputError("installed guest image digest does not match the approved release manifest")
        vol_list = json.loads(
            access.run(["pvesm", "list", range_cfg.template_storage_id, "--output-format", "json"]).stdout
        )
        if not any(isinstance(item, dict) and item.get("volid") == expected_vol for item in vol_list):
            raise DeploymentInputError("imported guest image is not visible through the declared template storage")
        installed_records.append(
            {
                "image_id": image.image_id,
                "role": image.role,
                "format": image.format,
                "storage_content": image.storage_content,
                "artifact_digest": image.artifact.digest,
                "provenance_digest": image.provenance_digest,
                "volume_id": expected_vol,
            }
        )
    updated = {**existing, "approved_images": installed_records}
    custody.record_host(host.name, updated, stage="range-images-imported-" + host.name)


@dataclass(frozen=True)
class _BaselineContext:
    """Shared inputs for verifying and optionally persisting a host baseline."""

    settings: OnpremSettings
    inputs: Path
    workdir: Path
    custody: RangeHostCustodyState
    persist: bool


def _verify_and_record_baseline(
    ctx: _BaselineContext,
    host: RangeHost,
    access: HostAccess,
    post_obs: Mapping[str, object],
    *,
    token_id: str,
) -> None:
    """Verify complete post-effect baseline (ZFS, storage, VNets, API probes) and optionally persist custody."""
    settings, inputs, workdir, custody, persist = ctx.settings, ctx.inputs, ctx.workdir, ctx.custody, ctx.persist
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    pools = post_obs.get("zfs_pools")
    if not isinstance(pools, dict) or range_cfg.zfs_pool_name not in pools:
        raise DeploymentInputError("post-effect ZFS pool readback is missing")
    pool = pools[range_cfg.zfs_pool_name]
    pool_guid = str(pool.get("guid", "")).strip() if isinstance(pool, dict) else ""
    enc_root = str(pool.get("encryption_root", "")).strip() if isinstance(pool, dict) else ""
    avail = pool.get("available_bytes") if isinstance(pool, dict) else None
    min_bytes = (range_cfg.reserve_storage_gib + range_cfg.min_free_storage_gib) * (1024**3)
    if (
        not pool_guid
        or not enc_root
        or pool.get("encrypted") is not True
        or pool.get("health") != "ONLINE"
        or pool.get("key_status") not in (None, "", "available")
        or type(avail) is not int
        or avail < min_bytes
    ):
        raise DeploymentInputError(
            "post-effect ZFS mirror identity, health, key status, encryption, or capacity failed"
        )
    storage_map = post_obs.get("proxmox_storage")
    if (
        not isinstance(storage_map, dict)
        or range_cfg.storage_id not in storage_map
        or range_cfg.template_storage_id not in storage_map
    ):
        raise DeploymentInputError("post-effect Proxmox guest or template storage readback is missing")
    expected_dataset = f"{range_cfg.zfs_pool_name}/{range_cfg.zfs_dataset_name}"
    guest_store = storage_map[range_cfg.storage_id]
    tpl_store = storage_map[range_cfg.template_storage_id]
    if (
        not isinstance(guest_store, dict)
        or guest_store.get("type") != "zfspool"
        or guest_store.get("pool") != expected_dataset
        or not isinstance(tpl_store, dict)
        or tpl_store.get("type") != "dir"
        or tpl_store.get("path") != f"/{expected_dataset}/templates"
    ):
        raise DeploymentInputError("post-effect Proxmox storage backing does not match declared encrypted dataset")
    sdn = post_obs.get("network_slots")
    zones = sdn.get("zones", {}) if isinstance(sdn, dict) else {}
    if not isinstance(zones, dict) or not isinstance(zones.get(range_cfg.zone_name), dict):
        raise DeploymentInputError("post-effect Simple SDN zone readback is missing")
    if zones[range_cfg.zone_name].get("type") != "simple":
        raise DeploymentInputError("post-effect SDN zone is not a Simple zone")
    vnets = sdn.get("vnets", {}) if isinstance(sdn, dict) else {}
    expected_vnets = [f"{range_cfg.vnet_prefix}{slot}" for slot in range(host.network_slot_limit)]
    if not isinstance(vnets, dict) or any(
        name not in vnets or vnets[name].get("zone") != range_cfg.zone_name for name in expected_vnets
    ):
        raise DeploymentInputError("post-effect Simple-zone VNet readback is incomplete or mismatched")
    _verify_exact_runtime_acls(host, access, settings, token_id)
    token_header = _read_remote_token_header(access, token_id)
    client, ca_sha = _build_api_client(host, settings, inputs, workdir, token_header)
    verify_runtime_token_confinement(
        client,
        node=host.name,
        vm_pool_id=range_cfg.vm_pool_id,
        storage_id=range_cfg.storage_id,
        zone_name=range_cfg.zone_name,
    )
    if not persist:
        return
    prior = custody.retained_hosts().get(host.name, {})
    prior_images = list(prior.get("approved_images", [])) if isinstance(prior.get("approved_images"), list) else []
    slots = [
        {"slot": slot, "zone": range_cfg.zone_name, "vnet": name, "bridge": name, "state": "baseline_allocated"}
        for slot, name in enumerate(expected_vnets)
    ]
    record = {
        "hardware_id": host.hardware_id,
        "machine_id": str(post_obs["machine_id"]),
        "pool_guid": pool_guid,
        "dataset": f"{range_cfg.zfs_pool_name}/{range_cfg.zfs_dataset_name}",
        "encryption_root": enc_root,
        "mirror_serials": list(pool.get("mirror_serials", host.data_disk_serials)),
        "storage_id": range_cfg.storage_id,
        "template_storage_id": range_cfg.template_storage_id,
        "vm_pool_id": range_cfg.vm_pool_id,
        "runtime_token_id": f"{range_cfg.runtime_user}!{token_id}",
        "api_ca_sha256": ca_sha,
        "api_cert_not_after": None,
        "approved_images": prior_images,
        "network_slots": slots,
    }
    custody.record_host(host.name, record, stage="range-custody-" + host.name)


def _bootstrap_all_hosts(
    ctx: _HostConfigContext,
    hosts: list[RangeHost],
    observations: Mapping[str, dict[str, object]],
    access: Mapping[str, HostAccess],
    custody: RangeHostCustodyState,
) -> None:
    """Run Ansible, re-observe, verify full baseline, and record custody for each host."""
    range_cfg = ctx.settings.range_hosts
    assert range_cfg is not None
    baseline_ctx = _BaselineContext(ctx.settings, ctx.inputs, ctx.workdir, custody, persist=True)
    for host in hosts:
        retained = custody.retained_hosts().get(host.name)
        pending = custody.pending_for(host.name)
        if retained is None and pending is not None and pending.get("kind") == "initial-bootstrap":
            raise DeploymentInputError(
                "interrupted initial range-host bootstrap requires explicit operator inspection before retry"
            )
        retained_guid = str(retained["pool_guid"]) if retained is not None else ""
        token_id = _active_token_id(host.name, ctx.settings, custody)
        if retained is None:
            custody.record_pending(
                host.name,
                {"kind": "initial-bootstrap", "zfs_pool_name": range_cfg.zfs_pool_name},
                stage="range-bootstrap-intent-" + host.name,
            )
        _configure_range_host(
            ctx,
            host,
            observations[host.name],
            access[host.name],
            active_token_id=token_id,
            retained_pool_guid=retained_guid,
            allow_existing_sdn=(retained is not None),
        )
        post_obs = _observe_range_hosts({host.name: access[host.name]})[host.name]
        _verify_and_record_baseline(baseline_ctx, host, access[host.name], post_obs, token_id=token_id)
        if retained is None:
            custody.clear_pending(host.name, stage="range-bootstrap-complete-" + host.name)
    ctx.state.checkpoint("range-ready")


def run_range_bootstrap(options: RangeRunOptions, *, runner: ProcessRunner | None = None) -> None:
    """Execute one release-gated `onprem-range` operation under the exclusive foundation lock."""
    runner = runner or ProcessRunner()
    config, settings, binding = _dedicated_range_settings(options.inputs)
    range_cfg = settings.range_hosts
    assert range_cfg is not None
    if options.mode not in {"bootstrap", "verify", "rotate-token", "import-images"}:
        raise DeploymentInputError("unsupported onprem-range mode")
    confirm_disks = bool(options.confirm_disks) and options.confirm_disks == config.deployment.name
    if options.confirm_disks and not confirm_disks:
        raise DeploymentInputError("--confirm-disks must exactly match the deployment name")
    predecessors = _predecessor_bindings(config, options.previous_release_digest)
    with tempfile.TemporaryDirectory(dir=options.state_root) as temporary:
        workdir = private_workdir(Path(temporary))
        # Verify signed release, tooling revision, and staged artifacts BEFORE mutating the foundation journal.
        manifest, staged = _verified_range_release(options.release, workdir, settings, runner)
        with foundation_state(options.state_root, binding=binding, allowed_range_predecessors=predecessors) as state:
            access = authenticated_access(
                settings,
                options.inputs,
                workdir,
                config.secrets["operator_ssh_key"],
                runner,
                hosts=settings.inventory.range_hosts,
                operator_user=range_cfg.operator_user,
            )
            custody = RangeHostCustodyState.load(state)
            observations = _observe_range_hosts(access)
            verify_all_range_hosts(
                settings,
                observations,
                installation_id=state.installation_id,
                retained_hosts=custody.retained_hosts(),
                confirm_disks=confirm_disks,
                expected_os_version=manifest.components.range_os.version,
                expected_proxmox_version=manifest.components.proxmox.version,
            )
            state.checkpoint("range-admitted")
            hosts = sorted(settings.inventory.range_hosts, key=lambda item: item.name)
            if options.mode == "verify":
                verify_ctx = _BaselineContext(settings, options.inputs, workdir, custody, persist=False)
                for host in hosts:
                    token_id = _active_token_id(host.name, settings, custody)
                    _verify_and_record_baseline(
                        verify_ctx, host, access[host.name], observations[host.name], token_id=token_id
                    )
            elif options.mode == "rotate-token":
                for host in hosts:
                    _rotate_host_token(host, access[host.name], settings, options.inputs, workdir, custody)
                state.checkpoint("range-token-rotation-verified")
            elif options.mode == "import-images":
                for host in hosts:
                    _import_host_images(host, access[host.name], settings, manifest, staged, custody)
                state.checkpoint("range-images-verified")
            else:
                host_ctx = _HostConfigContext(settings, state, workdir, options.inputs, runner, confirm_disks)
                _bootstrap_all_hosts(host_ctx, hosts, observations, access, custody)
