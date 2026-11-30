"""Behavior tests for the shared deploy/bootstrap preflight (preflight.py)."""

import re
from pathlib import Path
from unittest.mock import patch

import pytest

import deploy
import preflight
from preflight import Cloud, Mode, PreflightHost, Status
from tests.gcp_test_support import write_bundle

REPO_ROOT = Path(__file__).resolve().parents[3]
GCP_CI_ADAPTER_DOC = REPO_ROOT / "docs" / "dev" / "gcp-ci-adapter.md"

# Full set of GCP secrets present in a healthy CI environment.
GCP_CI_ENV = {
    "GCP_PROJECT_ID": "example-gcp-project",
    "SHIFTER_CONFIG_GCP_DEV": "backend: gcp\nsettings: {}\n",
    "GCP_PUBLIC_HOSTNAME": "gcp.example.test",
    "GCP_IDENTITY_ALLOWED_EMAIL_DOMAIN": "example.test",
    "GCP_DEPLOY_SERVICE_ACCOUNT": "deploy@example-gcp-project.iam.gserviceaccount.com",
    "GCP_RELEASE_SCAN_SERVICE_ACCOUNT": "scan@example-gcp-project.iam.gserviceaccount.com",
    "GCP_WORKLOAD_IDENTITY_PROVIDER": "projects/1/locations/global/workloadIdentityPools/p/providers/gh",
    "GCP_BOOTSTRAP_ADMIN_EMAIL": "operator@example.test",
    "GCP_BOOTSTRAP_ADMIN_PASSWORD": "example-admin-password",
}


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

    def test_aws_ci_mode_reads_no_github_secrets(self):
        # A GitHub-less AWS deployment reads its inputs from the bundle (#2573).
        report = preflight.run_preflight(Cloud.AWS, Mode.CI, "example", host=PreflightHost(env={}))
        assert report.ok
        assert report.results == []


class TestRunPreflightGcpCi:
    def test_all_secrets_present_passes(self):
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=dict(GCP_CI_ENV)))
        assert report.ok
        assert report.failures == []

    def test_missing_required_secret_fails(self):
        env = dict(GCP_CI_ENV)
        del env["GCP_PROJECT_ID"]
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=env))
        assert not report.ok
        assert any("GCP_PROJECT_ID" in r.message and r.status is Status.FAIL for r in report.results)

    def test_missing_shifter_config_fails(self):
        env = dict(GCP_CI_ENV)
        del env["SHIFTER_CONFIG_GCP_DEV"]
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=env))
        assert not report.ok
        assert any("SHIFTER_CONFIG_GCP_DEV" in r.message and r.status is Status.FAIL for r in report.results)

    def test_shared_gcp_service_account_does_not_satisfy_deploy_preflight(self):
        env = dict(GCP_CI_ENV)
        del env["GCP_DEPLOY_SERVICE_ACCOUNT"]
        env["GCP_SERVICE_ACCOUNT"] = "legacy@example-gcp-project.iam.gserviceaccount.com"
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=env))
        assert not report.ok
        assert any("GCP_DEPLOY_SERVICE_ACCOUNT" in check.message for check in report.failures)

    def test_missing_release_scan_identity_fails(self):
        env = dict(GCP_CI_ENV)
        del env["GCP_RELEASE_SCAN_SERVICE_ACCOUNT"]
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=env))
        assert not report.ok
        assert any("GCP_RELEASE_SCAN_SERVICE_ACCOUNT" in check.message for check in report.failures)

    def test_deploy_boundary_does_not_require_release_scan_identity(self):
        env = dict(GCP_CI_ENV)
        del env["GCP_RELEASE_SCAN_SERVICE_ACCOUNT"]
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", component="deploy", host=PreflightHost(env=env))
        assert report.ok
        assert all("GCP_RELEASE_SCAN_SERVICE_ACCOUNT" not in check.message for check in report.results)

    def test_missing_operator_creds_fail_without_optout(self):
        env = dict(GCP_CI_ENV)
        del env["GCP_BOOTSTRAP_ADMIN_PASSWORD"]
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=env))
        assert not report.ok
        assert any("GCP_BOOTSTRAP_ADMIN_PASSWORD" in r.message and r.status is Status.FAIL for r in report.results)

    def test_operator_optout_downgrades_to_warn(self):
        env = dict(GCP_CI_ENV)
        del env["GCP_BOOTSTRAP_ADMIN_EMAIL"]
        del env["GCP_BOOTSTRAP_ADMIN_PASSWORD"]
        env[preflight.SKIP_OPERATOR_ENV] = "true"
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=env))
        assert report.ok
        warns = [r for r in report.results if r.status is Status.WARN]
        assert any("opt-out" in r.message for r in warns)

    def test_optional_secret_missing_is_warn_not_fail(self):
        check = preflight.SecretCheck("OPTIONAL_INPUT", "Optional input", False, "Optional.")
        assert preflight._eval_secret(check, {}).status is Status.WARN

    def test_unused_cidr_secret_is_not_checked(self):
        """CI never applied GCP_MASTER_AUTHORIZED_CIDRS; the private endpoint needs no CIDRs (#2571)."""
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=dict(GCP_CI_ENV)))
        assert all("GCP_MASTER_AUTHORIZED_CIDRS" not in result.message for result in report.results)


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
        env = dict(GCP_CI_ENV)
        del env["GCP_PROJECT_ID"]
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=env))
        rendered = report.render()
        assert "[FAIL]" in rendered
        assert "Result: FAIL" in rendered

    def test_render_reports_clean_pass(self):
        report = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=dict(GCP_CI_ENV)))
        assert "Result: PASS" in report.render()


