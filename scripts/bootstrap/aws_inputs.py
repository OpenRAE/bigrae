"""Deployment input bundle for the GitHub-less AWS deploy commands (#2573, ADR-073).

An AWS deployment keeps its deploy inputs outside the repository and outside
GitHub. The bundle is a deployment config bucket prefix
(``s3://<bucket>[/<prefix>]``) or a local directory with these objects:

``bigrae.yaml``
    The root installation config (``backend: aws``). Secrets appear only as
    references.
``terraform.tfvars.json``
    Values for the core, range, portal, and EKS roots. It must name the
    ``terraform_state_bucket``.
``range-images.json``
    AMI IDs for the ``kali``, ``ubuntu``, ``windows``, and ``dc`` range roles.

The loader copies the objects into a private working directory (0700 directory,
0600 files), validates them, and never prints their contents. It reuses the
private-file helpers and the process runner of the GCP commands.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from gcp_inputs import DeploymentInputError, private_workdir
from gcp_process import ProcessRunner

CONFIG_OBJECT = "bigrae.yaml"
TERRAFORM_VALUES_OBJECT = "terraform.tfvars.json"
RANGE_IMAGES_OBJECT = "range-images.json"
LOCK_OBJECT = "locks/deploy.lock"
BUNDLE_OBJECTS = (CONFIG_OBJECT, TERRAFORM_VALUES_OBJECT, RANGE_IMAGES_OBJECT)
RANGE_IMAGE_ROLES = ("kali", "ubuntu", "windows", "dc")

_S3_URL_RE = re.compile(r"^s3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9](?:/[A-Za-z0-9._-]+)*/?$")
_ENVIRONMENT_RE = re.compile(r"^[a-z][a-z0-9-]{1,18}[a-z0-9]$")
_AMI_RE = re.compile(r"^ami-[0-9a-f]{8,17}$")
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_REGION_RE = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-\d$")
_MAX_INPUT_BYTES = 1_048_576


def is_s3_url(source: str) -> bool:
    """Return True when ``source`` names a config bucket prefix."""
    return source.startswith("s3://")


def s3_object_url(source: str, name: str) -> str:
    """Join a bucket prefix and an object name."""
    if not _S3_URL_RE.fullmatch(source):
        raise DeploymentInputError("deployment store must be s3://<bucket>[/<prefix>]")
    return f"{source.rstrip('/')}/{name}"


def _checked_copy(target: Path, name: str) -> Path:
    """Restrict a copied bundle file to the owner and bound its size."""
    target.chmod(0o600)
    if target.stat().st_size > _MAX_INPUT_BYTES:
        raise DeploymentInputError(f"{name} exceeds {_MAX_INPUT_BYTES} bytes")
    return target


def fetch_bundle(source: str, workdir: Path, runner: ProcessRunner, env: Mapping[str, str | None]) -> dict[str, Path]:
    """Copy the bundle objects that exist at ``source`` into ``workdir``."""
    private_workdir(workdir)
    copied: dict[str, Path] = {}
    if is_s3_url(source):
        base = s3_object_url(source, "").rstrip("/")
        listing = runner.run(["aws", "s3", "ls", f"{base}/"], env=env).stdout.splitlines()
        present = {line.split()[-1] for line in listing if line.strip() and not line.strip().startswith("PRE ")}
        for name in BUNDLE_OBJECTS:
            if name in present:
                target = workdir / name
                target.unlink(missing_ok=True)
                runner.run(["aws", "s3", "cp", "--only-show-errors", f"{base}/{name}", str(target)], env=env)
                copied[name] = _checked_copy(target, name)
        return copied
    directory = Path(source)
    if not directory.is_dir():
        raise DeploymentInputError(f"deployment input directory {directory} does not exist")
    for name in BUNDLE_OBJECTS:
        candidate = directory / name
        if candidate.is_file():
            target = workdir / name
            target.unlink(missing_ok=True)
            target.write_bytes(candidate.read_bytes())
            copied[name] = _checked_copy(target, name)
    return copied


def _read_json_object(path: Path, what: str) -> dict[str, object]:
    """Read a JSON file that must hold one object."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise DeploymentInputError(f"{what} must be a readable JSON object") from None
    if not isinstance(value, dict):
        raise DeploymentInputError(f"{what} must be a JSON object")
    return value


