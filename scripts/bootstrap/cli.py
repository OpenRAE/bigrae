"""Command-line wiring for the bootstrap deployment CLI."""

import argparse
import contextlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path

from account_recovery import AwsTarget, account_recovery
from bootstrap_core import (
    HELP_AWS_PROFILE,
    HELP_DRY_RUN,
    GDCBootstrapConfig,
    RepositoryIdentityError,
    error,
    get_default_gdc_project_id,
    info,
    resolve_github_repository,
    run_cmd,
    set_assume_yes,
    success,
    warn,
)
from gcp_base_images import (
    BaseImageError,
    import_selection,
    newest_publications,
    range_images_from_imports,
    render_range_image_env,
    resolve_selection,
)
from gcp_cli import LIFECYCLE_COMMANDS, add_lifecycle_subparsers, dispatch_lifecycle
from gcp_config_store import write_range_images
from gcp_control_plane import gdc_bootstrap_cluster
from gcp_foundation import bootstrap_gcp_foundation
from preflight import Cloud, Mode, preflight_gate

try:
    from gcp_runner import get_gcp_runner_config, provision_and_register_gcp_runners

    GCP_RUNNER_AVAILABLE = True
except ImportError:
    GCP_RUNNER_AVAILABLE = False

HELP_HEADLESS = "Non-interactive preflight: fail on missing prerequisites without prompting (auto-detected off a TTY)"
HELP_YES = (
    "Assume 'yes' for routine confirmation prompts so the bootstrap can run without a TTY "
    "(issue #1639). Does NOT authorize destructive cleanup; the leftover sweep has its own opt-in."
)
_PREFLIGHT_COMPONENTS = ("deploy",)


def gcp_runners_deployment(
    env: str,
    project_id: str,
    region: str,
    zone: str,
    *,
    dry_run: bool = False,
    runner_count: int | None = None,
    labels: str | None = None,
) -> None:
    """Provision + register GCP-native self-hosted runners (issue #1546).

    The GCP counterpart to :func:`runners_deployment`: Terraform provisions the
    GCE fleet plus a mandatory dedicated custom VPC (ADR-008-R8, no opt-out),
    then each runner is registered over ``gcloud compute ssh --tunnel-through-iap``
    with a per-runner token delivered over stdin and verified online + labeled via
    the GitHub runners API. Tokens are minted per runner and never persisted (see
    gcp_runner.py). Uses the operator's default gcloud/ADC identity (no profile).
    """
    if not GCP_RUNNER_AVAILABLE:
        error("GCP runner module not available - cannot provision GCP runners")
        sys.exit(1)
    if not project_id:
        error("GCP runner provisioning requires --project-id (or PANW_GCP_DEV / repo-root .env)")
        sys.exit(1)

    # Resolve the repository without treating the GCP environment as an AWS tier.
    repository = resolve_github_repository()
    runner_config = get_gcp_runner_config(
        env=env,
        project_id=project_id,
        region=region,
        zone=zone,
        github_org=repository["github_org"],
        github_repo=repository["github_repo"],
        labels=labels,
    )
    provision_and_register_gcp_runners(
        runner_config,
        dry_run=dry_run,
        runner_count=runner_count,
    )


def _guest_base_images(release_manifest: str) -> dict[str, str]:
    """Return the guest images that the release manifest names."""
    from installation.errors import InstallationConfigError
    from installation.gcp_release import load_release_manifest

    selected = release_manifest or os.environ.get("BIGRAE_RELEASE_MANIFEST", "")
    if not selected:
        raise BaseImageError("a release manifest is required; pass --release-manifest or use the deployer image")
    try:
        return dict(load_release_manifest(Path(selected)).base_images)
    except InstallationConfigError as exc:
        raise BaseImageError(str(exc)) from None


def _guest_trust(store_trust: object | None, repository_id: str, owner_id: str) -> tuple[str, str]:
    """Resolve the signer trust from the flags or from ``settings.release_trust`` of the bundle."""
    configured = (
        (str(store_trust.github_repository_id), str(store_trust.github_owner_id))  # type: ignore[attr-defined]
        if store_trust is not None
        else ("", "")
    )
    if repository_id or owner_id:
        if store_trust is not None and (repository_id, owner_id) != configured:
            raise BaseImageError("the trusted repository flags conflict with settings.release_trust")
        configured = (repository_id, owner_id)
    if not all(configured):
        raise BaseImageError(
            "guest image verification needs settings.release_trust in the bundle, "
            "or --trusted-repository-id and --trusted-owner-id"
        )
    return configured


def _no_cloud_token() -> str:
    """Refuse a cloud token: the public release registry is read anonymously."""
    raise BaseImageError("the release registry must be readable without cloud credentials")


def print_release_base_images(registry: str, repository_id: str, owner_id: str) -> dict[str, str]:
    """Print the newest verified guest image of each role, for a release to record (#2679, #2668).

    It needs no GCP project. Standard output carries only the JSON, so the release
    workflow can parse it; the progress lines go to standard error.
    """
    from gcp_oci import OciClient
    from gcp_provenance import default_verifier

    repository_id, owner_id = _guest_trust(None, repository_id, owner_id)
    with contextlib.redirect_stdout(sys.stderr):
        newest = newest_publications(registry)
        resolve_selection(
            newest,
            repository_id=repository_id,
            owner_id=owner_id,
            oci=OciClient(_no_cloud_token),
            verifier=default_verifier(),
        )
    print(json.dumps(newest, indent=2, sort_keys=True))
    return newest


