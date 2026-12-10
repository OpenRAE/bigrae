"""GitHub-less AWS deploy and destroy commands (#2573, ADR-073).

``aws-deploy`` installs or updates one AWS deployment from a published release
and a deployment input bundle. It runs these stages in order:

1. Inputs: load and validate the bundle, then take the deployment lock.
2. Release: load the release manifest, scan each exact image digest, and verify
   its provenance against ``settings.release_trust``.
3. Infrastructure: apply the core, range, and portal roots.
4. Images: copy each release image by digest into the deployment ECR.
5. Rollout: apply the EKS root and release the shared Helm chart.

``aws-destroy`` tears down the four roots after an explicit confirmation.
Both commands run under the caller's AWS credentials, which assume the
deployment's ``shifter-<environment>-deploy`` role, and need no GitHub access.
They reuse the GCP release manifest, scan, provenance, and image-copy modules.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import aws_terraform
from aws_inputs import LOCK_OBJECT, AwsDeploymentInputs, is_s3_url, load_deployment_inputs, s3_object_url
from bootstrap_core import get_repo_root, header, info, success
from gcp_inputs import DeploymentInputError, private_workdir, write_private_file
from gcp_process import GcpCommandError, ProcessRunner

if TYPE_CHECKING:
    from aws_rollout import IdentityFiles

#: Release image name -> (core root ECR output, chart images key). The AWS
#: platform does not run the OpenVPN pool image.
RELEASE_IMAGES = {
    "portal": ("portal_ecr_url", "platform"),
    "provisioner": ("engine_provisioner_ecr_url", "provisioner"),
    "guacd": ("guacd_ecr_url", "guacd"),
    "guacamole-client": ("guacamole_client_ecr_url", "guacamoleClient"),
}
_SEVERITIES = "HIGH,CRITICAL"


class AwsDeployError(RuntimeError):
    """An AWS deploy or destroy step failed."""


@dataclass(frozen=True)
class AwsDeployOptions:
    """Inputs of one ``aws-deploy`` run."""

    source: str
    environment: str = ""
    profile: str = ""
    release_manifest: str = ""
    release_source: str = ""
    cutover_facts: str = ""
    bootstrap_facts: str = ""
    catalog_credential: str = ""
    break_lock: bool = False
    dry_run: bool = False


@dataclass(frozen=True)
class AwsDestroyOptions:
    """Inputs of one ``aws-destroy`` run."""

    source: str
    confirm: str
    environment: str = ""
    profile: str = ""
    break_lock: bool = False
    dry_run: bool = False


def aws_env(profile: str) -> dict[str, str | None]:
    """Return the environment overlay that selects the AWS credentials."""
    return {"AWS_PROFILE": profile} if profile else {}


def account_id(runner: ProcessRunner, env: Mapping[str, str | None]) -> str:
    """Return the AWS account of the caller."""
    value = runner.run(["aws", "sts", "get-caller-identity", "--query", "Account", "--output", "text"], env=env)
    account = value.stdout.strip()
    if not account.isdigit() or len(account) != 12:
        raise AwsDeployError("cannot resolve the AWS account of the caller")
    return account


# --------------------------------------------------------------------------- #
# Deployment lock
# --------------------------------------------------------------------------- #


def _lock_location(source: str) -> tuple[str, str]:
    """Return the bucket and key of the deployment lock."""
    url = s3_object_url(source, LOCK_OBJECT)
    bucket, _, key = url.removeprefix("s3://").partition("/")
    return bucket, key


def acquire_lock(runner: ProcessRunner, inputs: AwsDeploymentInputs, env: Mapping[str, str | None]) -> bool:
    """Create the lock object only when it is absent; a held lock stops the run."""
    if not is_s3_url(inputs.source):
        return False
    bucket, key = _lock_location(inputs.source)
    holder = write_private_file(
        inputs.workdir / "lock.json",
        json.dumps({"environment": inputs.environment, "acquired_at": datetime.now(UTC).isoformat()}),
    )
    result = runner.run(
        [
            "aws",
            "s3api",
            "put-object",
            "--bucket",
            bucket,
            "--key",
            key,
            "--body",
            str(holder),
            "--if-none-match",
            "*",
        ],
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise AwsDeployError(f"another deploy or destroy holds the lock s3://{bucket}/{key}; use --break-lock if stale")
    return True


def release_lock(runner: ProcessRunner, source: str, env: Mapping[str, str | None]) -> None:
    """Delete the lock object."""
    bucket, key = _lock_location(source)
    runner.run(["aws", "s3api", "delete-object", "--bucket", bucket, "--key", key], env=env, check=False)


# --------------------------------------------------------------------------- #
# Release gates
# --------------------------------------------------------------------------- #


def release_trust(inputs: AwsDeploymentInputs, source_revision: str) -> object:
    """Return the provenance trust anchor from ``settings.release_trust``."""
    from gcp_provenance import ReleaseTrust

    configured = inputs.root_config.settings.get("release_trust")  # type: ignore[attr-defined]
    if not isinstance(configured, Mapping):
        raise AwsDeployError("settings.release_trust is required to verify release provenance")
    repository_id = str(configured.get("github_repository_id", ""))
    owner_id = str(configured.get("github_owner_id", ""))
    if not repository_id.isdigit() or not owner_id.isdigit():
        raise AwsDeployError("settings.release_trust must name numeric repository and owner IDs")
    return ReleaseTrust(repository_id=repository_id, owner_id=owner_id, source_revision=source_revision)


def scan_release(
    runner: ProcessRunner,
    inputs: AwsDeploymentInputs,
    identities: Mapping[str, str],
    env: Mapping[str, str | None],
    *,
    run_id: str,
) -> None:
    """Scan each exact digest for fixed HIGH and CRITICAL findings; a finding stops the run."""
    from gcp_release_scan import trivy_argv

    results = private_workdir(inputs.workdir / "release-scan")
    failed: list[str] = []
    for name, identity in identities.items():
        report = results / f"{name}-trivy.json"
        info(f"Scanning {name} for {_SEVERITIES} findings")
        outcome = runner.run(
            trivy_argv("trivy", identity, report, get_repo_root() / ".trivyignore.yaml"), check=False, sensitive=True
        )
        if outcome.returncode != 0:
            failed.append(name)
    if is_s3_url(inputs.source):
        target = s3_object_url(inputs.source, f"evidence/{run_id}/release-scans")
        runner.run(["aws", "s3", "cp", "--only-show-errors", "--recursive", str(results), target], env=env)
    if failed:
        raise AwsDeployError("release scan found HIGH or CRITICAL findings in: " + ", ".join(sorted(failed)))
    success("Release scan passed for every image")


def verify_release(identities: Mapping[str, str], trust: object) -> None:
    """Verify the provenance of every release image (ADR-037-R6)."""
    from gcp_provenance import verify_release_provenance

    verify_release_provenance(identities, trust, token_provider=lambda: "")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# Images
# --------------------------------------------------------------------------- #


def import_images(
    runner: ProcessRunner,
    inputs: AwsDeploymentInputs,
    identities: Mapping[str, str],
    core_outputs: Mapping[str, object],
    env: Mapping[str, str | None],
    *,
    source_revision: str,
) -> Path:
    """Copy the release images into the deployment ECR; return the chart images file."""
    from gcp_release_images import ImportOptions, import_release_images

    roots: dict[str, str] = {}
    for name, (output, _key) in RELEASE_IMAGES.items():
        value = core_outputs.get(output)
        url = value.get("value") if isinstance(value, Mapping) else None
        if not isinstance(url, str) or not url:
            raise AwsDeployError(f"core output {output} is missing")
        roots[name] = url
    ecr_host = next(iter(roots.values())).split("/", 1)[0]
    imported = import_release_images(
        runner,
        env,
        release_images={name: identities[name] for name in RELEASE_IMAGES},
        roots=roots,
        source_revision=source_revision,
        workdir=inputs.workdir,
        options=ImportOptions(credential_helpers={ecr_host: "ecr-login"}, skip_present=True),
    )
    chart_images = {RELEASE_IMAGES[name][1]: identity for name, identity in imported.items()}
    return write_private_file(inputs.workdir / "images.json", json.dumps(chart_images, indent=2, sort_keys=True))


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def _load(runner: ProcessRunner, source: str, environment: str, env: Mapping[str, str | None]) -> AwsDeploymentInputs:
    """Load the bundle into a fresh private working directory."""
    workdir = private_workdir(Path(tempfile.mkdtemp(prefix="shifter-aws-")))
    return load_deployment_inputs(source, workdir, runner, env, environment=environment)


def _var_file(runner: ProcessRunner, inputs: AwsDeploymentInputs, env: Mapping[str, str | None]) -> Path:
    """Write the deployment var file with the derived deploy role and backend identity."""
    role = f"arn:aws:iam::{account_id(runner, env)}:role/shifter-{inputs.environment}-deploy"
    backend = str(inputs.root_config.backend)  # type: ignore[attr-defined]
    return aws_terraform.write_var_file(inputs, extra={"deployment_role_arn": role, "cloud_provider": backend})


def verify_portal(runner: ProcessRunner, inputs: AwsDeploymentInputs, env: Mapping[str, str | None]) -> None:
    """Prove the applied portal network and database state before any rollout.

    The inspection check proves that the private egress routes match the
    applied firewall posture, so a route that drops traffic stops the deploy.
    When the bundle asks RDS to apply changes at once, the RDS check fails the
    deploy if any change still waits for a maintenance window.
    """
    scripts = get_repo_root() / "scripts"
    portal = str(aws_terraform.root_dir("portal"))
    runner.run(
        [
            sys.executable,
            str(scripts / "assert_portal_inspection" / "assert_portal_inspection.py"),
            "--tf-outputs-from",
            portal,
        ],
        env={**env, "AWS_REGION": inputs.region},
    )
    if inputs.terraform_values.get("db_apply_immediately") is True:
        runner.run(
            [
                sys.executable,
                str(scripts / "check_rds_pending_modifications" / "check_rds_pending_modifications.py"),
                "--tf-outputs-from",
                portal,
            ],
            env={**env, "AWS_REGION": inputs.region},
        )


def _identity_files(options: AwsDeployOptions) -> IdentityFiles:
    """Return the optional identity fact files for the rollout."""
    from aws_rollout import IdentityFiles

    return IdentityFiles(
        cutover_facts=options.cutover_facts or None,
        bootstrap_facts=options.bootstrap_facts or None,
        catalog_credential=options.catalog_credential or None,
    )


def run_aws_deploy(options: AwsDeployOptions, *, runner: ProcessRunner | None = None) -> int:
    """Install or update one AWS deployment from a release and a bundle."""
    from aws_rollout import deploy_eks
    from gcp_deploy import load_manifest
    from gcp_release_images import release_identities

    runner = runner or ProcessRunner()
    env = aws_env(options.profile)
    header("AWS deploy: inputs")
    inputs = _load(runner, options.source, options.environment, env)
    if options.break_lock and is_s3_url(inputs.source):
        release_lock(runner, inputs.source, env)
    locked = acquire_lock(runner, inputs, env)
    try:
        header("AWS deploy: release gates")
        manifest = load_manifest(options.release_manifest)
        identities = release_identities(manifest.images, options.release_source)
        run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        scan_release(runner, inputs, identities, env, run_id=run_id)
        verify_release(identities, release_trust(inputs, manifest.source_revision))
        var_file = _var_file(runner, inputs, env)
        for root in aws_terraform.INFRASTRUCTURE_ROOTS:
            aws_terraform.apply(runner, inputs, root, env, var_file=var_file, dry_run=options.dry_run)
        if options.dry_run:
            info("Dry run: the infrastructure plans are written; no image or rollout change follows.")
            return 0
        header("AWS deploy: verify infrastructure")
        verify_portal(runner, inputs, env)
        header("AWS deploy: images")
        images = import_images(
            runner,
            inputs,
            identities,
            aws_terraform.outputs(runner, "core", env),
            env,
            source_revision=manifest.source_revision,
        )
        header("AWS deploy: rollout")
        evidence = deploy_eks(
            inputs.config_path,
            images,
            backend_config_path=aws_terraform.write_backend_config(inputs, "eks"),
            terraform_inputs_path=var_file,
            identity_files=_identity_files(options),
            aws_profile=options.profile or None,
        )
        success(f"AWS deployment {inputs.environment} is ready: {evidence.get('health_url', '')}")
        return 0
    finally:
        if locked:
            release_lock(runner, inputs.source, env)


def run_aws_destroy(options: AwsDestroyOptions, *, runner: ProcessRunner | None = None) -> int:
    """Tear down one AWS deployment after an explicit confirmation."""
    from aws_destroy import TeardownContext, teardown

    runner = runner or ProcessRunner()
    env = aws_env(options.profile)
    inputs = _load(runner, options.source, options.environment, env)
    if options.confirm != inputs.environment:
        raise AwsDeployError(f"pass --confirm {inputs.environment} to destroy this deployment")
    if options.break_lock and is_s3_url(inputs.source):
        release_lock(runner, inputs.source, env)
    locked = acquire_lock(runner, inputs, env)
    try:
        var_file = _var_file(runner, inputs, env)
        for root in aws_terraform.ALL_ROOTS:
            aws_terraform.write_backend_config(inputs, root)
        if options.profile:
            os.environ["AWS_PROFILE"] = options.profile
        teardown(
            TeardownContext(
                # Bind teardown commands to the operator-confirmed name checked above.
                env=options.confirm,
                region=inputs.region,
                repo_root=get_repo_root(),
                backend_dir=inputs.workdir / "terraform",
                state_bucket=inputs.state_bucket,
                var_file=var_file,
                profile=options.profile,
                dry_run=options.dry_run,
            )
        )
        return 0
    finally:
        if locked:
            release_lock(runner, inputs.source, env)


def publish_config(source_dir: str, store: str, *, profile: str = "", runner: ProcessRunner | None = None) -> int:
    """Validate a local bundle and copy it to the deployment config bucket."""
    runner = runner or ProcessRunner()
    env = aws_env(profile)
    inputs = _load(runner, source_dir, "", env)
    for path in (inputs.config_path, inputs.terraform_values_path):
        runner.run(["aws", "s3", "cp", "--only-show-errors", str(path), s3_object_url(store, path.name)], env=env)
    if inputs.range_images:
        images = inputs.workdir / "range-images.json"
        runner.run(["aws", "s3", "cp", "--only-show-errors", str(images), s3_object_url(store, images.name)], env=env)
    success(f"Published the deployment inputs of {inputs.environment} to {store}")
    return 0


def report_failure(exc: BaseException) -> int:
    """Print one bounded failure line and return the exit status."""
    from bootstrap_core import error

    if isinstance(exc, (AwsDeployError, DeploymentInputError, GcpCommandError, ValueError)):
        error(str(exc))
        return 1
    raise exc