def parse_range_images(path: Path | None) -> dict[str, str]:
    """Validate ``range-images.json``: role to AMI ID."""
    if path is None:
        return {}
    raw = _read_json_object(path, RANGE_IMAGES_OBJECT)
    unknown = sorted(set(raw) - set(RANGE_IMAGE_ROLES))
    if unknown:
        raise DeploymentInputError(f"{RANGE_IMAGES_OBJECT} has unsupported roles: {', '.join(unknown)}")
    images: dict[str, str] = {}
    for role, ami in raw.items():
        if not isinstance(ami, str) or not _AMI_RE.fullmatch(ami):
            raise DeploymentInputError(f"{RANGE_IMAGES_OBJECT} role {role!r} must be an AMI ID")
        images[role] = ami
    return images


def validate_environment(environment: str) -> str:
    """Return ``environment`` when it follows the AWS deployment naming grammar."""
    if not _ENVIRONMENT_RE.fullmatch(environment):
        raise DeploymentInputError(
            "environment must be 3-20 lowercase letters, digits, or hyphens, and start with a letter"
        )
    return environment


@dataclass(frozen=True)
class AwsDeploymentInputs:
    """Validated AWS deployment inputs, held in a private working directory."""

    source: str
    workdir: Path
    environment: str
    region: str
    state_bucket: str
    config_path: Path
    root_config: object
    terraform_values_path: Path
    terraform_values: dict[str, object]
    range_images: dict[str, str] = field(default_factory=dict)

    @property
    def profile(self) -> str:
        """Deployment profile that selects the chart values file."""
        return str(self.root_config.deployment.profile)  # type: ignore[attr-defined]

    @property
    def public_hostname(self) -> str:
        """Public hostname from ``deployment.domain``."""
        return str(self.root_config.deployment.domain)  # type: ignore[attr-defined]


def load_deployment_inputs(
    source: str,
    workdir: Path,
    runner: ProcessRunner,
    env: Mapping[str, str | None],
    *,
    environment: str = "",
) -> AwsDeploymentInputs:
    """Fetch and validate an AWS deployment input bundle."""
    from installation.errors import InstallationConfigError
    from installation.loader import load_root_config

    copied = fetch_bundle(source, workdir, runner, env)
    config_path = copied.get(CONFIG_OBJECT)
    if config_path is None:
        raise DeploymentInputError(f"deployment inputs must include {CONFIG_OBJECT}")
    try:
        root_config = load_root_config(config_path)
    except InstallationConfigError as exc:
        raise DeploymentInputError(str(exc)) from None
    if root_config.backend != "aws":
        raise DeploymentInputError("the AWS deploy commands require backend: aws")
    region = str(root_config.settings.get("region", ""))
    if not _REGION_RE.fullmatch(region):
        raise DeploymentInputError("settings.region must name an AWS region")
    values_path = copied.get(TERRAFORM_VALUES_OBJECT)
    if values_path is None:
        raise DeploymentInputError(f"deployment inputs must include {TERRAFORM_VALUES_OBJECT}")
    values = _read_json_object(values_path, TERRAFORM_VALUES_OBJECT)
    state_bucket = str(values.get("terraform_state_bucket", ""))
    if not _BUCKET_RE.fullmatch(state_bucket):
        raise DeploymentInputError(f"{TERRAFORM_VALUES_OBJECT} must name terraform_state_bucket")
    return AwsDeploymentInputs(
        source=source,
        workdir=workdir,
        environment=validate_environment(environment or root_config.deployment.name),
        region=region,
        state_bucket=state_bucket,
        config_path=config_path,
        root_config=root_config,
        terraform_values_path=values_path,
        terraform_values=values,
        range_images=parse_range_images(copied.get(RANGE_IMAGES_OBJECT)),
    )
