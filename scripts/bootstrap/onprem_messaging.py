"""Dedicated P06 RabbitMQ quorum-queue and authenticated TLS Redis orchestrator."""

from __future__ import annotations

import copy
import hashlib
import json
import shlex
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from installation.loader import load_root_config
from installation.onprem_release import OnpremReleaseManifest
from installation.schema import RootConfig
from installation.settings_onprem import OnpremSettings

from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir
from gcp_process import ProcessRunner
from onprem_access import HostAccess, authenticated_access, reference_value
from onprem_artifacts import stage_messaging_artifacts, verified_manifest
from onprem_kube import ROLLOUT_TIMEOUT
from onprem_kube import apply as apply_kube
from onprem_messaging_config import MessagingCredentials, load_or_create_credentials
from onprem_messaging_kube import (
    RABBITMQ_APP,
    REDIS_APP,
    render_messaging_manifests,
    render_messaging_secrets,
)
from onprem_messaging_probes import (
    ClusterMessagingProbeTransport,
    MessagingProbeTransport,
    run_messaging_probes,
)
from onprem_state import (
    MessagingCustodyState,
    canonical_binding_dump,
    foundation_state,
    verify_messaging_prerequisites,
)
from onprem_storage_manifests import BLOCK_STORAGE_CLASS
from onprem_types import JsonObject


@dataclass(frozen=True)
class MessagingRunOptions:
    """Explicit CLI options for ``onprem-messaging`` installation."""

    inputs: Path
    release: Path
    state: Path
    storage_class: str = BLOCK_STORAGE_CLASS


def compute_messaging_bindings(inputs: Path) -> tuple[RootConfig, OnpremSettings, str, tuple[str, ...]]:
    """Load dedicated settings and compute active plus authorized P03+P04 predecessor bindings."""
    config = load_root_config(inputs / "bigrae.yaml")
    if config.backend != "onprem" or config.deployment.profile != "dedicated":
        raise DeploymentInputError("messaging installation requires the dedicated on-prem installation contract")
    settings = OnpremSettings.model_validate(config.settings)
    if (
        settings.foundation is None
        or settings.storage is None
        or settings.openbao is None
        or settings.messaging is None
    ):
        raise DeploymentInputError(
            "messaging installation requires explicit foundation, storage, openbao, and messaging settings"
        )
    full_dump = canonical_binding_dump(config.model_dump(mode="json"))
    binding = hashlib.sha256(json.dumps(full_dump, sort_keys=True).encode()).hexdigest()
    predecessors: list[str] = []
    for include_none in (True, False):
        candidate = copy.deepcopy(full_dump)
        if include_none:
            candidate["settings"]["messaging"] = None
        else:
            candidate["settings"].pop("messaging", None)
        predecessors.append(hashlib.sha256(json.dumps(candidate, sort_keys=True).encode()).hexdigest())
    return config, settings, binding, tuple(predecessors)


def _verified_messaging_release(
    release: Path,
    workdir: Path,
    settings: OnpremSettings,
    *,
    manifest_verifier: Callable[[Path, Path, OnpremSettings], OnpremReleaseManifest] = verified_manifest,
) -> tuple[OnpremReleaseManifest, dict[str, Path]]:
    """Verify signed release, checkout revision, and digest-pinned messaging archives."""
    from gcp_deploy import GcpDeployError, check_tooling_revision

    manifest = manifest_verifier(release, workdir, settings)
    try:
        check_tooling_revision(manifest.source_revision, repo_root=get_repo_root())
    except GcpDeployError:
        raise DeploymentInputError(
            "messaging installation requires unmodified tooling at the admitted release revision"
        ) from None
    if manifest.messaging is None:
        raise DeploymentInputError("messaging release requires complete RabbitMQ and Redis artifacts")
    staged = stage_messaging_artifacts(release, private_workdir(workdir / "messaging-release"), manifest)
    return manifest, staged


def _stable_node_names(namespace: str) -> list[str]:
    """Return the three deterministic RabbitMQ StatefulSet broker node names."""
    return [f"rabbit@{RABBITMQ_APP}-{i}.rabbitmq-nodes.{namespace}.svc.cluster.local" for i in range(3)]


