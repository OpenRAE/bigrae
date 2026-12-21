"""Tests for the GitHub-less AWS deploy commands (#2573, ADR-073).

The process boundary is a recording runner, so every assertion is about the
fixed argv that the commands would run. No AWS, Terraform, or registry call
leaves the test.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import aws_deploy
import aws_foundation
import aws_terraform
from aws_inputs import load_deployment_inputs
from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult

_CONFIG = """\
version: 1
backend: aws
deployment:
  name: example
  domain: example.test
  profile: dev
secrets:
  django_secret_key: shifter/example/django-secret-key
  db_password: shifter/example/db-password
settings:
  region: us-east-2
  release_trust:
    github_repository_id: "123"
    github_owner_id: "456"
"""


@dataclass
class RecordingRunner:
    """Record each argv and answer it from a small script."""

    responses: dict[str, ProcessResult] = field(default_factory=dict)
    calls: list[list[str]] = field(default_factory=list)

    def run(self, argv, *, env=None, check=True, **_kwargs):
        command = [str(part) for part in argv]
        self.calls.append(command)
        for marker, result in self.responses.items():
            if marker in " ".join(command):
                return result
        return ProcessResult(0, "", "")


def _bundle(tmp_path: Path, *, config: str = _CONFIG, values: dict | None = None, images: dict | None = None) -> Path:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "bigrae.yaml").write_text(config, encoding="utf-8")
    payload = {"terraform_state_bucket": "example-state"} if values is None else values
    (bundle / "terraform.tfvars.json").write_text(json.dumps(payload), encoding="utf-8")
    (bundle / "range-images.json").write_text(json.dumps(images or {"kali": "ami-0123456789abcdef0"}), encoding="utf-8")
    return bundle


def _inputs(tmp_path: Path, **kwargs):
    return load_deployment_inputs(str(_bundle(tmp_path, **kwargs)), tmp_path / "work", RecordingRunner(), {})


def test_bundle_loads_the_deployment_values(tmp_path):
    inputs = _inputs(tmp_path)
    assert inputs.environment == "example"
    assert inputs.region == "us-east-2"
    assert inputs.state_bucket == "example-state"
    assert inputs.range_images == {"kali": "ami-0123456789abcdef0"}
    assert (inputs.workdir / "bigrae.yaml").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"values": {}}, "terraform_state_bucket"),
        ({"images": {"linux": "ami-0123456789abcdef0"}}, "unsupported roles"),
        ({"images": {"kali": "not-an-ami"}}, "AMI ID"),
        ({"config": _CONFIG.replace("backend: aws", "backend: gcp")}, "backend"),
    ],
)
def test_invalid_bundles_are_refused(tmp_path, kwargs, match):
    with pytest.raises(DeploymentInputError, match=match):
        _inputs(tmp_path, **kwargs)


def test_backend_and_var_files_carry_only_deployment_values(tmp_path):
    inputs = _inputs(tmp_path)
    backend = aws_terraform.write_backend_config(inputs, "portal").read_text()
    assert 'key          = "example/portal/terraform.tfstate"' in backend
    assert 'bucket       = "example-state"' in backend
    values = json.loads(aws_terraform.write_var_file(inputs, extra={"deployment_role_arn": "arn"}).read_text())
    assert values["environment"] == "example"
    assert values["aws_region"] == "us-east-2"
    assert values["range_ami_ids"] == {"kali": "ami-0123456789abcdef0"}
    assert values["deployment_role_arn"] == "arn"


def test_apply_plans_to_a_saved_plan_and_applies_exactly_that_plan(tmp_path):
    inputs = _inputs(tmp_path)
    runner = RecordingRunner()
    var_file = aws_terraform.write_var_file(inputs)
    aws_terraform.apply(runner, inputs, "range", {}, var_file=var_file)
    verbs = [call[2] for call in runner.calls]
    assert verbs == ["init", "plan", "apply"]
    plan_out = next(arg for arg in runner.calls[1] if arg.startswith("-out="))
    assert runner.calls[2][-1] == plan_out.removeprefix("-out=")
    # Plan and apply wait on the S3 state lock (GEN-2004).
    assert "-lock-timeout=5m" in runner.calls[1] and "-lock-timeout=5m" in runner.calls[2]
    assert runner.calls[0][1].endswith("platform/terraform/environments/aws/range")


def test_dry_run_plans_without_apply(tmp_path):
    inputs = _inputs(tmp_path)
    runner = RecordingRunner()
    aws_terraform.apply(runner, inputs, "core", {}, var_file=aws_terraform.write_var_file(inputs), dry_run=True)
    assert [call[2] for call in runner.calls] == ["init", "plan"]


def test_a_held_lock_stops_the_run(tmp_path):
    inputs = _inputs(tmp_path)
    inputs = type(inputs)(**{**inputs.__dict__, "source": "s3://example-config"})
    runner = RecordingRunner(responses={"put-object": ProcessResult(1, "", "PreconditionFailed")})
    with pytest.raises(aws_deploy.AwsDeployError, match="holds the lock"):
        aws_deploy.acquire_lock(runner, inputs, {})
    put = runner.calls[0]
    assert put[put.index("--if-none-match") + 1] == "*"
    assert put[put.index("--key") + 1] == "locks/deploy.lock"


def test_release_trust_comes_from_settings(tmp_path):
    trust = aws_deploy.release_trust(_inputs(tmp_path), "a" * 40)
    assert (trust.repository_id, trust.owner_id) == ("123", "456")


def test_release_trust_is_required(tmp_path):
    config = _CONFIG.split("  release_trust:")[0]
    with pytest.raises(aws_deploy.AwsDeployError, match="release_trust"):
        aws_deploy.release_trust(_inputs(tmp_path, config=config), "a" * 40)


def test_destroy_requires_the_deployment_name(tmp_path):
    options = aws_deploy.AwsDestroyOptions(source=str(_bundle(tmp_path)), confirm="other")
    with pytest.raises(aws_deploy.AwsDeployError, match="--confirm example"):
        aws_deploy.run_aws_destroy(options, runner=RecordingRunner())


def test_destroy_scopes_teardown_to_the_confirmed_deployment(tmp_path, monkeypatch):
    import aws_destroy

    contexts = []
    monkeypatch.setattr(aws_destroy, "teardown", contexts.append)
    runner = RecordingRunner(responses={"get-caller-identity": ProcessResult(0, "123456789012\n", "")})
    options = aws_deploy.AwsDestroyOptions(source=str(_bundle(tmp_path)), confirm="example")

    assert aws_deploy.run_aws_destroy(options, runner=runner) == 0
    (context,) = contexts
    assert context.env == "example"
    assert context.region == "us-east-2"
    assert context.state_bucket == "example-state"


def test_scan_finding_stops_the_run_before_any_change(tmp_path):
    inputs = _inputs(tmp_path)
    runner = RecordingRunner(responses={"trivy": ProcessResult(1, "", "")})
    with pytest.raises(aws_deploy.AwsDeployError, match="portal"):
        aws_deploy.scan_release(runner, inputs, {"portal": "ghcr.io/example/portal@sha256:" + "a" * 64}, {}, run_id="r")
    assert all(call[0] == "trivy" for call in runner.calls)


def test_foundation_creates_hardened_buckets_and_applies_the_iam_root(tmp_path):
    runner = RecordingRunner(responses={"head-bucket": ProcessResult(1, "", "Not Found")})
    aws_foundation.run_foundation(
        aws_foundation.FoundationOptions(
            environment="example",
            region="us-east-2",
            state_bucket="example-state",
            config_bucket="example-config",
            operator_principal_arns=("arn:aws:iam::123456789012:role/example-admin",),
        ),
        runner=runner,
    )
    joined = [" ".join(call) for call in runner.calls]
    assert sum("create-bucket" in call for call in joined) == 2
    assert sum("put-public-access-block" in call for call in joined) == 2
    terraform = [call for call in runner.calls if call[0] == "terraform"]
    assert [call[2] for call in terraform] == ["init", "plan", "apply"]
    assert terraform[0][1].endswith("platform/terraform/global/iam")


def test_foundation_requires_an_operator(tmp_path):
    with pytest.raises(ValueError, match="operator-principal-arn"):
        aws_foundation.run_foundation(
            aws_foundation.FoundationOptions(
                environment="example",
                region="us-east-2",
                state_bucket="example-state",
                config_bucket="example-config",
                operator_principal_arns=(),
            ),
            runner=RecordingRunner(),
        )


def test_images_copy_into_ecr_with_the_ecr_helper_and_keep_present_digests(tmp_path):
    inputs = _inputs(tmp_path)
    digest = "sha256:" + "b" * 64
    identities = {name: f"ghcr.io/example/{name}@{digest}" for name in aws_deploy.RELEASE_IMAGES}
    ecr = "123456789012.dkr.ecr.us-east-2.amazonaws.com"
    outputs = {
        output: {"value": f"{ecr}/shifter-example-{name}"} for name, (output, _key) in aws_deploy.RELEASE_IMAGES.items()
    }
    # The portal digest is already present; every other image is copied.
    present = f"{ecr}/shifter-example-portal@{digest}"
    runner = RecordingRunner(
        responses={
            f"resolve {present}": ProcessResult(0, digest, ""),
            "resolve " + ecr: ProcessResult(1, "", "not found"),
        }
    )

    def answer(argv, **kwargs):
        command = [str(part) for part in argv]
        runner.calls.append(command)
        if command[:2] == ["oras", "resolve"] and command[2] == present:
            return ProcessResult(0, digest, "")
        if command[:2] == ["oras", "resolve"] and "@" in command[2]:
            return ProcessResult(1, "", "not found")
        if command[:2] == ["oras", "resolve"]:
            return ProcessResult(0, digest + "\n", "")
        return ProcessResult(0, "", "")

    runner.run = answer  # type: ignore[method-assign]
    images = json.loads(
        aws_deploy.import_images(runner, inputs, identities, outputs, {}, source_revision="c" * 40).read_text()
    )
    assert images["platform"] == present
    assert images["guacamoleClient"] == f"{ecr}/shifter-example-guacamole-client@{digest}"
    copies = [call for call in runner.calls if call[:2] == ["oras", "cp"]]
    assert len(copies) == len(aws_deploy.RELEASE_IMAGES) - 1
    helper = json.loads((inputs.workdir / "docker" / "config.json").read_text())
    assert helper == {"credHelpers": {ecr: "ecr-login"}}


@pytest.mark.parametrize(("apply_immediately", "checks"), [(True, 2), (False, 1)])
def test_portal_verification_runs_the_inspection_check_and_the_rds_check_when_requested(
    tmp_path, apply_immediately, checks
):
    inputs = _inputs(
        tmp_path, values={"terraform_state_bucket": "example-state", "db_apply_immediately": apply_immediately}
    )
    runner = RecordingRunner()
    aws_deploy.verify_portal(runner, inputs, {})
    scripts = [Path(call[1]).name for call in runner.calls]
    assert scripts[0] == "assert_portal_inspection.py"
    assert len(scripts) == checks
    assert all(call[2:] == ["--tf-outputs-from", str(aws_terraform.root_dir("portal"))] for call in runner.calls)


def test_range_egress_comes_from_the_root_config(tmp_path):
    config = _CONFIG + "  range_egress:\n    mode: allowlist\n    allowed_cidrs:\n      - 203.0.113.0/24\n"
    values = json.loads(aws_terraform.write_var_file(_inputs(tmp_path, config=config)).read_text())
    assert values["victim_allowed_cidrs"] == ["203.0.113.0/24"]
    assert values["range_egress_mode"] == "allowlist"


def test_absent_range_egress_keeps_the_status_quo_posture(tmp_path):
    values = json.loads(aws_terraform.write_var_file(_inputs(tmp_path)).read_text())
    assert values["victim_allowed_cidrs"] == []


def test_secret_rotation_defaults_and_overrides_flow_to_terraform_vars(tmp_path):
    (tmp_path / "defaults").mkdir()
    (tmp_path / "custom").mkdir()
    defaults = json.loads(aws_terraform.write_var_file(_inputs(tmp_path / "defaults")).read_text())
    assert defaults["db_master_password_rotation_days"] == 7
    assert defaults["cognito_secret_rotation_days"] == 30
    assert defaults["django_secret_rotation_days"] == 30
    assert defaults["dc_domain_password_rotation_days"] == 30

    config = (
        _CONFIG
        + "  secret_rotation:\n"
        + "    database: 14\n"
        + "    cognito: never\n"
        + "    django: 60\n"
        + "    dc-domain-password: never\n"
    )
    custom = json.loads(aws_terraform.write_var_file(_inputs(tmp_path / "custom", config=config)).read_text())
    assert custom["db_master_password_rotation_days"] == 14
    assert custom["cognito_secret_rotation_days"] is None
    assert custom["django_secret_rotation_days"] == 60
    assert custom["dc_domain_password_rotation_days"] is None