# --- Gate (interactive / headless) --------------------------------------------


class TestPreflightGate:
    def _set_gcp_env(self, monkeypatch, omit=()):
        """Put a healthy GCP secret set on the real process env (the gate reads os.environ)."""
        monkeypatch.delenv(preflight.SKIP_OPERATOR_ENV, raising=False)
        for key, value in GCP_CI_ENV.items():
            if key in omit:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, value)

    def test_headless_pass_returns_report(self, mock_stdin_non_tty, monkeypatch):
        self._set_gcp_env(monkeypatch)
        report = preflight.preflight_gate(Cloud.GCP, Mode.CI, "gcp-dev")
        assert report.ok

    def test_headless_failure_exits(self, mock_stdin_non_tty, monkeypatch):
        self._set_gcp_env(monkeypatch, omit=("GCP_PROJECT_ID",))
        with pytest.raises(SystemExit) as exc:
            preflight.preflight_gate(Cloud.GCP, Mode.CI, "gcp-dev", headless=True)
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


class TestFacade:
    def test_deploy_reexports_run_preflight(self):
        expected = preflight.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=dict(GCP_CI_ENV)))
        actual = deploy.run_preflight(Cloud.GCP, Mode.CI, "gcp-dev", host=PreflightHost(env=dict(GCP_CI_ENV)))

        assert actual == expected
        assert deploy.run_preflight._facade_original is preflight.run_preflight
        assert deploy.preflight_gate._facade_original is preflight.preflight_gate


# --- Parity with docs/dev/deploy-secrets.md and docs/dev/gcp-ci-adapter.md ----


def _required_secrets_in_section(text: str, heading: str) -> set[str]:
    """Extract secret names marked required=yes in a markdown table under a heading."""
    section = _slice_section(text, heading)
    names: set[str] = set()
    name_idx = required_idx = None
    for row in section.splitlines():
        if not row.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        header_cells = [c.lower() for c in cells]
        if "required" in header_cells and ("name" in header_cells or "secret" in header_cells):
            required_idx = header_cells.index("required")
            name_idx = header_cells.index("name") if "name" in header_cells else header_cells.index("secret")
            continue
        if name_idx is None or set("".join(cells)) <= set("-: "):
            continue
        if required_idx < len(cells) and cells[required_idx].lower() in {"yes", "required", "y"}:
            names.add(cells[name_idx].strip("`").strip())
    return names


def _slice_section(text: str, heading: str) -> str:
    """Return the text from a heading line to the next same-or-higher heading."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if heading in line and line.startswith("#"))
    level = len(re.match(r"#+", lines[start]).group())
    end = len(lines)
    for i in range(start + 1, len(lines)):
        match = re.match(r"#+", lines[i])
        if match and len(match.group()) <= level:
            end = i
            break
    return "\n".join(lines[start:end])


def _spec_required(cloud: Cloud, environment: str) -> set[str]:
    return {c.env_var for c in preflight.secret_checks(cloud, environment) if c.required}


class TestDocParity:
    def test_gcp_spec_matches_gcp_ci_adapter_doc(self):
        text = GCP_CI_ADAPTER_DOC.read_text()
        doc_required = _required_secrets_in_section(text, "GitHub secrets and variables")
        assert _spec_required(Cloud.GCP, "gcp-dev") == doc_required
