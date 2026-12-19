"""Dedicated P06 RabbitMQ quorum-queue and authenticated TLS Redis orchestrator."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from installation.loader import load_root_config
from installation.onprem_release import OnpremReleaseManifest
from installation.schema import RootConfig
from installation.settings_onprem import OnpremSettings

from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir
from onprem_artifacts import stage_messaging_artifacts, verified_manifest
from onprem_messaging_config import MessagingCredentials, load_or_create_credentials
from onprem_messaging_kube import RABBITMQ_APP, render_messaging_manifests
from onprem_state import MessagingCustodyState, foundation_state, verify_messaging_prerequisites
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
    full_dump = config.model_dump(mode="json")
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


def run_messaging(
    options: MessagingRunOptions,
    *,
    manifest_verifier: Callable[[Path, Path, OnpremSettings], OnpremReleaseManifest] = verified_manifest,
    apply_manifests: Callable[[list[JsonObject], dict[str, Path], MessagingCredentials], None] | None = None,
) -> JsonObject:
    """Validate release/custody, render restricted manifests, and record value-free state."""
    _, settings, binding, predecessors = compute_messaging_bindings(options.inputs)
    messaging = settings.messaging
    if messaging is None:
        raise DeploymentInputError("messaging settings are required")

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
            # Verify P02/P03/P04 completion on every run, including retries with matching binding.
            verify_messaging_prerequisites(state)
            custody = MessagingCustodyState.load(state)
            creds = load_or_create_credentials(state, messaging, custody)
            node_names = _stable_node_names(messaging.rabbitmq.namespace)
            digests = creds.public_digests()
            custody.update(
                "messaging-credentials-ready",
                rabbitmq_node_names=node_names,
                credential_generation=creds.generation,
                **digests,
            )

            def _image_ref(origin: str, digest: str) -> str:
                if not origin.startswith("oci://"):
                    raise DeploymentInputError("messaging component origin must use an explicit oci:// repository")
                return f"{origin.removeprefix('oci://')}@{digest}"

            manifests = render_messaging_manifests(
                messaging,
                rabbitmq_image=_image_ref(manifest.components.rabbitmq.origin, manifest.components.rabbitmq.digest),
                redis_image=_image_ref(manifest.components.redis.origin, manifest.components.redis.digest),
                storage_class=options.storage_class,
            )
            custody.update("messaging-manifests-rendered")
            if apply_manifests is None:
                raise DeploymentInputError(
                    "onprem-messaging live apply and readback are not configured; services were not installed"
                )
            apply_manifests(manifests, staged, creds)
            custody.update("messaging-applied")
            return {
                "status": "ok",
                "installation_id": state.installation_id,
                "stage": state.stage,
                "rabbitmq_nodes": node_names,
                "manifest_count": len(manifests),
                "credential_generation": creds.generation,
            }