def gcp_base_images_import(
    project_id: str,
    region: str,
    *,
    store: str = "",
    release_manifest: str = "",
    release_source: str = "",
    trust: tuple[str, str] = ("", ""),
    dry_run: bool = False,
) -> dict[str, str]:
    """Verify and import the guest images that a release names, and record their references.

    ``trust`` holds the signing repository and owner IDs from the command flags; with
    ``store`` they must match ``settings.release_trust`` of the bundle.

    Every role is verified before any change: the digest-verified OCI manifest, the artifact
    contract, and a Sigstore bundle that satisfies the trust anchor at the build revision,
    from a protected build branch (#2668). The import holds the deployment lock of
    ``store``, reuses unchanged images, and writes ``range-images.json`` after every role is
    ready; without ``store`` it prints the references. No GitHub service is used.
    """
    from gcp_inputs import load_deployment_inputs, private_workdir
    from gcp_lock import acquire_lock, release_lock
    from gcp_oci import OciClient
    from gcp_prereqs import access_token
    from gcp_process import ProcessRunner
    from gcp_provenance import default_verifier

    if not project_id:
        error("gcp-images requires --project-id (the range project the images import into)")
        sys.exit(1)
    base_images = _guest_base_images(release_manifest)
    runner = ProcessRunner()
    with tempfile.TemporaryDirectory(prefix="bigrae-gcp-images-") as scratch:
        workdir = private_workdir(Path(scratch))
        store_trust = None
        if store:
            inputs = load_deployment_inputs(store, workdir, runner, {})
            store_trust = inputs.settings.release_trust  # type: ignore[attr-defined]
        repository_id, owner_id = _guest_trust(store_trust, *trust)
        artifacts = resolve_selection(
            base_images,
            repository_id=repository_id,
            owner_id=owner_id,
            oci=OciClient(lambda: access_token(runner, {})),
            verifier=default_verifier(),
            release_source=release_source,
        )
        _validate_base_image_auth()
        lock = None
        if store and not dry_run:
            lock = acquire_lock(runner, store, {}, command="gcp-images", run_id=uuid.uuid4().hex, workdir=workdir)
        try:
            imported = import_selection(artifacts, project=project_id, region=region, dry_run=dry_run)
            images = range_images_from_imports(render_range_image_env(imported))
            if dry_run:
                info("[DRY-RUN] Would record range images: " + ", ".join(sorted(images)))
                return images
            if store:
                write_range_images(store, images)
                success(f"Recorded {', '.join(sorted(images))} in {store}")
            else:
                print(json.dumps(images, indent=2, sort_keys=True))
            return images
        finally:
            if lock is not None:
                release_lock(runner, lock, {})


def _validate_base_image_auth(*, command_runner: Callable[..., object] = run_cmd) -> None:
    """Validate the existing gcloud session without mutation."""
    result = command_runner(
        ["gcloud", "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"], check=False, capture=True
    )
    if result is None or getattr(result, "returncode", 1) != 0 or not (getattr(result, "stdout", "") or "").strip():
        raise BaseImageError("gcloud authentication is required before importing base images")


def _missing_dependency_lines(commands: dict[str, str]) -> list[str]:
    """Return formatted '  - cmd: desc' lines for each command not found on PATH."""
    return [f"  - {cmd}: {desc}" for cmd, desc in commands.items() if not shutil.which(cmd)]


# Tool -> install-hint. `_required_tools` selects the subset a command needs.
_TOOL_HINTS = {
    "git": "Git - https://git-scm.com/downloads",
    "aws": "AWS CLI - https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html",
    "terraform": "Terraform - https://developer.hashicorp.com/terraform/downloads",
    "gcloud": "Google Cloud CLI - https://cloud.google.com/sdk/docs/install",
    "gh": "GitHub CLI - https://cli.github.com/",
    "ssh-keygen": "OpenSSH client tools - https://www.openssh.com/",
    "docker": "Docker - https://docs.docker.com/engine/install/",
    "kubectl": "kubectl - https://kubernetes.io/docs/tasks/tools/",
    "helm": "Helm - https://helm.sh/docs/intro/install/",
    "oras": "ORAS CLI - https://oras.land/docs/installation",
    "trivy": "Trivy - https://trivy.dev/latest/getting-started/installation/",
}


def _required_tools(command: str | None, cloud: str | None) -> set[str]:
    """Return the set of required CLI tools for a bootstrap command."""
    if command == "gcp-foundation":
        return {"gcloud", "terraform"}
    if command == "gcp-images":
        return {"gcloud", "oras"}
    if command in {"gcp-images-verify", "preflight"}:
        # Image verification runs in-process. Preflight owns its revision-aware
        # cloud tool checks in the shared gate.
        return set()
    if command == "gdc-bootstrap":
        return {"gcloud", "ssh-keygen"}
    if command == "runners":
        # GCP runners use gcloud + ADC with gh + terraform.
        return {"git", "gh", "gcloud", "terraform"}
    if command == "aws-foundation":
        return {"aws", "terraform"}
    if command == "aws-config":
        return {"aws"}
    if command == "aws-deploy":
        return {"aws", "terraform", "kubectl", "helm", "oras", "trivy"}
    if command == "aws-destroy":
        return {"aws", "terraform", "kubectl", "helm"}
    return {"git"}


# GCP commands that never use GitHub (#2571); they get no gh recommendation.
_GITHUB_FREE_COMMANDS = frozenset(
    {
        "gcp-foundation",
        "gcp-images",
        "gcp-images-verify",
        "gdc-bootstrap",
        "preflight",
        "aws-foundation",
        "aws-config",
        "aws-deploy",
        "aws-destroy",
    }
)


def check_dependencies(
    command: str | None = None,
    cloud: str | None = None,
) -> None:
    """Check command-specific dependencies before starting."""
    required = {tool: _TOOL_HINTS[tool] for tool in _required_tools(command, cloud)}
    optional = (
        {}
        if command in _GITHUB_FREE_COMMANDS
        else {"gh": "GitHub CLI - https://cli.github.com/ (recommended for automating GitHub secrets)"}
    )

    missing_required = _missing_dependency_lines(required)
    missing_optional = _missing_dependency_lines(optional)

    if missing_required:
        error("Missing required dependencies:")
        for item in missing_required:
            print(item, file=sys.stderr)
        sys.exit(1)

    if missing_optional:
        warn("Missing optional dependencies (some automation features will be unavailable):")
        for item in missing_optional:
            print(item)
        print()


