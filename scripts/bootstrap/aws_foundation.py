"""Foundation of a GitHub-less AWS deployment (``aws-foundation``, #2573, ADR-073).

An operator runs this once for each deployment, with administrator credentials
in the target account. It creates the hardened Terraform state bucket and the
deployment config bucket, turns on EBS encryption by default, and applies the
foundation root (``platform/terraform/global/iam``). The foundation creates the
``shifter-<environment>-deploy`` role. Only the named operator principals can
assume it. No GitHub trust exists.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from aws_inputs import validate_environment
from bootstrap_core import get_repo_root, header, info, success
from gcp_inputs import private_workdir, write_private_file
from gcp_process import ProcessRunner

_PUBLIC_ACCESS_BLOCK = json.dumps(
    {"BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True}
)
_NONINTERACTIVE = "-input=false"
_LOCK_TIMEOUT = "-lock-timeout=5m"
_ENCRYPTION = json.dumps({"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})


@dataclass(frozen=True)
class FoundationOptions:
    """Inputs of one ``aws-foundation`` run."""

    environment: str
    region: str
    state_bucket: str
    config_bucket: str
    operator_principal_arns: Sequence[str]
    profile: str = ""
    dry_run: bool = False


def ensure_bucket(runner: ProcessRunner, name: str, region: str, env: Mapping[str, str | None]) -> None:
    """Create a private, versioned, encrypted bucket, or harden an existing one."""
    exists = runner.run(["aws", "s3api", "head-bucket", "--bucket", name], env=env, check=False).returncode == 0
    if not exists:
        create = ["aws", "s3api", "create-bucket", "--bucket", name, "--region", region]
        if region != "us-east-1":
            create += ["--create-bucket-configuration", f"LocationConstraint={region}"]
        runner.run(create, env=env)
    runner.run(
        [
            "aws",
            "s3api",
            "put-bucket-versioning",
            "--bucket",
            name,
            "--versioning-configuration",
            "Status=Enabled",
        ],
        env=env,
    )
    runner.run(
        [
            "aws",
            "s3api",
            "put-bucket-encryption",
            "--bucket",
            name,
            "--server-side-encryption-configuration",
            _ENCRYPTION,
        ],
        env=env,
    )
    runner.run(
        [
            "aws",
            "s3api",
            "put-public-access-block",
            "--bucket",
            name,
            "--public-access-block-configuration",
            _PUBLIC_ACCESS_BLOCK,
        ],
        env=env,
    )


def ensure_ebs_encryption(runner: ProcessRunner, region: str, env: Mapping[str, str | None]) -> None:
    """Turn on EBS encryption by default; the range provisioner requires encrypted volumes."""
    current = runner.run(
        [
            "aws",
            "ec2",
            "get-ebs-encryption-by-default",
            "--region",
            region,
            "--query",
            "EbsEncryptionByDefault",
            "--output",
            "text",
        ],
        env=env,
    ).stdout.strip()
    if current != "True":
        runner.run(["aws", "ec2", "enable-ebs-encryption-by-default", "--region", region], env=env)


def run_foundation(options: FoundationOptions, *, runner: ProcessRunner | None = None) -> int:
    """Create the buckets and apply the foundation root."""
    runner = runner or ProcessRunner()
    environment = validate_environment(options.environment)
    if not options.operator_principal_arns:
        raise ValueError("name at least one --operator-principal-arn")
    env: dict[str, str | None] = {"AWS_PROFILE": options.profile} if options.profile else {}
    header(f"AWS foundation: {environment}")
    workdir = private_workdir(Path(tempfile.mkdtemp(prefix="shifter-aws-foundation-")))
    if options.dry_run:
        info("Dry run: no bucket or account setting changes")
    else:
        ensure_bucket(runner, options.state_bucket, options.region, env)
        ensure_bucket(runner, options.config_bucket, options.region, env)
        ensure_ebs_encryption(runner, options.region, env)
    backend = write_private_file(
        workdir / "foundation.s3.tfbackend",
        "\n".join(
            [
                f'bucket       = "{options.state_bucket}"',
                f'key          = "{environment}/foundation/terraform.tfstate"',
                f'region       = "{options.region}"',
                "encrypt      = true",
                "use_lockfile = true",
            ]
        )
        + "\n",
    )
    var_file = write_private_file(
        workdir / "foundation.tfvars.json",
        json.dumps(
            {
                "environment": environment,
                "aws_region": options.region,
                "operator_principal_arns": list(options.operator_principal_arns),
            }
        ),
    )
    chdir = f"-chdir={get_repo_root() / 'platform' / 'terraform' / 'global' / 'iam'}"
    plan = workdir / "foundation.tfplan"
    runner.run(["terraform", chdir, "init", _NONINTERACTIVE, "-reconfigure", f"-backend-config={backend}"], env=env)
    runner.run(
        ["terraform", chdir, "plan", _NONINTERACTIVE, _LOCK_TIMEOUT, f"-var-file={var_file}", f"-out={plan}"],
        env=env,
    )
    if not options.dry_run:
        runner.run(["terraform", chdir, "apply", _NONINTERACTIVE, _LOCK_TIMEOUT, str(plan)], env=env)
        success(f"Foundation of {environment} is applied; operators assume shifter-{environment}-deploy")
    return 0