def _image_ref(origin: str, digest: str) -> str:
    """Require an explicit ``oci://`` repository origin before building a pinned image reference."""
    if not origin.startswith("oci://"):
        raise DeploymentInputError("messaging component origin must use an explicit oci:// repository")
    return f"{origin.removeprefix('oci://')}@{digest}"


def _import_messaging_archive(
    access: Mapping[str, HostAccess],
    settings: OnpremSettings,
    *,
    archive_path: Path,
    remote_name: str,
    expected_digest: str,
) -> None:
    """Upload, digest-verify without symlinks, and import one image archive onto every platform host."""
    remote_archive = f"/var/lib/rancher/rke2/agent/images/{remote_name}"
    expected_hex = expected_digest.removeprefix("sha256:")
    verify_and_stage_py = (
        "import hashlib, os, stat, sys; "
        "src, dst, exp = sys.argv[1], sys.argv[2], sys.argv[3]; "
        "fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW); "
        "st = os.fstat(fd); "
        "assert stat.S_ISREG(st.st_mode); "
        "f = os.fdopen(fd, 'rb'); data = f.read(); f.close(); "
        "assert hashlib.sha256(data).hexdigest() == exp; "
        "out = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600); "
        "os.fchmod(out, 0o600); "
        "of = os.fdopen(out, 'wb'); of.write(data); of.flush(); os.fsync(of.fileno()); of.close()"
    )
    for host in sorted(settings.inventory.platform_hosts, key=lambda item: item.name):
        target = access[host.name]
        stage_dir = target.runner.run(
            ["ssh", "-F", str(target.config), target.host, "umask 077 && mktemp -d"],
            sensitive=True,
            timeout=30,
        ).stdout.strip()
        staged_file = f"{stage_dir}/{remote_name}"
        try:
            target.runner.run(
                ["scp", "-F", str(target.config), str(archive_path), f"{target.host}:{staged_file}"],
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


@dataclass(frozen=True)
class _ApplyContext:
    """Bundled verified inputs for applying messaging archives, manifests, and Secrets."""

    config: RootConfig
    settings: OnpremSettings
    options: MessagingRunOptions
    workdir: Path
    manifest: OnpremReleaseManifest
    staged: dict[str, Path]
    manifests: list[JsonObject]
    creds: MessagingCredentials
    runner: ProcessRunner


def _apply_via_host_access(ctx: _ApplyContext) -> HostAccess:
    """Import verified archives, apply restricted manifests and Secrets, and wait for StatefulSets."""
    messaging = ctx.settings.messaging
    if messaging is None or ctx.manifest.messaging is None:
        raise DeploymentInputError("messaging settings and release artifacts are required")
    ca_pem = reference_value(ctx.settings.ca_bundle_ref, ctx.options.inputs)
    rmq_cert = reference_value("file:tls/rabbitmq.crt", ctx.options.inputs)
    rmq_key = reference_value("file:tls/rabbitmq.key", ctx.options.inputs)
    redis_cert = reference_value("file:tls/redis.crt", ctx.options.inputs)
    redis_key = reference_value("file:tls/redis.key", ctx.options.inputs)
    access = authenticated_access(
        ctx.settings, ctx.options.inputs, ctx.workdir, ctx.config.secrets["operator_ssh_key"], ctx.runner
    )
    _import_messaging_archive(
        access,
        ctx.settings,
        archive_path=ctx.staged["rabbitmq-images.tar.zst"],
        remote_name="rabbitmq-images.tar.zst",
        expected_digest=ctx.manifest.messaging.rabbitmq_image_archive.digest,
    )
    _import_messaging_archive(
        access,
        ctx.settings,
        archive_path=ctx.staged["redis-images.tar.zst"],
        remote_name="redis-images.tar.zst",
        expected_digest=ctx.manifest.messaging.redis_image_archive.digest,
    )
    primary = access[min(ctx.settings.inventory.platform_hosts, key=lambda item: item.name).name]
    secrets_objs = render_messaging_secrets(
        messaging,
        ctx.creds,
        ca_pem=ca_pem,
        rabbitmq_cert_pem=rmq_cert,
        rabbitmq_key_pem=rmq_key,
        redis_cert_pem=redis_cert,
        redis_key_pem=redis_key,
    )
    apply_kube(primary, [*ctx.manifests, *secrets_objs])
    primary.kubectl(
        "rollout", "status", f"statefulset/{RABBITMQ_APP}", "-n", messaging.rabbitmq.namespace, ROLLOUT_TIMEOUT
    )
    primary.kubectl("rollout", "status", f"statefulset/{REDIS_APP}", "-n", messaging.redis.namespace, ROLLOUT_TIMEOUT)
    return primary


def run_messaging(
    options: MessagingRunOptions,
    *,
    manifest_verifier: Callable[[Path, Path, OnpremSettings], OnpremReleaseManifest] = verified_manifest,
    apply_manifests: Callable[[list[JsonObject], dict[str, Path], MessagingCredentials], None] | None = None,
    probe_transport: MessagingProbeTransport | None = None,
    runner: ProcessRunner | None = None,
) -> JsonObject:
    """Validate release/custody, install restricted RabbitMQ/Redis, verify probes, and record state."""
    config, settings, binding, predecessors = compute_messaging_bindings(options.inputs)
    messaging = settings.messaging
    if messaging is None:
        raise DeploymentInputError("messaging settings are required")
    active_runner = runner or ProcessRunner()

    with tempfile.TemporaryDirectory(prefix="bigrae-messaging-") as tmp:
        workdir = private_workdir(Path(tmp))
        manifest, staged = _verified_messaging_release(
            options.release, workdir, settings, manifest_verifier=manifest_verifier
        )
        with foundation_state(
            options.state,
            binding=binding,
            messaging_predecessor_bindings=predecessors,
        ) as state:
            expected_hosts = [host.name for host in settings.inventory.platform_hosts]
            verify_messaging_prerequisites(state, expected_hosts=expected_hosts)
            custody = MessagingCustodyState.load(state)
            creds = load_or_create_credentials(state, messaging, custody)
            node_names = _stable_node_names(messaging.rabbitmq.namespace)
            custody.update(
                "messaging-credentials-ready",
                rabbitmq_node_names=node_names,
                credential_generation=creds.generation,
                **creds.public_digests(),
            )
            manifests = render_messaging_manifests(
                messaging,
                rabbitmq_image=_image_ref(manifest.components.rabbitmq.origin, manifest.components.rabbitmq.digest),
                redis_image=_image_ref(manifest.components.redis.origin, manifest.components.redis.digest),
                storage_class=options.storage_class,
            )
            custody.update("messaging-manifests-rendered")

            primary_access: HostAccess | None = None
            if apply_manifests is not None:
                apply_manifests(manifests, staged, creds)
            else:
                primary_access = _apply_via_host_access(
                    _ApplyContext(
                        config=config,
                        settings=settings,
                        options=options,
                        workdir=workdir,
                        manifest=manifest,
                        staged=staged,
                        manifests=manifests,
                        creds=creds,
                        runner=active_runner,
                    )
                )
            custody.update("messaging-applied")

            active_transport = probe_transport
            if active_transport is None and primary_access is not None:
                active_transport = ClusterMessagingProbeTransport(
                    primary_access,
                    rabbitmq_namespace=messaging.rabbitmq.namespace,
                    redis_namespace=messaging.redis.namespace,
                )
            if active_transport is None:
                raise DeploymentInputError("messaging native verification transport is required before completion")

            report = run_messaging_probes(
                active_transport,
                messaging,
                probe_user=creds.rabbitmq_probe_user,
                probe_password=creds.rabbitmq_probe_password,
                redis_password=creds.redis_password,
            )
            custody.update("messaging-probed", verified_probes=report.results)
            if not report.all_passed():
                raise DeploymentInputError("messaging native verification probes failed; readiness remains closed")
            custody.update("messaging-ready", verified_probes=report.results)
            return {
                "status": "ok",
                "installation_id": state.installation_id,
                "stage": state.stage,
                "rabbitmq_nodes": node_names,
                "manifest_count": len(manifests),
                "credential_generation": creds.generation,
                "verified_probes": report.results,
            }