def _add_runners_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Wire the GCP `runners` subcommand (issue #1546).

    It provisions into the target GCP project (dev-tenant containment) with a
    dedicated runner VPC and IAP-only registration. AWS has no runner (#2573).
    """
    runners_parser = subparsers.add_parser(
        "runners",
        help="Provision and auto-register GCP self-hosted GitHub Actions runners in a dedicated runner VPC",
    )
    runners_parser.add_argument(
        "--cloud", choices=[Cloud.GCP.value], default=Cloud.GCP.value, help="Target cloud (GCP only)"
    )
    runners_parser.add_argument("--env", required=True, help="Environment, for example gcp-dev")
    runners_parser.add_argument("--dry-run", action="store_true", help=HELP_DRY_RUN)
    runners_parser.add_argument(
        "--runner-count",
        type=int,
        default=None,
        help="Override runner_count for this apply (defaults to the runner tfvars value).",
    )
    # GCP uses the operator's default gcloud/ADC identity, so there is no --profile.
    runners_parser.add_argument(
        "--project-id",
        default=get_default_gdc_project_id(),
        help="GCP project ID to provision runners into (defaults to PANW_GCP_DEV or repo-root .env)",
    )
    runners_parser.add_argument("--region", default="us-central1", help="GCP region")
    runners_parser.add_argument("--zone", default="us-central1-a", help="GCP compute zone")
    runners_parser.add_argument(
        "--labels",
        default=None,
        help="Custom runner label set (defaults to the environment name, e.g. gcp-dev)",
    )


def _add_gdc_bootstrap_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Wire `gdc-bootstrap`: build the legacy GDC VM Runtime substrate only.

    The GKE control plane and the GCE range plane deploy through `gcp-deploy` (#2571).
    """
    gdc_parser = subparsers.add_parser(
        "gdc-bootstrap",
        help="Build the legacy Google Distributed Cloud VM Runtime substrate (GDC range backend only)",
    )
    gdc_parser.add_argument(
        "--project-id",
        default=get_default_gdc_project_id(),
        help="GCP project ID (defaults to PANW_GCP_DEV or repo-root .env)",
    )
    gdc_parser.add_argument(
        "--environment", default="gcp-dev", help="Deployment name that the substrate secrets use (default gcp-dev)"
    )
    gdc_parser.add_argument("--cluster-id", default="cluster1", help="Cluster name / prefix")
    gdc_parser.add_argument("--region", default="us-central1", help="Cluster region")
    gdc_parser.add_argument("--zone", default="us-central1-a", help="Compute Engine zone")
    gdc_parser.add_argument("--google-account-email", help="Optional Google identity to grant cluster-admin")
    gdc_parser.add_argument("--docker-package-version", default="", help="Approved exact Ubuntu docker.io version")
    gdc_parser.add_argument("--kubectl-version", default="", help="Approved exact kubectl release, including v prefix")
    gdc_parser.add_argument("--kubectl-sha256", default="", help="Approved kubectl SHA-256")
    gdc_parser.add_argument("--bmctl-sha256", default="", help="Approved bmctl SHA-256")
    gdc_parser.add_argument("--dry-run", action="store_true", help=HELP_DRY_RUN)
    gdc_parser.add_argument("--yes", action="store_true", help=HELP_YES)


def _add_gcp_images_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Wire `gcp-images`: verify and import the guest images that a release selects (#2309, #2668)."""
    images_parser = subparsers.add_parser(
        "gcp-images",
        help="Verify and import the guest images that a release names as native GCE images, and record them",
    )
    images_parser.add_argument("--project-id", default="", help="GCP project the range guest images import into")
    images_parser.add_argument(
        "--release-manifest",
        default="",
        help="Release manifest (default: the deployer image's, from BIGRAE_RELEASE_MANIFEST)",
    )
    images_parser.add_argument(
        "--release-source",
        default="",
        help="Mirror registry prefix that holds <prefix>/gce-<role>@<release digest>",
    )
    images_parser.add_argument(
        "--store",
        default="",
        help="Deployment config bucket prefix (gs://<bucket>[/<prefix>]): trust anchor, lock, and range-images.json",
    )
    images_parser.add_argument("--trusted-repository-id", default="", help="Immutable ID of the signing repository")
    images_parser.add_argument("--trusted-owner-id", default="", help="Immutable ID of the signing repository owner")
    images_parser.add_argument("--region", default="us-central1", help="Region for the temporary transfer bucket")
    images_parser.add_argument("--dry-run", action="store_true", help=HELP_DRY_RUN)
    images_parser.add_argument(
        "--resolve",
        action="store_true",
        help="Print the newest verified guest image of each role as JSON, for a release; import nothing",
    )
    images_parser.add_argument(
        "--registry", default="", help="With --resolve: the release registry prefix, ghcr.io/<owner>/<repository>"
    )


def _add_aws_lifecycle_subparsers(subparsers: argparse._SubParsersAction) -> None:
    """Add the GitHub-less AWS lifecycle commands (#2573, ADR-073)."""
    foundation = subparsers.add_parser(
        "aws-foundation", help="Create the state and config buckets and the deploy role of one AWS deployment"
    )
    foundation.add_argument("--environment", required=True, help="Deployment name (3-20 characters)")
    foundation.add_argument("--region", required=True, help="AWS region")
    foundation.add_argument("--state-bucket", required=True, help="Terraform state bucket name")
    foundation.add_argument("--config-bucket", required=True, help="Deployment config bucket name")
    foundation.add_argument(
        "--operator-principal-arn",
        action="append",
        default=[],
        required=True,
        help="IAM user or role ARN that may assume the deploy role (repeatable)",
    )
    foundation.add_argument("--profile", default="", help="AWS named profile with administrator credentials")
    foundation.add_argument("--dry-run", action="store_true", help=HELP_DRY_RUN)

    config = subparsers.add_parser("aws-config", help="Validate a local AWS bundle and publish it to S3")
    config.add_argument("--inputs", required=True, help="Local deployment input directory")
    config.add_argument("--store", required=True, help="Deployment config bucket prefix, s3://<bucket>[/<prefix>]")
    config.add_argument("--profile", default="", help=HELP_AWS_PROFILE)

    for name, help_text in (
        ("aws-deploy", "Install or update one AWS deployment from a published release"),
        ("aws-destroy", "Tear down one AWS deployment"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument("--store", help="Deployment config bucket prefix, s3://<bucket>[/<prefix>]")
        source.add_argument("--inputs", help="Local deployment input directory")
        command.add_argument("--environment", default="", help="Deployment name (default: deployment.name)")
        command.add_argument("--profile", default="", help="AWS named profile that assumes the deploy role")
        command.add_argument("--break-lock", action="store_true", help="Remove a stale deployment lock first")
        command.add_argument("--dry-run", action="store_true", help=HELP_DRY_RUN)
    deploy = subparsers.choices["aws-deploy"]
    deploy.add_argument("--release-manifest", default="", help="Release manifest (default: the deployer image's)")
    deploy.add_argument("--release-source", default="", help="Mirror registry prefix with the release images")
    deploy.add_argument("--identity-cutover-facts", default="", help="Private 0600 identity cutover facts JSON")
    deploy.add_argument("--identity-bootstrap-facts", default="", help="Private 0600 identity bootstrap facts JSON")
    deploy.add_argument("--catalog-credential-file", default="", help="Private 0600 native bearer proof file")
    subparsers.choices["aws-destroy"].add_argument(
        "--confirm", required=True, help="The deployment name, to confirm the teardown"
    )


def _add_preflight_and_recovery_subparsers(subparsers: argparse._SubParsersAction) -> None:
    """Add prerequisite validation and account-leftover recovery commands."""
    preflight_parser = subparsers.add_parser(
        "preflight", help="Validate deploy prerequisites (tools, secrets, config) without making changes"
    )
    preflight_parser.add_argument("--cloud", required=True, choices=[c.value for c in Cloud], help="Target cloud")
    preflight_parser.add_argument("--env", required=True, help="Environment (e.g. dev, prod, gcp-dev)")
    preflight_parser.add_argument(
        "--component",
        choices=sorted(_PREFLIGHT_COMPONENTS),
        default=None,
        help="Deployment component or protected-environment boundary to validate",
    )
    preflight_parser.add_argument("--headless", action="store_const", const=True, default=None, help=HELP_HEADLESS)
    gcp_inputs = preflight_parser.add_mutually_exclusive_group()
    gcp_inputs.add_argument("--store", default="", help="GCP only: deployment config bucket prefix to validate")
    gcp_inputs.add_argument("--inputs", default="", help="GCP only: local deployment input directory to validate")

    recovery_parser = subparsers.add_parser(
        "account-recovery",
        help="Detect (and optionally --sweep) leftover AWS resources from an incomplete prior teardown",
    )
    recovery_parser.add_argument("--env", required=True, help="Deployment name")
    recovery_parser.add_argument("--region", required=True, help="Deployment AWS region")
    recovery_parser.add_argument("--profile", required=True, help=HELP_AWS_PROFILE)
    recovery_parser.add_argument(
        "--sweep",
        action="store_true",
        help="Delete the owned leftovers (explicit destructive opt-in; detection is read-only without it)",
    )
    recovery_parser.add_argument("--dry-run", action="store_true", help=HELP_DRY_RUN)
    recovery_parser.add_argument("--yes", action="store_true", help=HELP_YES)


_HELP_ONPREM_INPUTS = "Private input directory containing bigrae.yaml"
_HELP_ONPREM_STATE = "Retained private operator custody directory"
_ERR_REASON_PREFIX = "Reason: "
_ERR_STAGE_PREFIX = "Last recorded stage: "


def _add_onprem_messaging_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Register the dedicated P06 RabbitMQ and Redis subcommand."""
    messaging = subparsers.add_parser(
        "onprem-messaging",
        help="Install dedicated RabbitMQ quorum queues and authenticated TLS Redis",
    )
    messaging.add_argument("--inputs", required=True, help=_HELP_ONPREM_INPUTS)
    messaging.add_argument("--release", required=True, help="Approved complete messaging release directory")
    messaging.add_argument("--state", required=True, help=_HELP_ONPREM_STATE)
    messaging.add_argument(
        "--storage-class",
        default="dedicated-ceph-block",
        help="Ceph RBD StorageClass for durable RabbitMQ and optional Redis volumes",
    )


def _add_onprem_database_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Register the dedicated CloudNativePG PostgreSQL subcommand."""
    onprem_database = subparsers.add_parser(
        "onprem-database", help="Install dedicated CloudNativePG PostgreSQL services"
    )
    onprem_database.add_argument("--inputs", required=True, help=_HELP_ONPREM_INPUTS)
    onprem_database.add_argument("--release", required=True, help="Approved complete database release directory")
    onprem_database.add_argument("--state", required=True, help=_HELP_ONPREM_STATE)
    onprem_database.add_argument("--server-cert-ref", required=True, help="Confined reference to server TLS cert")
    onprem_database.add_argument("--server-key-ref", required=True, help="Confined reference to server TLS private key")
    onprem_database.add_argument("--client-cert-ref", required=True, help="Confined reference to replication cert")
    onprem_database.add_argument(
        "--client-key-ref", required=True, help="Confined reference to replication private key"
    )
    onprem_database.add_argument(
        "--backup-credentials-ref", required=True, help="Confined reference to scoped RGW backup credentials JSON"
    )
    onprem_database.add_argument(
        "--workload-credentials-ref",
        default="",
        help="Optional confined reference to JSON map of workload login passwords for SCRAM-SHA-256 provisioning",
    )
    onprem_database.add_argument(
        "--previous-release-digest", default="", help="Optional predecessor release manifest digest for upgrades"
    )


def _add_onprem_keycloak_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Register the dedicated Keycloak identity subcommand."""
    keycloak = subparsers.add_parser("onprem-keycloak", help="Install, verify, or rotate dedicated Keycloak identity")
    keycloak.add_argument("--inputs", required=True, help=_HELP_ONPREM_INPUTS)
    keycloak.add_argument("--release", required=True, help="Approved complete identity release directory")
    keycloak.add_argument("--state", required=True, help=_HELP_ONPREM_STATE)
    keycloak.add_argument("--mode", choices=("install", "rotate-client", "retire-client"), default="install")
    keycloak.add_argument("--client", default="", help="browser, status, or one declared service client to rotate")
    keycloak.add_argument("--server-cert-ref", required=True, help="Confined reference to server TLS cert")
    keycloak.add_argument("--server-key-ref", required=True, help="Confined reference to server TLS private key")
    keycloak.add_argument(
        "--database-credentials-ref",
        required=True,
        help="Confined reference to JSON map of both identity database login passwords",
    )
    keycloak.add_argument(
        "--initial-passwords-ref",
        default="",
        help="Confined reference to JSON map of temporary administrator passwords for the first installation",
    )
    keycloak.add_argument(
        "--previous-release-digest", default="", help="Optional predecessor release manifest digest for upgrades"
    )


def _add_onprem_subparsers(subparsers: argparse._SubParsersAction) -> None:
    """Register the dedicated on-prem foundation, storage, database, and OpenBao subcommands."""
    onprem = subparsers.add_parser("onprem-bootstrap", help="Bootstrap the dedicated platform foundation only")
    onprem.add_argument("--inputs", required=True, help=_HELP_ONPREM_INPUTS)
    onprem.add_argument("--release", required=True, help="Approved complete foundation release directory")
    onprem.add_argument("--state", required=True, help=_HELP_ONPREM_STATE)
    _add_onprem_messaging_subparser(subparsers)
    onprem_storage = subparsers.add_parser(
        "onprem-storage", help="Install dedicated Rook/Ceph block and RGW object storage"
    )
    onprem_storage.add_argument("--inputs", required=True, help=_HELP_ONPREM_INPUTS)
    onprem_storage.add_argument("--release", required=True, help="Approved complete storage release directory")
    onprem_storage.add_argument("--state", required=True, help=_HELP_ONPREM_STATE)
    onprem_storage.add_argument(
        "--confirm-disks",
        default="",
        help="Deployment name confirming initial destructive preparation of reserved platform data disks",
    )
    _add_onprem_database_subparser(subparsers)
    _add_onprem_keycloak_subparser(subparsers)
    openbao = subparsers.add_parser(
        "onprem-openbao",
        help="Install, unseal, activate PKI, or rotate secrets for dedicated OpenBao services",
    )
    openbao.add_argument("--inputs", required=True, help=_HELP_ONPREM_INPUTS)
    openbao.add_argument("--release", required=True, help="Approved complete OpenBao release directory")
    openbao.add_argument("--state", required=True, help=_HELP_ONPREM_STATE)
    openbao.add_argument(
        "--mode",
        choices=("bootstrap", "unseal", "activate-pki", "refresh-jwt-keys", "renew-listener-tls", "rotate-secret"),
        default="bootstrap",
        help="OpenBao foundation operation mode",
    )
    openbao.add_argument(
        "--share-custody",
        action="append",
        default=[],
        help="Distinct private 0700 directory for initial Shamir share custody (repeat 3 times)",
    )
    openbao.add_argument(
        "--unseal-share",
        action="append",
        default=[],
        help="Private 0600 Shamir share file for sealed recovery or emergency root recovery (repeat at least 2 times)",
    )
    openbao.add_argument(
        "--signed-intermediate",
        default="",
        help="Private 0600 PEM file holding the offline-root-signed intermediate certificate chain",
    )
    openbao.add_argument(
        "--previous-release-digest",
        default="",
        help="Previous P02 release_manifest_digest when extending an existing foundation journal binding",
    )
    openbao.add_argument("--secret-duty", default="", help="Declared KV v2 duty slug for rotate-secret")
    openbao.add_argument("--secret-name", default="", help="Secret key path below the duty for rotate-secret")
    openbao.add_argument(
        "--secret-value-file",
        default="",
        help="Private 0600 JSON file containing the new KV v2 secret key-value mapping",
    )
    openbao.add_argument(
        "--consumer-namespace",
        default="",
        help="Kubernetes namespace of the consumer workload adopting a rotated KV v2 secret",
    )
    openbao.add_argument(
        "--consumer-pod-selector",
        default="",
        help="Kubernetes label selector for Ready consumer Pods reporting bigrae.io/adopted-kv-<duty>-<name>",
    )
    range_cmd = subparsers.add_parser(
        "onprem-range",
        help="Bootstrap or verify standalone dedicated Proxmox VE range hosts",
    )
    range_cmd.add_argument("--inputs", required=True, help=_HELP_ONPREM_INPUTS)
    range_cmd.add_argument("--release", required=True, help="Approved complete range-host release directory")
    range_cmd.add_argument("--state", required=True, help=_HELP_ONPREM_STATE)
    range_cmd.add_argument(
        "--mode",
        choices=("bootstrap", "verify", "rotate-token", "import-images"),
        default="bootstrap",
        help="Dedicated range-host operation mode",
    )
    range_cmd.add_argument(
        "--confirm-disks",
        default="",
        help="Deployment name confirming initial destructive ZFS mirror preparation",
    )
    range_cmd.add_argument(
        "--previous-release-digest",
        default="",
        help="Previous release_manifest_digest when extending an existing foundation journal binding",
    )


def _build_parser() -> argparse.ArgumentParser:
    """Build the bootstrap CLI argument parser and its subcommands."""
    parser = argparse.ArgumentParser(
        description="Shifter deployment CLI - interactive deployment guide",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Preview full deployment (no changes)
  ./scripts/bootstrap/deploy.py full --env prod --profile my-prod-profile --dry-run

  # Run full interactive deployment
  ./scripts/bootstrap/deploy.py full --env prod --profile my-prod-profile

  # Just bootstrap AWS account
  ./scripts/bootstrap/deploy.py bootstrap --env prod --profile my-prod-profile

  # Just run terraform (after bootstrap)
  ./scripts/bootstrap/deploy.py terraform --env prod --profile my-prod-profile

  # Bootstrap a repeatable Google Distributed Cloud VM Runtime cluster
  ./scripts/bootstrap/deploy.py gdc-bootstrap --project-id example-gcp-project --cluster-id cluster1
        """,
    )

    subparsers = parser.add_subparsers(dest="command", required=True)
    _add_aws_lifecycle_subparsers(subparsers)
    _add_preflight_and_recovery_subparsers(subparsers)
    _add_runners_subparser(subparsers)
    _add_gdc_bootstrap_subparser(subparsers)
    _add_gcp_images_subparser(subparsers)
    add_lifecycle_subparsers(subparsers)
    _add_onprem_subparsers(subparsers)
    foundation = subparsers.add_parser(
        "gcp-foundation",
        help="Bootstrap GCP state, purpose identities, the deployment config bucket, and the image network",
    )
    foundation.add_argument(
        "--inputs",
        required=True,
        help="Explicit foundation JSON Terraform var-file; omit purpose_contexts for the GitHub-less mode",
    )
    foundation.add_argument("--dry-run", action="store_true", help=HELP_DRY_RUN)
    foundation.add_argument("--yes", action="store_true", help=HELP_YES)

    return parser


def _build_gdc_bootstrap_config(args: argparse.Namespace) -> GDCBootstrapConfig:
    """Build the GDCBootstrapConfig for the `gdc-bootstrap` subcommand from parsed args."""
    return GDCBootstrapConfig(
        project_id=args.project_id,
        environment=args.environment,
        cluster_id=args.cluster_id,
        region=args.region,
        zone=args.zone,
        google_account_email=args.google_account_email,
        docker_package_version=args.docker_package_version,
        kubectl_version=args.kubectl_version,
        kubectl_sha256=args.kubectl_sha256,
        bmctl_sha256=args.bmctl_sha256,
        range_backend="gdc",
    )


def _dispatch_runners(args: argparse.Namespace) -> None:
    """Dispatch the GCP `runners` subcommand.

    gcp_runner._verify_prerequisites fails closed on gh auth + gcloud ADC before
    any mutation. The full platform preflight_gate is intentionally not used
    here: a runner standup must not require the platform environment's
    secret/config surface.
    """
    gcp_runners_deployment(
        args.env,
        args.project_id,
        args.region,
        args.zone,
        dry_run=args.dry_run,
        runner_count=args.runner_count,
        labels=args.labels,
    )


def _handle_preflight(args: argparse.Namespace) -> None:
    """Run the read-only prerequisite gate."""
    preflight_gate(
        Cloud(args.cloud),
        Mode.LOCAL,
        args.env,
        component=args.component,
        headless=args.headless,
        gcp_inputs=args.store or args.inputs,
    )


def _handle_account_recovery(args: argparse.Namespace) -> None:
    """Run account-leftover detection or its explicitly authorized sweep."""
    account_recovery(args.env, AwsTarget(args.profile, args.region), sweep=args.sweep, dry_run=args.dry_run)


def _handle_aws_command(args: argparse.Namespace) -> None:
    """Run one GitHub-less AWS lifecycle command."""
    from aws_deploy import AwsDeployOptions, AwsDestroyOptions, publish_config, run_aws_deploy, run_aws_destroy
    from aws_foundation import FoundationOptions, run_foundation

    if args.command == "aws-foundation":
        status = run_foundation(
            FoundationOptions(
                environment=args.environment,
                region=args.region,
                state_bucket=args.state_bucket,
                config_bucket=args.config_bucket,
                operator_principal_arns=tuple(args.operator_principal_arn),
                profile=args.profile,
                dry_run=args.dry_run,
            )
        )
    elif args.command == "aws-config":
        status = publish_config(args.inputs, args.store, profile=args.profile)
    elif args.command == "aws-deploy":
        status = run_aws_deploy(
            AwsDeployOptions(
                source=args.store or args.inputs,
                environment=args.environment,
                profile=args.profile,
                release_manifest=args.release_manifest,
                release_source=args.release_source,
                cutover_facts=args.identity_cutover_facts,
                bootstrap_facts=args.identity_bootstrap_facts,
                catalog_credential=args.catalog_credential_file,
                break_lock=args.break_lock,
                dry_run=args.dry_run,
            )
        )
    else:
        status = run_aws_destroy(
            AwsDestroyOptions(
                source=args.store or args.inputs,
                confirm=args.confirm,
                environment=args.environment,
                profile=args.profile,
                break_lock=args.break_lock,
                dry_run=args.dry_run,
            )
        )
    if status:
        raise SystemExit(status)


def _handle_gdc_bootstrap(
    args: argparse.Namespace,
    *,
    bootstrapper: Callable[..., object] | None = None,
) -> None:
    """Build the legacy GDC VM Runtime substrate."""
    (bootstrapper or gdc_bootstrap_cluster)(_build_gdc_bootstrap_config(args), dry_run=args.dry_run)


_COMMAND_HANDLERS = {
    "gcp-foundation": lambda args: bootstrap_gcp_foundation(args.inputs, dry_run=args.dry_run),
    "preflight": _handle_preflight,
    "account-recovery": _handle_account_recovery,
    "aws-foundation": _handle_aws_command,
    "aws-config": _handle_aws_command,
    "aws-deploy": _handle_aws_command,
    "aws-destroy": _handle_aws_command,
    "runners": _dispatch_runners,
    "gdc-bootstrap": _handle_gdc_bootstrap,
    "gcp-images": lambda args: (
        print_release_base_images(args.registry, args.trusted_repository_id, args.trusted_owner_id)
        if args.resolve
        else gcp_base_images_import(
            args.project_id,
            args.region,
            store=args.store,
            release_manifest=args.release_manifest,
            release_source=args.release_source,
            trust=(args.trusted_repository_id, args.trusted_owner_id),
            dry_run=args.dry_run,
        )
    ),
}


def _onprem_failure_reasons() -> tuple[tuple[type[BaseException], str | None], ...]:
    """Return the closed value-free error mapping shared by dedicated on-prem commands."""
    from installation.errors import InstallationConfigError
    from pydantic import ValidationError

    from gcp_inputs import DeploymentInputError
    from gcp_process import GcpCommandError
    from gcp_provenance import ProvenanceError

    return (
        (DeploymentInputError, None),
        (InstallationConfigError, None),
        (GcpCommandError, "a host or cluster command failed"),
        (ProvenanceError, "release provenance verification failed"),
        (ValidationError, "an input does not match its schema"),
        (OSError, "a local file operation failed"),
        (ValueError, "an input value is invalid"),
    )


def _report_onprem_failure(
    exc: BaseException,
    reasons: tuple[tuple[type[BaseException], str | None], ...],
    state: object,
    headline: str,
) -> None:
    """Log value-free failure diagnostics and exit with status 1."""
    from onprem_state import recorded_stage

    reason = next(text or str(exc) for kind, text in reasons if isinstance(exc, kind))
    error(headline)
    error(_ERR_REASON_PREFIX + reason)
    stage = None if state is None else recorded_stage(state)
    if stage is not None:
        error(_ERR_STAGE_PREFIX + stage)
    raise SystemExit(1) from None


def _handle_onprem_bootstrap(args: argparse.Namespace) -> None:
    """Run the dedicated foundation bootstrap and report a value-free reason on refusal."""
    from onprem_access import confined_path, operator_root
    from onprem_bootstrap import run_bootstrap

    reasons = _onprem_failure_reasons()
    state = None
    try:
        root = operator_root()
        inputs, release, state = (confined_path(value, root) for value in (args.inputs, args.release, args.state))
        run_bootstrap(inputs, release, state)
    except tuple(kind for kind, _ in reasons) as exc:
        _report_onprem_failure(
            exc,
            reasons,
            state,
            "Dedicated foundation bootstrap failed; readiness remains closed.",
        )
    success("Dedicated platform foundation checks passed; application support remains unavailable.")


def _handle_onprem_storage(args: argparse.Namespace) -> None:
    """Run dedicated Rook/Ceph storage installation and report a value-free reason on refusal."""
    from onprem_access import confined_path, operator_root
    from onprem_storage import run_storage

    reasons = _onprem_failure_reasons()
    state = None
    try:
        root = operator_root()
        inputs, release, state = (confined_path(value, root) for value in (args.inputs, args.release, args.state))
        run_storage(inputs, release, state, confirm_disks=args.confirm_disks)
    except tuple(kind for kind, _ in reasons) as exc:
        _report_onprem_failure(
            exc,
            reasons,
            state,
            "Dedicated storage installation failed; readiness remains closed.",
        )
    success("Dedicated Ceph block and RGW object storage checks passed; application support remains unavailable.")


def _handle_onprem_messaging(args: argparse.Namespace) -> None:
    """Run dedicated RabbitMQ and Redis setup and report a value-free reason on refusal."""
    from onprem_access import confined_path, operator_root
    from onprem_messaging import MessagingRunOptions, run_messaging

    reasons = _onprem_failure_reasons()
    state = None
    try:
        root = operator_root()
        inputs, release, state = (confined_path(value, root) for value in (args.inputs, args.release, args.state))
        run_messaging(
            MessagingRunOptions(
                inputs=inputs,
                release=release,
                state=state,
                storage_class=args.storage_class,
            )
        )
    except tuple(kind for kind, _ in reasons) as exc:
        _report_onprem_failure(
            exc,
            reasons,
            state,
            "Dedicated messaging installation failed; readiness remains closed.",
        )
    success("Dedicated RabbitMQ and Redis checks passed; application support remains unavailable.")


def _handle_onprem_database(args: argparse.Namespace) -> None:
    """Run dedicated CloudNativePG database installation and report a value-free reason on refusal."""
    from onprem_access import confined_path, operator_root
    from onprem_database import DatabaseRunOptions, run_database

    reasons = _onprem_failure_reasons()
    state = None
    try:
        root = operator_root()
        inputs, release, state = (confined_path(value, root) for value in (args.inputs, args.release, args.state))
        run_database(
            DatabaseRunOptions(
                inputs=inputs,
                release=release,
                state_root=state,
                server_cert_ref=args.server_cert_ref,
                server_key_ref=args.server_key_ref,
                client_cert_ref=args.client_cert_ref,
                client_key_ref=args.client_key_ref,
                backup_credentials_ref=args.backup_credentials_ref,
                workload_credentials_ref=args.workload_credentials_ref or None,
                previous_release_digest=args.previous_release_digest or None,
            )
        )
    except tuple(kind for kind, _ in reasons) as exc:
        _report_onprem_failure(
            exc,
            reasons,
            state,
            "Dedicated database installation failed; readiness remains closed.",
        )
    success("Dedicated CloudNativePG PostgreSQL checks passed; application support remains unavailable.")


def _handle_onprem_keycloak(args: argparse.Namespace) -> None:
    """Run the dedicated identity operation and report a value-free reason on refusal."""
    from onprem_access import confined_path, operator_root
    from onprem_keycloak import IdentityRunOptions, run_identity

    reasons = _onprem_failure_reasons()
    state = None
    try:
        root = operator_root()
        inputs, release, state = (confined_path(value, root) for value in (args.inputs, args.release, args.state))
        run_identity(
            IdentityRunOptions(
                inputs=inputs,
                release=release,
                state_root=state,
                server_cert_ref=args.server_cert_ref,
                server_key_ref=args.server_key_ref,
                database_credentials_ref=args.database_credentials_ref,
                initial_passwords_ref=args.initial_passwords_ref or None,
                mode=args.mode,
                client=args.client,
                previous_release_digest=args.previous_release_digest or None,
            )
        )
    except tuple(kind for kind, _ in reasons) as exc:
        _report_onprem_failure(
            exc,
            reasons,
            state,
            "Dedicated identity operation failed; readiness remains closed.",
        )
    success("Dedicated Keycloak identity checks passed; application support remains unavailable.")


def _handle_onprem_openbao(args: argparse.Namespace) -> None:
    """Run the dedicated OpenBao operation and report a value-free reason on refusal."""
    from onprem_access import confined_path, operator_root
    from onprem_openbao import OpenbaoRunOptions, run_openbao

    reasons = _onprem_failure_reasons()
    state = None
    try:
        root = operator_root()
        inputs, release, state = (confined_path(value, root) for value in (args.inputs, args.release, args.state))
        share_dirs = tuple(confined_path(value, root) for value in args.share_custody)
        share_files = tuple(confined_path(value, root) for value in args.unseal_share)
        signed_int = confined_path(args.signed_intermediate, root) if args.signed_intermediate else None
        secret_file = confined_path(args.secret_value_file, root) if args.secret_value_file else None
        run_openbao(
            OpenbaoRunOptions(
                inputs=inputs,
                release=release,
                state_root=state,
                mode=args.mode,
                share_custody_dirs=share_dirs,
                unseal_share_files=share_files,
                signed_intermediate=signed_int,
                previous_release_digest=args.previous_release_digest or None,
                secret_duty=args.secret_duty,
                secret_name=args.secret_name,
                secret_value_file=secret_file,
                consumer_namespace=args.consumer_namespace,
                consumer_pod_selector=args.consumer_pod_selector,
            )
        )
    except tuple(kind for kind, _ in reasons) as exc:
        _report_onprem_failure(
            exc,
            reasons,
            state,
            "Dedicated OpenBao operation failed; readiness remains closed.",
        )
    success("Dedicated OpenBao checks passed; application support remains unavailable.")


def _handle_onprem_range(args: argparse.Namespace) -> None:
    """Run dedicated Proxmox range-host bootstrap and report a value-free reason on refusal."""
    from onprem_access import confined_path, operator_root
    from onprem_range import RangeRunOptions, run_range_bootstrap

    reasons = _onprem_failure_reasons()
    state = None
    try:
        root = operator_root()
        inputs, release, state = (confined_path(value, root) for value in (args.inputs, args.release, args.state))
        run_range_bootstrap(
            RangeRunOptions(
                inputs=inputs,
                release=release,
                state_root=state,
                mode=args.mode,
                confirm_disks=args.confirm_disks,
                previous_release_digest=args.previous_release_digest or None,
            )
        )
    except tuple(kind for kind, _ in reasons) as exc:
        _report_onprem_failure(
            exc,
            reasons,
            state,
            "Dedicated range-host operation failed; readiness remains closed.",
        )
    success("Dedicated range-host checks passed; qualification and application support remain unavailable.")


_ONPREM_HANDLERS = {
    "onprem-bootstrap": _handle_onprem_bootstrap,
    "onprem-storage": _handle_onprem_storage,
    "onprem-openbao": _handle_onprem_openbao,
    "onprem-database": _handle_onprem_database,
    "onprem-keycloak": _handle_onprem_keycloak,
    "onprem-range": _handle_onprem_range,
}


def main(
    *,
    dependency_checker: Callable[..., None] | None = None,
    gdc_bootstrapper: Callable[..., None] | None = None,
) -> None:
    """Parse arguments and dispatch through injectable external operations."""
    args = _build_parser().parse_args()
    onprem_handler = _ONPREM_HANDLERS.get(args.command)
    if onprem_handler is not None:
        onprem_handler(args)
        return
    if args.command == "onprem-messaging":
        _handle_onprem_messaging(args)
        return
    if args.command in LIFECYCLE_COMMANDS:
        # GitHub-less lifecycle commands check their own tools and never need gh or git.
        dispatch_lifecycle(args)
        return
    if getattr(args, "yes", False):
        set_assume_yes(True)
    tools_for = "gcp-images-verify" if getattr(args, "verify_only", False) else args.command
    (dependency_checker or check_dependencies)(tools_for, cloud=getattr(args, "cloud", None))
    try:
        handler = _COMMAND_HANDLERS[args.command]
        if args.command == "gdc-bootstrap" and gdc_bootstrapper is not None:
            _handle_gdc_bootstrap(args, bootstrapper=gdc_bootstrapper)
        else:
            handler(args)
    except (BaseImageError, RepositoryIdentityError) as exc:
        error(str(exc))
        raise SystemExit(1) from None
