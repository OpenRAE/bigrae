"""Behavior tests for the shared deploy/bootstrap preflight (preflight.py)."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import deploy
import preflight
from preflight import Cloud, Mode, PreflightHost, Status
from tests.gcp_test_support import write_bundle

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def mock_stdin_tty():
    with patch("sys.stdin.isatty", return_value=True):
        yield


@pytest.fixture
def mock_stdin_non_tty():
    with patch("sys.stdin.isatty", return_value=False):
        yield


@pytest.fixture(autouse=True)
def prevent_hanging_on_input():
    """Guard: no test may block on real stdin."""
    with patch("builtins.input", return_value=""):
        yield


# --- Secret-name resolution ---------------------------------------------------


class TestAwsEnvironmentValidation:
    @pytest.mark.parametrize("environment", ["Proof", "x", "", "has_underscore", "a" * 21])
    def test_invalid_aws_deployment_name_fails_the_report(self, environment):
        report = preflight.run_preflight(Cloud.AWS, Mode.CI, environment, host=PreflightHost(env={}))
        assert not report.ok
        assert any(r.status is Status.FAIL for r in report.results)

    def test_gate_stops_on_an_invalid_aws_deployment_name(self):
        with pytest.raises(SystemExit) as exc:
            preflight.preflight_gate(Cloud.AWS, Mode.CI, "Invalid_Name", headless=True)
        assert exc.value.code == 1

    def test_aws_ci_mode_fails_closed_after_ci_deploy_retirement(self):
        # GitHub Actions tenant deployment is retired (#2573, ADR-073); Mode.CI must not false-pass.
        report = preflight.run_preflight(Cloud.AWS, Mode.CI, "example", host=PreflightHost(env={}))
        assert not report.ok
        assert [r.name for r in report.failures] == ["mode"]
        assert "retired" in report.failures[0].message


class TestRunPreflightGcpCi:
    def test_gcp_ci_mode_fails_closed_after_ci_deploy_retirement(self):
        # GitHub Actions tenant deployment is retired (#2672, ADR-070); Mode.CI must not false-pass.
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "example", host=PreflightHost(env={}))
        assert not report.ok
        assert [r.name for r in report.failures] == ["mode"]
        assert "retired" in report.failures[0].message
        assert preflight.secret_checks(Cloud.GCP) == []
        assert preflight.secret_checks(Cloud.GCP, component="deploy") == []

    def test_eval_secret_required_present_passes(self):
        check = preflight.SecretCheck("REQUIRED_INPUT", "Required input", True, "Set REQUIRED_INPUT.")
        result = preflight._eval_secret(check, {"REQUIRED_INPUT": "present"})
        assert result.status is Status.OK

    def test_eval_secret_required_missing_fails_without_optout(self):
        check = preflight.SecretCheck(
            "OPERATOR_PASSWORD",
            "Bootstrap operator password",
            True,
            "Set OPERATOR_PASSWORD.",
            opt_out_env=preflight.SKIP_OPERATOR_ENV,
        )
        result = preflight._eval_secret(check, {})
        assert result.status is Status.FAIL
        assert "OPERATOR_PASSWORD" in result.message

    def test_eval_secret_operator_optout_downgrades_to_warn(self):
        check = preflight.SecretCheck(
            "OPERATOR_EMAIL",
            "Bootstrap operator email",
            True,
            "Set OPERATOR_EMAIL.",
            opt_out_env=preflight.SKIP_OPERATOR_ENV,
        )
        result = preflight._eval_secret(check, {preflight.SKIP_OPERATOR_ENV: "true"})
        assert result.status is Status.WARN
        assert "opt-out" in result.message

    def test_optional_secret_missing_is_warn_not_fail(self):
        check = preflight.SecretCheck("OPTIONAL_INPUT", "Optional input", False, "Optional.")
        assert preflight._eval_secret(check, {}).status is Status.WARN


class TestRunPreflightLocal:
    def test_missing_tool_fails(self):
        report = preflight.run_preflight(
            Cloud.AWS,
            Mode.LOCAL,
            "dev",
            host=PreflightHost(env={}, repo_root=Path("/nonexistent"), tool_exists=lambda name: None),
        )
        assert any(r.name == "tool: terraform" and r.status is Status.FAIL for r in report.results)

    def test_tools_present_pass(self, tmp_path):
        report = preflight.run_preflight(
            Cloud.AWS,
            Mode.LOCAL,
            "dev",
            host=PreflightHost(env={}, repo_root=tmp_path, tool_exists=lambda name: f"/usr/bin/{name}"),
        )
        assert all(r.status is Status.OK for r in report.results if r.name.startswith("tool:"))

    def _eks_root(self, tmp_path, environment="dev"):
        eks = tmp_path / "platform" / "terraform" / "environments" / environment / "eks"
        eks.mkdir(parents=True)
        return eks

    def test_gcp_local_validates_the_deployment_input_bundle(self, tmp_path):
        """ADR-070: the local GCP preflight validates the bundle that gcp-deploy reads."""
        bundle = write_bundle(tmp_path / "bundle")
        report = preflight.run_preflight(
            Cloud.GCP,
            Mode.LOCAL,
            "acme",
            gcp_inputs=str(bundle),
            host=PreflightHost(env={}, tool_exists=lambda n: "/bin/x"),
        )
        assert any(r.name == "GCP deployment inputs" and r.status is Status.OK for r in report.results)
        tools = {r.name for r in report.results if r.name.startswith("tool: ")}
        assert {"tool: git", "tool: helm", "tool: oras", "tool: trivy", "tool: kubectl", "tool: gcloud"} <= tools
        assert "tool: docker" not in tools
        # The deployer image embeds its revision, so it needs no git.
        image = preflight.tool_checks(Cloud.GCP, {"BIGRAE_SOURCE_REVISION": "0" * 40})
        assert "git" not in {check.name for check in image}

    def test_gcp_local_flags_insecure_inputs(self, tmp_path):
        values = {"identity_allowed_email_domain": "example.com", "gke_master_authorized_cidrs": ["0.0.0.0/0"]}
        bundle = write_bundle(tmp_path / "bundle", terraform_values=values)
        report = preflight.run_preflight(
            Cloud.GCP,
            Mode.LOCAL,
            "acme",
            gcp_inputs=str(bundle),
            host=PreflightHost(env={}, tool_exists=lambda n: "/bin/x"),
        )
        assert not report.ok
        assert any("world-open" in result.message for result in report.failures)

    def test_gcp_local_requires_a_bundle(self):
        report = preflight.run_preflight(
            Cloud.GCP, Mode.LOCAL, "acme", host=PreflightHost(env={}, tool_exists=lambda n: "/bin/x")
        )
        assert any("--store" in result.message for result in report.failures)


# --- Report rendering ---------------------------------------------------------


class TestReport:
    def test_render_reports_pass_and_fail(self):
        report = preflight.run_preflight(
            Cloud.GCP, Mode.LOCAL, "acme", host=PreflightHost(env={}, tool_exists=lambda n: None)
        )
        rendered = report.render()
        assert "[FAIL]" in rendered
        assert "Result: FAIL" in rendered

    def test_render_reports_clean_pass(self):
        report = preflight.run_preflight(
            Cloud.AWS, Mode.LOCAL, "dev", host=PreflightHost(env={}, tool_exists=lambda n: "/bin/x")
        )
        rendered = report.render()
        assert "[ ok ]" in rendered
        assert "Result: PASS" in rendered


# --- Gate (interactive / headless) --------------------------------------------


class TestPreflightGate:
    def test_headless_pass_returns_report(self, mock_stdin_non_tty):
        with patch("shutil.which", return_value="/usr/bin/tool"):
            report = preflight.preflight_gate(Cloud.AWS, Mode.LOCAL, "dev")
        assert report.ok

    def test_headless_failure_exits(self, mock_stdin_non_tty):
        with pytest.raises(SystemExit) as exc:
            preflight.preflight_gate(Cloud.GCP, Mode.LOCAL, "acme", headless=True)
        assert exc.value.code == 1

    def test_interactive_confirms_manual_prereqs(self, mock_stdin_tty):
        # AWS local + component=None runs only the tool checks; a present PATH plus a
        # "yes" to the manual-prerequisite prompt passes the gate.
        with (
            patch("shutil.which", return_value="/usr/bin/tool"),
            patch("builtins.input", return_value="y"),
        ):
            report = preflight.preflight_gate(Cloud.AWS, Mode.LOCAL, "dev", headless=False)
        assert report.ok

    def test_interactive_abort_when_manual_prereqs_declined(self, mock_stdin_tty):
        with (
            patch("shutil.which", return_value="/usr/bin/tool"),
            patch("builtins.input", return_value="n"),
            pytest.raises(SystemExit),
        ):
            preflight.preflight_gate(Cloud.AWS, Mode.LOCAL, "dev", headless=False)


# --- Facade wiring ------------------------------------------------------------


class TestConfigEntrypoint:
    # #1828 codex cycle 2: the AWS bundle's eks-preflight doctor check derives the cloud and
    # profile from the same root config a deploy uses. That derivation is unit-tested here
    # through cloud_env_from_root_config. preflight.main is exercised in production as a
    # subprocess (the doctor check runs `python3 scripts/bootstrap/preflight.py --config ...`);
    # it is not called positionally in-process because deploy.py's compatibility facade exports
    # a single `main` (cli's) and _sync_modules propagates it onto every owner module with a
    # `main`, replacing preflight.main after any deploy facade call in the shared test process.
    AWS_EXAMPLE = REPO_ROOT / "shifter" / "installation" / "examples" / "aws.yaml"
    GCP_EXAMPLE = REPO_ROOT / "shifter" / "installation" / "examples" / "gcp.yaml"

    def test_cloud_env_derived_from_aws_root_config(self):
        cloud, environment = preflight.cloud_env_from_root_config(str(self.AWS_EXAMPLE))
        assert cloud is Cloud.AWS
        assert environment == "prod"  # examples/aws.yaml deployment.profile

    def test_cloud_env_derived_from_gcp_root_config(self):
        cloud, environment = preflight.cloud_env_from_root_config(str(self.GCP_EXAMPLE))
        assert cloud is Cloud.GCP
        assert environment == "prod"

    def test_standalone_cli_defaults_to_local_and_rejects_missing_gcp_bundle(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "bootstrap" / "preflight.py"),
                "--cloud",
                "gcp",
                "--env",
                "acme",
                "--headless",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 1
        combined = proc.stdout + proc.stderr
        assert "GCP deployment inputs" in combined
        assert "Preflight passed." not in combined

    def test_standalone_cli_ci_mode_fails_closed(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "bootstrap" / "preflight.py"),
                "--cloud",
                "gcp",
                "--env",
                "acme",
                "--mode",
                "ci",
                "--headless",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 1
        combined = proc.stdout + proc.stderr
        assert "CI deploy preflight is retired" in combined
        assert "Preflight passed." not in combined


class TestFacade:
    def test_deploy_reexports_run_preflight(self):
        expected = preflight.run_preflight(Cloud.GCP, Mode.CI, "acme", host=PreflightHost(env={}))
        actual = deploy.run_preflight(Cloud.GCP, Mode.CI, "acme", host=PreflightHost(env={}))

        assert actual == expected
        assert deploy.run_preflight._facade_original is preflight.run_preflight
        assert deploy.preflight_gate._facade_original is preflight.preflight_gate
