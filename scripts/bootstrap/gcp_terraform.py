"""Platform Terraform for the GitHub-less GCP deploy commands (#2571, ADR-070).

The command runs the shared platform root (``platform/terraform/gcp/environments/
platform``) with the deployment's own state bucket and prefix. It writes these var files into a
private directory, in Terraform precedence order:

1. ``terraform.tfvars`` and then ``terraform.tfvars.json``: the operator's Terraform values;
2. ``settings.auto.tfvars``: the root-config bridge (range egress, dynamic-secret
   project, telemetry, capacity) from ``installation.render.render_tfvars``;
3. ``zz-deployment.auto.tfvars.json``: the values that the root config owns (project,
   region, environment, public hostname, managed TLS, and the deployment settings).

The command-owned values come last, so they win over a conflicting operator value. The
first operator's credentials never enter Terraform; the bootstrap script consumes them.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from bootstrap_core import (
    get_repo_root,
    info,
    validate_gcp_control_plane_security_inputs,
    warn,
)
from gcp_inputs import (
    RETIRED_TERRAFORM_INPUT_KEYS,
    DeploymentInputs,
    private_workdir,
    reject_retired_terraform_inputs,
    terraform_assignment_names,
    write_private_file,
)
from gcp_process import GcpCommandError, ProcessRunner

# Resource types whose deletion behavior is a stored setting: the Cloud SQL
# instance (deletion_protection), buckets (force_destroy), and databases
# (deletion_policy).
DESTROY_SETTING_TYPES = frozenset({"google_sql_database_instance", "google_storage_bucket", "google_sql_database"})
_RESOURCE_ADDRESS_RE = re.compile(r"(?:^|\.)(?P<type>[a-z0-9_]+)\.[A-Za-z0-9_-]+(?:\[[^\]]*\])?$")
# Terraform also reads TF_INPUT=0; each command that prompts carries the flag too.
_NO_INPUT = "-input=false"


@dataclass(frozen=True)
class RetainedKeyRing:
    """A platform key ring that gcp-destroy leaves in place and the next deploy adopts.

    KMS can not delete a key ring or a key, so ``gcp-destroy`` removes the exact
    ``addresses`` from state and the root's import blocks adopt them again when
    ``variable`` is true (#2643, #2564). ``location`` is a fixed KMS location;
    ``None`` uses the deployment region.
    """

    variable: str
    name_suffix: str
    addresses: tuple[str, ...]
    location: str | None = None


RETAINED_KEY_RINGS = (
    RetainedKeyRing(
        variable="adopt_artifact_registry_kms",
        name_suffix="ar",
        addresses=(
            "module.platform_core.module.portal_artifact_registry.google_kms_crypto_key.artifact_registry",
            "module.platform_core.module.portal_artifact_registry.google_kms_key_ring.artifact_registry",
        ),
    ),
    RetainedKeyRing(
        variable="adopt_storage_kms",
        name_suffix="gcs",
        addresses=(
            'module.platform_core.module.portal_gcs.module.cmek.google_kms_crypto_key.keys["assets"]',
            'module.platform_core.module.portal_gcs.module.cmek.google_kms_crypto_key.keys["audit-logs"]',
            "module.platform_core.module.portal_gcs.module.cmek.google_kms_key_ring.this",
        ),
    ),
    RetainedKeyRing(
        variable="adopt_messaging_kms",
        name_suffix="messaging",
        addresses=(
            "module.platform_core.module.portal_messaging.google_kms_crypto_key.messaging",
            "module.platform_core.module.portal_messaging.google_kms_key_ring.messaging",
        ),
        location="global",
    ),
)
COMMAND_OWNED_KEYS = frozenset(
    {
        "project_id",
        "adopt_artifact_registry_kms",
        "adopt_storage_kms",
        "adopt_messaging_kms",
        "region",
        "artifact_registry_location",
        "environment",
        "public_hostname",
        "enable_managed_tls",
        "openvpn_pool_enabled",
        "range_host_identity_pool_size",
        "range_network_zones",
        "ctf_content_bucket_name",
        "cloud_sql_deletion_protection",
        "gcs_force_destroy",
    }
)
_RETRYABLE_PERMISSION_MARKERS = (
    "permission denied",
    "iam_permission_denied",
    "does not have",
    "error 403",
    " denied on resource ",
)
# A Compute Engine stockout is transient too. Its text also contains "does not
# have", so it is checked first (#2685).
_RETRYABLE_CAPACITY_MARKERS = (
    "does not have enough resources available",
    "zone_resource_pool_exhausted",
)
_DESTROY_ATTEMPTS = 6


class TerraformStepError(RuntimeError):
    """A platform Terraform step failed."""


def state_bucket_name(project_id: str) -> str:
    """Return the deployment's Terraform state bucket."""
    return f"{project_id}-terraform-state"


def backend_prefix(environment: str) -> str:
    """Return the deployment's platform state prefix."""
    return f"shifter/{environment}/platform-core"


@dataclass(frozen=True)
class TerraformContext:
    """The root, metadata directory, var files, and environment of one Terraform run."""

    root: Path
    data_dir: Path
    var_files: tuple[Path, ...]
    env: dict[str, str | None] = field(default_factory=dict)

    def var_file_args(self) -> list[str]:
        """Return the ``-var-file`` arguments in precedence order."""
        return [f"-var-file={path}" for path in self.var_files]

    def argv(self, *args: str) -> list[str]:
        """Return a ``terraform -chdir=<root>`` command."""
        return ["terraform", f"-chdir={self.root}", *args]


def owned_keys_in_values(path: Path) -> list[str]:
    """Return command-owned variable names that the operator values file also sets."""
    return sorted(terraform_assignment_names(path) & COMMAND_OWNED_KEYS)


def _secret_rotation_terraform_days(root_config: object) -> dict[str, int | None]:
    """Derive Terraform ``secret_rotation_days`` from ``settings.secret_rotation`` (#3066)."""
    from shared.contracts.secret_rotation import NEVER, SecretRotationPolicy

    raw_settings = getattr(root_config, "settings", {}) or {}
    raw_block = raw_settings.get("secret_rotation") if isinstance(raw_settings, dict) else None
    policy = (
        SecretRotationPolicy.model_validate(dict(raw_block)) if isinstance(raw_block, dict) else SecretRotationPolicy()
    )

    def _tf_value(target: str) -> int | None:
        """Convert one logical target's GCP rotation interval into Terraform days or None."""
        val = policy.interval_for(target, provider="gcp")  # type: ignore[arg-type]
        return None if val == NEVER else int(val)

    return {
        "app": _tf_value("django"),
        "field-encryption": _tf_value("field-encryption"),
        "guacamole-json-auth": _tf_value("guacamole-json-auth"),
        "guacamole-db": _tf_value("guacamole-db"),
        "redis": None,
        "dc-domain-password": None,
    }


def deployment_values(inputs: DeploymentInputs, *, destroy: bool = False) -> dict[str, object]:
    """Return the Terraform values that the root config owns."""
    from installation.settings_gcp_deploy import deployment_terraform_values

    settings = inputs.settings
    values: dict[str, object] = {
        "project_id": inputs.project_id,
        "region": inputs.region,
        "artifact_registry_location": inputs.region,
        "environment": inputs.environment,
        "public_hostname": inputs.public_hostname,
        "enable_managed_tls": True,
        "secret_rotation_days": _secret_rotation_terraform_days(inputs.root_config),
        **deployment_terraform_values(
            settings.range_cells,  # type: ignore[attr-defined]
            settings.participant_openvpn,  # type: ignore[attr-defined]
            settings.ctf_content_bucket,  # type: ignore[attr-defined]
        ),
    }
    if destroy:
        values["cloud_sql_deletion_protection"] = False
        values["gcs_force_destroy"] = True
    return values


def render_var_files(inputs: DeploymentInputs, workdir: Path, *, destroy: bool = False) -> tuple[Path, ...]:
    """Render the private var files and validate the control-plane security inputs."""
    from installation.render import render_tfvars

    directory = private_workdir(workdir / "terraform-vars")
    values_copies: list[Path] = []
    for values_path in inputs.terraform_values_paths:
        values_copy = directory / values_path.name
        values_copy.unlink(missing_ok=True)
        shutil.copyfile(values_path, values_copy)
        values_copy.chmod(0o600)
        values_copies.append(values_copy)
        overridden = owned_keys_in_values(values_copy)
        if overridden:
            warn(f"Root-config values override these {values_path.name} values: " + ", ".join(overridden))
    reject_retired_terraform_inputs(tuple(values_copies))
    settings_file = write_private_file(
        directory / "settings.auto.tfvars",
        render_tfvars(inputs.root_config),  # type: ignore[arg-type]
    )
    deployment_file = write_private_file(
        directory / "zz-deployment.auto.tfvars.json",
        json.dumps(deployment_values(inputs, destroy=destroy), indent=2, sort_keys=True) + "\n",
    )
    validate_gcp_control_plane_security_inputs(directory)
    return (*values_copies, settings_file, deployment_file)


def terraform_context(
    inputs: DeploymentInputs, workdir: Path, identity_env: Mapping[str, str | None], *, destroy: bool = False
) -> TerraformContext:
    """Prepare the var files and the environment for the platform root."""
    root = get_repo_root() / "platform" / "terraform" / "gcp" / "environments" / "platform"
    data_dir = private_workdir(workdir / "terraform-data")
    env: dict[str, str | None] = {
        **identity_env,
        **{f"TF_VAR_{key}": None for key in RETIRED_TERRAFORM_INPUT_KEYS},
        "TF_DATA_DIR": str(data_dir),
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
    }
    return TerraformContext(
        root=root, data_dir=data_dir, var_files=render_var_files(inputs, workdir, destroy=destroy), env=env
    )


def terraform_init(runner: ProcessRunner, ctx: TerraformContext, *, state_bucket: str, prefix: str) -> None:
    """Initialize the platform root against the deployment state bucket and prefix."""
    runner.run(
        ctx.argv(
            "init",
            "-reconfigure",
            _NO_INPUT,
            f"-backend-config=bucket={state_bucket}",
            f"-backend-config=prefix={prefix}",
        ),
        env=ctx.env,
        capture=False,
    )


def state_addresses(runner: ProcessRunner, ctx: TerraformContext) -> list[str]:
    """Return every resource address in the platform state."""
    result = runner.run(ctx.argv("state", "list"), env=ctx.env, check=False)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def transient_cause(text: str) -> str | None:
    """Return the transient cause that ``text`` shows, or None for a failure to report."""
    lowered = text.lower()
    if any(marker in lowered for marker in _RETRYABLE_CAPACITY_MARKERS):
        return "a Compute Engine capacity shortage"
    # A service account that the same apply created can be unknown to IAM for a
    # short time; a binding to it then fails with "does not exist" (#2732).
    if any(marker in lowered for marker in _RETRYABLE_PERMISSION_MARKERS) or (
        "service account" in lowered and "does not exist" in lowered
    ):
        return "an IAM propagation error"
    return None


def terraform_apply(
    runner: ProcessRunner,
    ctx: TerraformContext,
    *,
    max_attempts: int = 12,
    sleep_seconds: int = 10,
    sleep: Callable[[float], None] = time.sleep,
    variables: Mapping[str, str] | None = None,
) -> None:
    """Apply the platform root, retrying only IAM propagation and capacity failures.

    ``variables`` are command-owned values that the command decides at apply time.
    """
    extra = [f"-var={name}={value}" for name, value in (variables or {}).items()]
    argv = ctx.argv("apply", "-auto-approve", _NO_INPUT, *ctx.var_file_args(), *extra)
    for attempt in range(1, max_attempts + 1):
        result = runner.run(argv, env=ctx.env, check=False)
        if result.stdout:
            print(result.stdout, end="")
        if result.returncode == 0:
            return
        cause = transient_cause(f"{result.stdout}\n{result.stderr}")
        if attempt < max_attempts and cause:
            # Show the error, so an operator can tell a transient cause from a real failure (#2601).
            if result.stderr:
                print(result.stderr, end="")
            warn(f"Terraform apply hit {cause}; retrying in {sleep_seconds}s ({attempt}/{max_attempts})")
            sleep(sleep_seconds)
            continue
        if result.stderr:
            print(result.stderr, end="")
        raise TerraformStepError(f"terraform apply failed with exit status {result.returncode}")


def terraform_outputs(runner: ProcessRunner, ctx: TerraformContext) -> dict[str, dict[str, object]]:
    """Return the platform outputs as parsed JSON."""
    result = runner.run(ctx.argv("output", "-json"), env=ctx.env)
    try:
        outputs = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise TerraformStepError("terraform output did not return JSON") from None
    if not isinstance(outputs, dict):
        raise TerraformStepError("terraform output must be a JSON object")
    return outputs


def _resource_type(address: str) -> str:
    """Return the resource type of a state address, or an empty string."""
    match = _RESOURCE_ADDRESS_RE.search(address)
    return match.group("type") if match else ""


def apply_destroy_settings(
    runner: ProcessRunner, ctx: TerraformContext, *, variables: Mapping[str, str] | None = None
) -> None:
    """Apply the destroy-time deletion settings to the live resources before the destroy.

    ``terraform destroy`` reads deletion_protection, force_destroy, and
    deletion_policy from state, not from the destroy values. A targeted apply
    stores them first (#2640). ``variables`` carries the adopt values of
    :func:`kms_adoption_variables`: after an interrupted destroy, a surviving
    bucket depends on keys that already left state, so the apply imports them
    instead of creating them (#2564).
    """
    targets = [address for address in state_addresses(runner, ctx) if _resource_type(address) in DESTROY_SETTING_TYPES]
    if not targets:
        info("No resource with a destroy-time deletion setting is in state")
        return
    info("Applying destroy-time deletion settings to: " + ", ".join(targets))
    runner.run(
        ctx.argv(
            "apply",
            "-auto-approve",
            _NO_INPUT,
            *ctx.var_file_args(),
            *[f"-var={name}={value}" for name, value in (variables or {}).items()],
            *[f"-target={address}" for address in targets],
        ),
        env=ctx.env,
        capture=False,
    )


def kms_adoption_variables(runner: ProcessRunner, ctx: TerraformContext, inputs: DeploymentInputs) -> dict[str, str]:
    """Return the adopt variables for the key rings that a previous destroy left behind (#2643, #2564)."""
    addresses = set(state_addresses(runner, ctx))
    variables: dict[str, str] = {}
    for ring in RETAINED_KEY_RINGS:
        if addresses.intersection(ring.addresses):
            continue
        name = f"shifter-{inputs.environment}-{ring.name_suffix}"
        exists = runner.run(
            ["gcloud", "kms", "keyrings", "describe", name, "--location", ring.location or inputs.region.lower()]
            + ["--project", inputs.project_id],
            env=ctx.env,
            check=False,
        )
        if exists.returncode == 0:
            info(f"Adopting the existing key ring {name} and its keys")
            variables[ring.variable] = "true"
    return variables


def cloud_sql_disk_variables(runner: ProcessRunner, ctx: TerraformContext, inputs: DeploymentInputs) -> dict[str, str]:
    """Return the Cloud SQL disk size: the profile floor, or the larger live size.

    Cloud SQL can grow a disk but cannot shrink it, and auto-resize can grow it
    between deploys. Terraform owns the size, so it grows the disk to a larger
    profile floor and never requests a shrink.
    """
    from installation.capacity_profiles_gcp import resolve_capacity_profile

    profile_id = inputs.settings.shared_service_capacity_profile  # type: ignore[attr-defined]
    floor = resolve_capacity_profile(profile_id).cloud_sql.disk_size_gb
    instance = f"shifter-{inputs.environment}-pg"
    result = runner.run(
        ["gcloud", "sql", "instances", "describe", instance, "--project", inputs.project_id]
        + ["--format=value(settings.dataDiskSizeGb)"],
        env=ctx.env,
        check=False,
    )
    if result.returncode != 0:
        if "does not exist" in f"{result.stdout}\n{result.stderr}".lower():
            return {}
        raise GcpCommandError(f"cannot read the disk size of the Cloud SQL instance {instance}")
    try:
        live = int(result.stdout.strip())
    except ValueError:
        raise GcpCommandError(f"the Cloud SQL instance {instance} reported no disk size") from None
    if live > floor:
        info(f"Keeping the Cloud SQL disk at its live size of {live} GB, above the profile floor of {floor} GB")
    return {"cloud_sql_disk_size_gb": str(max(floor, live))}


def drop_unremovable_kms_resources(runner: ProcessRunner, ctx: TerraformContext) -> None:
    """Remove the exact permanent platform key rings and keys from state; their grants stay managed."""
    addresses = set(state_addresses(runner, ctx))
    for ring in RETAINED_KEY_RINGS:
        for address in ring.addresses:
            if address in addresses:
                info(f"Dropping from state: {address}")
                runner.run(ctx.argv("state", "rm", address), env=ctx.env)


def terraform_destroy(
    runner: ProcessRunner, ctx: TerraformContext, *, sleep: Callable[[float], None] = time.sleep
) -> None:
    """Destroy the platform root with bounded retries for provider-side convergence."""
    argv = ctx.argv("destroy", "-auto-approve", _NO_INPUT, *ctx.var_file_args())
    for attempt in range(1, _DESTROY_ATTEMPTS + 1):
        try:
            runner.run(argv, env=ctx.env, capture=False)
            return
        except GcpCommandError:
            if attempt == _DESTROY_ATTEMPTS:
                raise TerraformStepError(f"terraform destroy failed after {_DESTROY_ATTEMPTS} attempts") from None
            delay = attempt * 60
            warn(f"Terraform destroy attempt {attempt} failed; retrying in {delay}s for GCP dependency convergence")
            sleep(delay)
