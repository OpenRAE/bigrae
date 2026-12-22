"""Terraform roots of a GitHub-less AWS deployment (#2573, ADR-073).

The four parameterized roots under ``platform/terraform/environments/aws`` hold
no deployment value. This module writes, for each root, one private backend
config (bucket, ``<environment>/<root>/terraform.tfstate`` key, region) and one
private var file. The var file merges the bundle's ``terraform.tfvars.json``
with the derived deployment values. Terraform ignores a value that a root does
not declare, with a warning, so every root reads the same file.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from aws_inputs import AwsDeploymentInputs
from bootstrap_core import get_repo_root, header
from gcp_inputs import private_workdir, write_private_file
from gcp_process import ProcessRunner

#: Roots in apply order. The rollout applies the EKS root itself.
INFRASTRUCTURE_ROOTS = ("core", "range", "portal")
ALL_ROOTS = (*INFRASTRUCTURE_ROOTS, "eks")
_NONINTERACTIVE = "-input=false"
#: Wait on the S3 state lock instead of failing at once (GEN-2004).
_LOCK_TIMEOUT = "-lock-timeout=5m"


def root_dir(root: str) -> Path:
    """Return the directory of one parameterized AWS root."""
    if root not in ALL_ROOTS:
        raise ValueError(f"unknown AWS root {root!r}")
    return get_repo_root() / "platform" / "terraform" / "environments" / "aws" / root


def state_key(environment: str, root: str) -> str:
    """Return the state object key of one root."""
    return f"{environment}/{root}/terraform.tfstate"


def range_egress_values(inputs: AwsDeploymentInputs) -> dict[str, object]:
    """Bridge ``settings.range_egress`` of ``bigrae.yaml`` into the range root (PLAT-220).

    The root config is the single source of the range egress policy; an absent
    block is the documented ``status-quo`` default.
    """
    from installation.range_egress import SETTINGS_KEY, RangeEgressPolicy, aws_runtime_egress_mode

    raw = inputs.root_config.settings.get(SETTINGS_KEY)  # type: ignore[attr-defined]
    policy = RangeEgressPolicy() if raw is None else RangeEgressPolicy.model_validate(raw)
    return {"range_egress_mode": aws_runtime_egress_mode(policy), "victim_allowed_cidrs": list(policy.allowed_cidrs)}


def secret_rotation_values(inputs: AwsDeploymentInputs) -> dict[str, object]:
    """Bridge ``settings.secret_rotation`` of ``bigrae.yaml`` into Terraform inputs (#3032)."""
    from installation.secret_rotation import SETTINGS_KEY
    from shared.contracts.secret_rotation import NEVER, SecretRotationPolicy

    raw = inputs.root_config.settings.get(SETTINGS_KEY)  # type: ignore[attr-defined]
    policy = SecretRotationPolicy() if raw is None else SecretRotationPolicy.model_validate(raw)

    def _tf(value: object) -> int | None:
        """Convert 'never' to Terraform null and integer days to int."""
        return None if value == NEVER else int(value)  # type: ignore[arg-type]

    return {
        "db_master_password_rotation_days": _tf(policy.database),
        "cognito_secret_rotation_days": _tf(policy.cognito),
        "django_secret_rotation_days": _tf(policy.django),
        "dc_domain_password_rotation_days": _tf(policy.dc_domain_password),
    }


def derived_values(inputs: AwsDeploymentInputs) -> dict[str, object]:
    """Return the values that the deploy derives from the bundle."""
    return {
        "environment": inputs.environment,
        "aws_region": inputs.region,
        "terraform_state_bucket": inputs.state_bucket,
        "terraform_state_region": inputs.region,
        "range_ami_ids": dict(inputs.range_images),
        **range_egress_values(inputs),
        **secret_rotation_values(inputs),
    }


def write_backend_config(inputs: AwsDeploymentInputs, root: str) -> Path:
    """Write the private S3 backend config of one root."""
    directory = private_workdir(inputs.workdir / "terraform")
    lines = [
        f'bucket       = "{inputs.state_bucket}"',
        f'key          = "{state_key(inputs.environment, root)}"',
        f'region       = "{inputs.region}"',
        "encrypt      = true",
        "use_lockfile = true",
    ]
    return write_private_file(directory / f"{root}.s3.tfbackend", "\n".join(lines) + "\n")


def write_var_file(inputs: AwsDeploymentInputs, extra: Mapping[str, object] | None = None) -> Path:
    """Write the private var file that every root reads."""
    directory = private_workdir(inputs.workdir / "terraform")
    values = {**inputs.terraform_values, **derived_values(inputs), **(extra or {})}
    return write_private_file(directory / "deployment.auto.tfvars.json", json.dumps(values, indent=2, sort_keys=True))


def init(runner: ProcessRunner, inputs: AwsDeploymentInputs, root: str, env: Mapping[str, str | None]) -> None:
    """Initialize one root against its deployment state."""
    backend = write_backend_config(inputs, root)
    chdir = f"-chdir={root_dir(root)}"
    runner.run(["terraform", chdir, "init", _NONINTERACTIVE, "-reconfigure", f"-backend-config={backend}"], env=env)


def apply(
    runner: ProcessRunner,
    inputs: AwsDeploymentInputs,
    root: str,
    env: Mapping[str, str | None],
    *,
    var_file: Path,
    extra_args: tuple[str, ...] = (),
    dry_run: bool = False,
) -> None:
    """Plan one root to a saved plan and apply exactly that plan."""
    header(f"Terraform: {root}")
    init(runner, inputs, root, env)
    plan = private_workdir(inputs.workdir / "terraform") / f"{root}.tfplan"
    chdir = f"-chdir={root_dir(root)}"
    runner.run(
        [
            "terraform",
            chdir,
            "plan",
            _NONINTERACTIVE,
            _LOCK_TIMEOUT,
            f"-var-file={var_file}",
            *extra_args,
            f"-out={plan}",
        ],
        env=env,
    )
    if dry_run:
        return
    runner.run(["terraform", chdir, "apply", _NONINTERACTIVE, _LOCK_TIMEOUT, str(plan)], env=env)


def outputs(runner: ProcessRunner, root: str, env: Mapping[str, str | None]) -> dict[str, object]:
    """Return the outputs of one initialized root."""
    raw = runner.run(["terraform", f"-chdir={root_dir(root)}", "output", "-json"], env=env, sensitive=True).stdout
    value = json.loads(raw or "{}")
    if not isinstance(value, dict):
        raise ValueError(f"terraform output of {root} must be a JSON object")
    return value


def destroy(
    runner: ProcessRunner,
    inputs: AwsDeploymentInputs,
    root: str,
    env: Mapping[str, str | None],
    *,
    var_file: Path,
    extra_args: tuple[str, ...] = (),
) -> None:
    """Destroy one root against its deployment state."""
    header(f"Terraform destroy: {root}")
    init(runner, inputs, root, env)
    runner.run(
        [
            "terraform",
            f"-chdir={root_dir(root)}",
            "destroy",
            _NONINTERACTIVE,
            "-auto-approve",
            f"-var-file={var_file}",
            *extra_args,
        ],
        env=env,
    )
