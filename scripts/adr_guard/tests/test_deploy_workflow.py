"""Deploy control-plane verification suite (GitHub #921 + #935, consolidated).

Reads deploy.yml and the reusable deploy workflows as data via the single
workflow-as-data model in ``adr_guard.py`` (the ``_dw_*`` helpers) and asserts
the gating invariants that ``actionlint`` (syntax only) and the narrow ADR
checks cannot infer:

* ADR-003-R5 runner exposure - no pull_request event reaches a self-hosted
  deploy job (also enforced as the hard ``deploy-workflow-runner-exposure``
  adr_guard check; here proven semantically against every self-hosted job).
* #781 - every deploy job fails closed when an upstream is failure/cancelled.
* #892 - branch/event routing: only workflow_dispatch on main is a prod-apply
  path; no pull_request routes a provider deploy; dev/main never deploy.
* #913 / R-A2 - the portal_image (app image) vs shifter_platform (Terraform)
  change-filter split is preserved.
* Mutating deploy jobs bind a GitHub Environment (#935); the engine deploy
  pins an immutable ECR digest instead of a mutable tag lookup (#935).

This replaces the substring-based ``test_deploy_workflow_security.py`` and the
standalone ``scripts/workflow_gating/`` suite, which proved the same
runner-exposure/PR-routing invariants by string matching; the model here
evaluates the if-expression, so a guard broadened with ``|| always()`` is
caught. See the #921 architecture preflight.
"""

from __future__ import annotations

import copy
import importlib.util
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import ClassVar

import yaml

MODULE_PATH = Path(__file__).resolve().parents[1] / "adr_guard.py"
SPEC = importlib.util.spec_from_file_location("adr_guard", MODULE_PATH)
ADR_GUARD = importlib.util.module_from_spec(SPEC)
sys.modules["adr_guard"] = ADR_GUARD
SPEC.loader.exec_module(ADR_GUARD)

REPO_ROOT = Path(__file__).resolve().parents[3]
REUSABLE_PATHS = ADR_GUARD._DW_REUSABLE_WORKFLOW_PATHS

# No GitHub workflow deploys a tenant on AWS (#2573) or GCP (#2672).
DEPLOY_JOBS: tuple[str, ...] = ()


def _load(name: str) -> dict:
    return ADR_GUARD._dw_load_workflow(REPO_ROOT, f".github/workflows/{name}")


class TestRunnerExposure(unittest.TestCase):
    """ADR-003-R5: no pull_request event reaches a self-hosted deploy job."""

    def test_runner_exposure_check_passes_on_real_workflows(self):
        self.assertEqual(ADR_GUARD.check_deploy_runner_exposure(REPO_ROOT, None), [])

    def test_no_real_workflow_uses_self_hosted_runners(self):
        wf_dir = REPO_ROOT / ".github" / "workflows"
        workflow_files = sorted(p for p in wf_dir.iterdir() if p.is_file() and p.suffix in (".yml", ".yaml"))
        self.assertTrue(workflow_files, "expected GitHub Actions workflows")
        for path in workflow_files:
            rel = f".github/workflows/{path.name}"
            wf = ADR_GUARD._dw_load_workflow(REPO_ROOT, rel)
            for jid, job in ADR_GUARD._dw_jobs(wf, rel).items():
                self.assertFalse(
                    ADR_GUARD._dw_is_self_hosted(job),
                    f"{rel}:{jid} unexpectedly selects a self-hosted runner",
                )

    def test_check_flags_pr_reachable_self_hosted_job_in_any_workflow(self):
        deploy_clean = (
            "name: Deploy\n"
            "on: [pull_request, push]\n"
            "jobs:\n"
            "  quality:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo ok\n"
        )
        exposed_wf = (
            "name: Custom\n"
            "on: [pull_request, workflow_dispatch]\n"
            "jobs:\n"
            "  apply:\n"
            "    runs-on: ${{ inputs.environment }}\n"
            "    if: github.event_name != 'pull_request' || always()\n"
            "    steps:\n"
            "      - run: echo apply\n"
        )
        guarded_wf = (
            "name: Custom\n"
            "on: [pull_request, workflow_dispatch]\n"
            "jobs:\n"
            "  apply:\n"
            "    runs-on: ${{ inputs.environment }}\n"
            "    if: github.event_name != 'pull_request'\n"
            "    steps:\n"
            "      - run: echo apply\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "deploy.yml").write_text(deploy_clean, encoding="utf-8")
            (wf_dir / "custom.yml").write_text(exposed_wf, encoding="utf-8")
            violations = ADR_GUARD.check_deploy_runner_exposure(root, None)
            self.assertTrue(violations)
            self.assertTrue(all(v.rule_id == "ADR-003-R5" for v in violations))
            self.assertTrue(any("custom.yml" in v.path for v in violations))

            (wf_dir / "custom.yml").write_text(guarded_wf, encoding="utf-8")
            self.assertEqual(ADR_GUARD.check_deploy_runner_exposure(root, None), [])

    def test_check_flags_pr_reachable_arbitrary_custom_or_computed_runner_label(self):
        deploy_clean = (
            "name: Deploy\n"
            "on: [pull_request, push]\n"
            "jobs:\n"
            "  quality:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo ok\n"
        )
        for selector in ("tenant-runner-eu1", "[tenant-runner-eu1]", "${{ matrix.runner }}"):
            exposed_wf = (
                "name: Custom\n"
                "on: [pull_request, workflow_dispatch]\n"
                "jobs:\n"
                "  apply:\n"
                f"    runs-on: {selector}\n"
                "    steps:\n"
                "      - run: echo apply\n"
            )
            with self.subTest(selector=selector), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                wf_dir = root / ".github" / "workflows"
                wf_dir.mkdir(parents=True)
                (wf_dir / "deploy.yml").write_text(deploy_clean, encoding="utf-8")
                (wf_dir / "custom.yml").write_text(exposed_wf, encoding="utf-8")
                violations = ADR_GUARD.check_deploy_runner_exposure(root, None)
                self.assertTrue(violations)
                self.assertTrue(all(v.rule_id == "ADR-003-R5" for v in violations))

    def test_check_fails_closed_on_unparseable_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "deploy.yml").write_text(
                "name: ok\non: [push]\njobs:\n  a:\n    runs-on: ubuntu-latest\n",
                encoding="utf-8",
            )
            (wf_dir / "broken.yml").write_text("this: [is: broken\n", encoding="utf-8")
            violations = ADR_GUARD.check_deploy_runner_exposure(root, None)
            self.assertTrue(violations)
            self.assertTrue(all(v.rule_id == "ADR-003-R5" for v in violations))

    def test_check_fails_closed_when_workflows_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            violations = ADR_GUARD.check_deploy_runner_exposure(Path(tmp), None)
            self.assertTrue(violations)
            self.assertTrue(all(v.rule_id == "ADR-003-R5" for v in violations))

    def test_semantic_eval_beats_substring(self):
        # A guard broadened with `|| always()` still contains the substring but
        # is fail-open; the model catches it where a substring check would not.
        broadened = "github.event_name != 'pull_request' || always()"
        self.assertFalse(ADR_GUARD._dw_job_denied_on_pull_request(broadened))
        guarded = "inputs.apply_changes && github.event_name != 'pull_request'"
        self.assertTrue(ADR_GUARD._dw_job_denied_on_pull_request(guarded))
        # A guard living only in a YAML comment never reaches the `if:` value,
        # so an empty / unguarded expression is reachable (the #935 intent).
        self.assertFalse(ADR_GUARD._dw_job_denied_on_pull_request("inputs.apply_changes"))


class TestSelfHostedClassLabels(unittest.TestCase):
    """ADR-003-R5 exposure recognizes custom self-hosted-class labels (#1546).

    A GCP-native runner registers with ``--no-default-labels`` + a custom label,
    so a job selecting it never carries the literal ``self-hosted`` label. The
    exposure check must still treat such a job as self-hosted-class, or the
    pull_request-reachability gate develops a blind spot when GCP-dev CI is cut
    over to its own runner.
    """

    def test_literal_self_hosted_is_recognized(self):
        self.assertTrue(ADR_GUARD._dw_is_self_hosted({"runs-on": "self-hosted"}))

    def test_custom_gcp_label_is_recognized_as_self_hosted_class(self):
        self.assertTrue(ADR_GUARD._dw_is_self_hosted({"runs-on": "gcp-dev"}))
        self.assertTrue(ADR_GUARD._dw_is_self_hosted({"runs-on": ["gcp-dev"]}))

    def test_dynamic_gcp_tenant_label_is_recognized_as_self_hosted_class(self):
        selector = "${{ inputs.environment }}"
        self.assertTrue(ADR_GUARD._dw_is_self_hosted({"runs-on": selector}))
        self.assertTrue(ADR_GUARD._dw_is_self_hosted({"runs-on": [selector]}))

    def test_github_hosted_label_is_not_self_hosted(self):
        self.assertFalse(ADR_GUARD._dw_is_self_hosted({"runs-on": "ubuntu-latest"}))
        self.assertFalse(ADR_GUARD._dw_is_self_hosted({"runs-on": ["ubuntu-latest"]}))
        self.assertFalse(ADR_GUARD._dw_is_self_hosted({"uses": "./.github/workflows/_quality.yml"}))

    def test_arbitrary_custom_computed_or_group_selector_fails_closed(self):
        for selector in (
            "custom-tenant-runner",
            ["custom-tenant-runner"],
            ["ubuntu-latest", "custom-tenant-runner"],
            "${{ matrix.runner }}",
            ["${{ matrix.runner }}"],
            {"group": "private-runners", "labels": ["ubuntu-latest"]},
            [],
        ):
            with self.subTest(selector=selector):
                self.assertTrue(ADR_GUARD._dw_is_self_hosted({"runs-on": selector}))
        self.assertTrue(ADR_GUARD._dw_is_self_hosted({"steps": [{"run": "echo hi"}]}))


class TestExpressionOperandCoverage(unittest.TestCase):
    """#1874: the evaluator resolves the operands `_quality.yml` conditions use.

    That workflow writes its conditions in the wrapped ``${{ }}`` form, and the
    Sonar scan gate is an exact comparison against ``github.repository`` that
    must stay independent of whether ``vars.SONAR_*`` are set. Without unwrap,
    repository, and ``vars`` support the gate could only be substring-matched -
    the failure mode this whole suite exists to avoid.
    """

    def test_wrapped_expressions_are_unwrapped_before_evaluation(self):
        self.assertTrue(ADR_GUARD._dw_evaluate_if("${{ always() }}"))
        self.assertFalse(ADR_GUARD._dw_evaluate_if("${{ github.event_name == 'pull_request' }}", event_name="push"))

    def test_repository_identity_is_resolvable(self):
        expr = f"github.repository == '{ADR_GUARD._DW_CANONICAL_REPOSITORY}'"
        # The permissive default is the canonical repository, so only the
        # scenario under test flips the outcome.
        self.assertTrue(ADR_GUARD._dw_evaluate_if(expr))
        self.assertFalse(ADR_GUARD._dw_evaluate_if(expr, repository="a-fork/shifter"))

    def test_repository_variables_are_resolvable_and_can_be_unset(self):
        expr = "vars.SONAR_PROJECT_KEY != ''"
        self.assertTrue(ADR_GUARD._dw_evaluate_if(expr))
        self.assertFalse(ADR_GUARD._dw_evaluate_if(expr, vars_set=False))


class TestUpstreamGating(unittest.TestCase):
    """#781: a failed/cancelled upstream must block every deploy job."""

    @classmethod
    def setUpClass(cls):
        cls.deploy = _load("deploy.yml")

    def test_no_tenant_deploy_jobs_remain(self):
        present = ADR_GUARD._dw_jobs(self.deploy, "deploy.yml")
        self.assertNotIn("gcp-dev", present)
        self.assertFalse((REPO_ROOT / ".github/workflows/_gcp-dev.yml").exists())

    def test_failed_or_cancelled_upstream_blocks_every_deploy_job(self):
        for jid, job in ADR_GUARD._dw_jobs(self.deploy, "deploy.yml").items():
            expr = ADR_GUARD._dw_job_if(job)
            upstreams = sorted(ADR_GUARD._dw_result_guarded_upstreams(expr))
            if not upstreams:
                continue
            self.assertTrue(
                ADR_GUARD._dw_job_runs_when_eligible(expr),
                f"deploy.yml job '{jid}' never runs even when eligible; the "
                f"denied-case assertions would be vacuous. if: {expr}",
            )
            for upstream in upstreams:
                for bad in ("failure", "cancelled"):
                    self.assertTrue(
                        ADR_GUARD._dw_job_denied_when_upstream(expr, upstream, bad),
                        f"deploy.yml job '{jid}' still runs when upstream "
                        f"'{upstream}' is '{bad}' - fail-open gating (#781). "
                        f"if: {expr}",
                    )

    def test_negative_fixture_cancelled_form_is_rejected(self):
        # `!= 'cancelled'` is fail-open on `failure`; the model flags it. (#781
        # is already fixed at dev HEAD - commit 801f114d - so this fixture
        # preserves the acceptance criterion's regression intent.)
        buggy_if = (
            "always() && needs.changes.outputs.run_aws == 'true' && "
            "(needs.shifter-engine.result != 'cancelled') && "
            "(needs.quality.result == 'success' || needs.quality.result == 'skipped')"
        )
        self.assertIn("shifter-engine", ADR_GUARD._dw_result_guarded_upstreams(buggy_if))
        self.assertFalse(
            ADR_GUARD._dw_job_denied_when_upstream(buggy_if, "shifter-engine", "failure"),
            "`!= 'cancelled'` must be caught as fail-open on a `failure` result",
        )
        fake_wf = {"jobs": {"shifter_platform": {"if": buggy_if, "needs": ["shifter-engine"]}}}
        self.assertEqual(
            ADR_GUARD._dw_upstream_gating_violations(fake_wf, ["shifter_platform"]),
            [("shifter_platform", "shifter-engine", "failure")],
            "the buggy deploy.yml must be flagged by the model",
        )

    def test_negative_fixture_failure_form_is_rejected(self):
        # `!= 'failure'` blocks `failure` but is fail-open on `cancelled`.
        buggy_if = "always() && (needs.core.result != 'failure')"
        self.assertTrue(ADR_GUARD._dw_job_denied_when_upstream(buggy_if, "core", "failure"))
        self.assertFalse(
            ADR_GUARD._dw_job_denied_when_upstream(buggy_if, "core", "cancelled"),
            "`!= 'failure'` must be caught as fail-open on a `cancelled` result",
        )


class TestManualDeployDispatch(unittest.TestCase):
    """#730, #2573, #2672: deploy.yml runs validation only and never deploys a
    tenant on push, pull_request, merge_group, or workflow_dispatch."""

    @classmethod
    def setUpClass(cls):
        cls.deploy = _load("deploy.yml")

    def test_dispatch_trigger_remains_enabled_and_names_no_tenant_inputs(self):
        self.assertIn("workflow_dispatch", self.deploy["on"])
        dispatch = self.deploy["on"].get("workflow_dispatch") or {}
        inputs = dispatch.get("inputs") if isinstance(dispatch, dict) else {}
        inputs = inputs or {}
        for retired_input in (
            "environment",
            "aws_first_deploy",
            "gcp_require_active_certificate",
            "gcp_reconcile_foundation_image_network",
        ):
            self.assertNotIn(retired_input, inputs)

    def test_dispatch_forces_full_validation_on_quality_job(self):
        quality = ADR_GUARD._dw_get_job(self.deploy, "quality", "deploy.yml")
        quality_if = ADR_GUARD._dw_job_if(quality)
        with_map = quality.get("with") or {}
        no_code_outputs = {
            ("changes", "quality_relevant"): "false",
            ("changes", "portal_image"): "false",
            ("changes", "shifter_platform"): "false",
            ("changes", "stack_smoke"): "false",
        }
        self.assertFalse(
            ADR_GUARD._dw_evaluate_if(
                quality_if,
                event_name="pull_request",
                ref="refs/heads/feature",
                outputs=no_code_outputs,
            )
        )
        self.assertTrue(
            ADR_GUARD._dw_evaluate_if(
                quality_if,
                event_name="workflow_dispatch",
                ref="refs/heads/feature",
                outputs=no_code_outputs,
            )
        )
        self.assertTrue(
            ADR_GUARD._dw_evaluate_if(
                with_map["run_full_matrix"],
                event_name="workflow_dispatch",
                ref="refs/heads/feature",
            )
        )
        self.assertTrue(
            ADR_GUARD._dw_evaluate_if(
                with_map["run_stack_smoke"],
                event_name="workflow_dispatch",
                ref="refs/heads/feature",
                outputs=no_code_outputs,
            )
        )

    def test_image_platform_and_harness_changes_run_the_stack_smoke(self):
        """#913 / #922: each image or harness signal alone selects the built-image smoke on a PR."""
        quality = ADR_GUARD._dw_get_job(self.deploy, "quality", "deploy.yml")
        run_stack_smoke = (quality.get("with") or {})["run_stack_smoke"]
        signals = ("portal_image", "shifter_platform", "stack_smoke")
        quiet = {("changes", signal): "false" for signal in signals}

        def runs(outputs):
            return ADR_GUARD._dw_evaluate_if(
                run_stack_smoke, event_name="pull_request", ref="refs/heads/feature", outputs=outputs
            )

        self.assertFalse(runs(quiet))
        for signal in signals:
            with self.subTest(signal=signal):
                self.assertTrue(runs({**quiet, ("changes", signal): "true"}))

    def test_changes_job_emits_no_tenant_deploy_routing_outputs(self):
        changes = ADR_GUARD._dw_get_job(self.deploy, "changes", "deploy.yml")
        outputs = changes.get("outputs") or {}
        for retired_output in (
            "gcp_environment",
            "gcp_github_environment",
            "gcp_release_scan_github_environment",
            "run_gcp",
            "deploy_gcp",
        ):
            self.assertNotIn(retired_output, outputs)
        step_ids = {step.get("id") for step in changes.get("steps", []) if isinstance(step, dict)}
        self.assertNotIn("env", step_ids)

    def test_deploy_workflow_requests_no_cloud_or_issue_write_scopes(self):
        for jid, job in ADR_GUARD._dw_jobs(self.deploy, "deploy.yml").items():
            perms = job.get("permissions") or {}
            if isinstance(perms, dict):
                self.assertNotEqual(perms.get("id-token"), "write", jid)
                self.assertNotEqual(perms.get("attestations"), "write", jid)
                self.assertNotEqual(perms.get("issues"), "write", jid)
            secrets = job.get("secrets") or {}
            if isinstance(secrets, dict):
                self.assertNotIn("GCP_DEPLOY_SERVICE_ACCOUNT", secrets)
                self.assertNotIn("SHIFTER_CONFIG_GCP_DEV", secrets)


class TestChangeFilterCoverage(unittest.TestCase):
    """#913 / R-A2: change filters route the right paths to the right gates."""

    @classmethod
    def setUpClass(cls):
        cls.filters = ADR_GUARD._dw_parse_paths_filter(_load("deploy.yml"), "changes", "filter")

    def assertPathInFilter(self, path, filter_name):
        self.assertIn(filter_name, self.filters, f"filter '{filter_name}' missing")
        self.assertTrue(
            ADR_GUARD._dw_path_matches_any(path, self.filters[filter_name]),
            f"'{path}' should match filter '{filter_name}'",
        )

    def assertPathNotInFilter(self, path, filter_name):
        self.assertFalse(
            ADR_GUARD._dw_path_matches_any(path, self.filters[filter_name]),
            f"'{path}' should NOT match filter '{filter_name}'",
        )

    def test_app_code_triggers_portal_image(self):
        for path in (
            "shifter/shifter_platform/views.py",
            "shifter/installation/setup.sh",
            "shifter/.dockerignore",
        ):
            self.assertPathInFilter(path, "portal_image")

    def test_portal_app_code_does_not_trigger_terraform_filter(self):
        # #913 deliberately split app-image routing from the Terraform-only
        # `shifter_platform` filter; do not collapse them.
        self.assertPathNotInFilter("shifter/shifter_platform/views.py", "shifter_platform")

    def test_terraform_paths_trigger_their_plan_filters(self):
        self.assertPathInFilter("platform/terraform/modules/portal/rds/main.tf", "shifter_platform")
        self.assertPathInFilter("platform/terraform/modules/ecr/main.tf", "shifter_engine")

    def test_guardrail_scripts_route_to_quality_only(self):
        for path in (
            "scripts/check_tf_iam_ec2_scope/check_tf_iam_ec2_scope.py",
            "scripts/adr_guard/adr_guard.py",
            "docs/adr/index.yaml",
            ".pre-commit-config.yaml",
        ):
            self.assertPathInFilter(path, "quality_only")
            self.assertPathNotInFilter(path, "shifter_platform")

    def test_stack_smoke_harness_changes_trigger_stack_smoke_filter(self):
        for path in ("scripts/stack-smoke/stack_smoke.sh", "scripts/stack-smoke/redact.sed"):
            self.assertPathInFilter(path, "stack_smoke")

    def test_gcp_paths_trigger_gcp_filter(self):
        self.assertPathInFilter("platform/terraform/gcp/main.tf", "gcp")
        self.assertPathInFilter("platform/charts/shifter/templates/web-deployment.yaml", "gcp")
        self.assertPathInFilter("scripts/bootstrap/gcp_deploy.py", "gcp")
        self.assertPathInFilter("scripts/smoke-test-gcp.sh", "gcp")


class TestScenarioVerificationQualityRouting(unittest.TestCase):
    """#1293: neutral verification uses platform CI, not a scenario adapter job."""

    @classmethod
    def setUpClass(cls):
        cls.quality = _load("_quality.yml")
        cls.jobs = ADR_GUARD._dw_jobs(cls.quality, "_quality.yml")
        filter_path = REPO_ROOT / ".github" / "quality-path-filters.yaml"
        raw = yaml.safe_load(filter_path.read_text(encoding="utf-8"))
        # #1530 evolved this file from a flat category->globs map into a
        # versioned quality-ownership contract. Derive the category->paths map
        # these routing assertions expect from the quality_units.
        cls.filters = {unit["id"]: unit["paths"] for unit in raw["quality_units"]}

    def test_shared_framework_path_uses_normal_platform_quality_jobs(self):
        framework_path = "shifter/shifter_adapter_sdk/verification/__init__.py"
        self.assertTrue(ADR_GUARD._dw_path_matches_any(framework_path, self.filters["shifter_platform"]))
        for job_id in (
            "shifter-platform-lint",
            "shifter-platform-sast",
            "shifter-platform-tests",
        ):
            self.assertIn(job_id, self.jobs)
            self.assertIn(
                "needs.paths.outputs.shifter_platform",
                ADR_GUARD._dw_job_if(self.jobs[job_id]),
                f"{job_id} must remain on normal shifter-platform routing",
            )

    def test_quality_jobs_do_not_execute_pack_owned_scenario_tests(self):
        for job in self.jobs.values():
            run_steps = "\n".join(str(step.get("run", "")) for step in job.get("steps", []))
            self.assertNotIn("find shifter/environment-packs/", run_steps)
            self.assertNotIn("compileall -q shifter/environment-packs/", run_steps)

    def test_adapter_specific_quality_route_is_removed(self):
        self.assertNotIn("scenario_smoketest", self.filters)
        path_outputs = self.jobs["paths"].get("outputs", {})
        self.assertNotIn("scenario_smoketest", path_outputs)
        self.assertNotIn("scenario-smoketest-tests", self.jobs)


class TestQualityWorkflowIdentity(unittest.TestCase):
    """#922: Quality runs pull-request code, so no job may request a cloud identity."""

    def test_quality_workflow_grants_no_oidc_token(self):
        quality = _load("_quality.yml")
        self.assertFalse(ADR_GUARD._dw_permissions_grant_id_token(quality.get("permissions")))
        for job_id, job in ADR_GUARD._dw_jobs(quality, "_quality.yml").items():
            with self.subTest(job=job_id):
                self.assertFalse(ADR_GUARD._dw_permissions_grant_id_token(job.get("permissions")))


def _named_step(job: dict, name: str) -> dict:
    steps = [step for step in ADR_GUARD._dw_job_steps(job) if isinstance(step, dict) and step.get("name") == name]
    if len(steps) != 1:
        raise AssertionError(f"expected one step named {name!r}, found {len(steps)}")
    return steps[0]


def _assert_unconditional_harness_step(test: unittest.TestCase, job: dict, step: dict, command: str) -> None:
    """The step runs the OpenFGA harness command, always, and its failure fails the job."""
    test.assertFalse(ADR_GUARD._dw_truthy(job.get("continue-on-error")))
    test.assertEqual(step.get("run"), command)
    test.assertEqual(step.get("working-directory"), "shifter/shifter_platform")
    test.assertNotIn("if", step)
    test.assertFalse(ADR_GUARD._dw_truthy(step.get("continue-on-error")))


def _step_commands(step: dict) -> list[list[str]]:
    """Return each command line of a step script as words, with continuations joined."""
    script = str(step.get("run", "")).replace("\\\n", " ")
    return [words for line in script.splitlines() if (words := shlex.split(line, comments=True))]


def _shell_control(step: dict) -> list[str]:
    """Return the shell operators and expansions in a step that can change which commands run."""
    lexer = shlex.shlex(str(step.get("run", "")).replace("\\\n", " "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return [token for token in lexer if set(token) <= set("();<>|&") or "$(" in token or "`" in token]


class TestSmokeInvocations(unittest.TestCase):
    """The selected jobs run their harness, and its failure fails the job (#2877 review cycle 4)."""

    @classmethod
    def setUpClass(cls):
        cls.jobs = ADR_GUARD._dw_jobs(_load("_quality.yml"), "_quality.yml")

    def _assert_runs(self, job_id: str, matches) -> list[str]:
        """Assert that one unconditional step of the job runs a matching command; return it."""
        job = self.jobs[job_id]
        self.assertFalse(ADR_GUARD._dw_truthy(job.get("continue-on-error")))
        found = [
            (step, words)
            for step in ADR_GUARD._dw_job_steps(job)
            if isinstance(step, dict)
            for words in _step_commands(step)
            if matches(words)
        ]
        self.assertEqual(len(found), 1, f"{job_id} must run the command in one step")
        step, words = found[0]
        self.assertNotIn("if", step)
        self.assertNotIn("shell", step)
        self.assertFalse(ADR_GUARD._dw_truthy(step.get("continue-on-error")))
        self.assertEqual(_step_commands(step), [words], f"{job_id}: the step must run only the check")
        self.assertEqual(_shell_control(step), [], f"{job_id}: the step must not use shell control flow")
        return words

    def test_unreachable_or_ignored_commands_fail(self):
        """A false branch, an early exit, or an ignored status skips the check (#2877 review cycle 5)."""
        harness = "bash scripts/stack-smoke/stack_smoke.sh"
        original = self.jobs
        for script in (
            f"if false; then {harness}; fi",
            f"exit 0\n{harness}",
            f"true || {harness}",
            f"{harness} || true",
            f"set +e\n{harness}",
            f"{harness} &",
            f"echo $({harness})",
            f"{harness}\nexit 0",
        ):
            with self.subTest(script=script):
                jobs = copy.deepcopy(original)
                steps = ADR_GUARD._dw_job_steps(jobs["stack-smoke"])
                step = next(step for step in steps if str(step.get("run", "")).strip() == harness)
                step["run"] = script
                self.jobs = jobs
                try:
                    with self.assertRaises(AssertionError):
                        self.test_stack_smoke_job_runs_the_harness()
                finally:
                    self.jobs = original

    def test_stack_smoke_job_runs_the_harness(self):
        self._assert_runs("stack-smoke", lambda words: words == ["bash", "scripts/stack-smoke/stack_smoke.sh"])

    def test_deployer_image_job_checks_the_installed_distributions(self):
        probe = ["/check/runtime_dependencies.py", "--requirements", "/check/requirements.txt", "--profile", "deployer"]
        words = self._assert_runs(
            "gcp-deployer-image", lambda words: words[:2] == ["docker", "run"] and words[-5:] == probe
        )
        self.assertEqual(words[words.index("--entrypoint") + 1], "/opt/bigrae/venv/bin/python")
        self.assertEqual(words[-6], "bigrae-deployer:ci")

    def test_admission_job_runs_the_rendered_policy_cases(self):
        self._assert_runs(
            "admission-apiserver",
            lambda words: words[:4] == ["uv", "run", "pytest", "tests/platform/test_gcp_job_launcher_manifests.py"],
        )

    def test_container_job_runs_the_compose_contract(self):
        self._assert_runs(
            "container-images-lint-security",
            lambda words: (
                words == ["python3", "-m", "unittest", "discover", "-s", "scripts/compose-checks", "-p", "test_*.py"]
            ),
        )


class TestOpenFgaGates(unittest.TestCase):
    """The released OpenFGA conformance and browser gates run their harness (#2877).

    tests/test_openfga_integration_harness.py (shifter_platform) proves that
    the harness makes missing configuration fail and selects the conformance tests.
    """

    @classmethod
    def setUpClass(cls):
        cls.quality = _load("_quality.yml")
        cls.deploy = _load("deploy.yml")

    def test_conformance_runs_for_every_platform_change(self):
        jobs = ADR_GUARD._dw_jobs(self.quality, "_quality.yml")
        job = jobs["shifter-platform-openfga"]
        self.assertEqual(job.get("if"), jobs["shifter-platform-tests"].get("if"))
        step = _named_step(job, "Run released OpenFGA conformance")
        command = "./scripts/run_openfga_integration.sh --cov --cov-report=xml:coverage-openfga.xml --cov-fail-under=0"
        _assert_unconditional_harness_step(self, job, step, command)

    def test_conformance_coverage_reaches_sonar(self):
        jobs = ADR_GUARD._dw_jobs(self.quality, "_quality.yml")
        upload = _named_step(jobs["shifter-platform-openfga"], "Upload OpenFGA and native SQL coverage")
        self.assertEqual(upload["with"]["if-no-files-found"], "error")
        sonar = jobs["sonarcloud"]
        self.assertIn("shifter-platform-openfga", sonar["needs"])
        download = _named_step(sonar, "Download OpenFGA and native SQL coverage")
        self.assertEqual(download["with"]["name"], upload["with"]["name"])
        self.assertEqual(download["with"]["path"], "shifter/shifter_platform")
        properties = dict(
            line.split("=", 1)
            for line in (REPO_ROOT / "sonar-project.properties").read_text(encoding="utf-8").splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        )
        reports = properties["sonar.python.coverage.reportPaths"].split(",")
        self.assertIn("shifter/shifter_platform/coverage-openfga.xml", reports)

    def test_browser_gates_run_with_the_released_policy_server(self):
        gates = (
            (self.quality, "_quality.yml", "shifter-platform-e2e", "Authenticated E2E (Playwright)", "test:e2e"),
            (self.deploy, "deploy.yml", "accessibility", "Browser accessibility scans (axe)", "test:e2e:a11y"),
        )
        for workflow, filename, job_id, step_name, script in gates:
            with self.subTest(job=job_id):
                job = ADR_GUARD._dw_jobs(workflow, filename)[job_id]
                command = f"./scripts/run_openfga_integration.sh --browser npm run {script}"
                _assert_unconditional_harness_step(self, job, _named_step(job, step_name), command)


class TestTflintPluginAuthentication(unittest.TestCase):
    """#1850: TFLint plugin downloads use the job-scoped GitHub token."""

    def test_tflint_init_avoids_unauthenticated_api_rate_limit(self):
        quality = _load("_quality.yml")
        jobs = ADR_GUARD._dw_jobs(quality, "_quality.yml")
        terraform_lint = jobs["terraform-lint"]
        init_step = next(step for step in terraform_lint.get("steps", []) if step.get("name") == "Init TFLint")
        self.assertEqual(
            init_step.get("env", {}).get("GITHUB_TOKEN"),
            "${{ github.token }}",
        )


class TestSonarScannerIdentity(unittest.TestCase):
    """#1874 / ADR-003-R7: Sonar project identity is repository configuration.

    The project key and organization come from non-secret repository variables
    instead of the committed properties file, and the scan attempt is gated on
    the canonical repository rather than on those variables being set. The
    gating half is the security-relevant one: `if: vars.SONAR_PROJECT_KEY != ''`
    would make a renamed or deleted variable delete the SonarCloud quality gate
    from `PR Gate` with a green check and no failure anywhere. Evaluating the
    condition (rather than matching its text) is what proves a presence guard
    has not crept back in.
    """

    CANONICAL_REPOSITORY = ADR_GUARD._DW_CANONICAL_REPOSITORY
    IDENTITY_PROPERTIES = (
        "sonar.projectKey",
        "sonar.organization",
        "sonar.projectName",
    )
    # Shared analysis configuration that must stay committed - the guard against
    # over-deleting while removing identity.
    SHARED_PROPERTIES = (
        "sonar.projectVersion",
        "sonar.sources",
        "sonar.tests",
        "sonar.exclusions",
        "sonar.security.exclusions",
        "sonar.coverage.exclusions",
        "sonar.python.coverage.reportPaths",
        "sonar.javascript.lcov.reportPaths",
        "sonar.sourceEncoding",
        "sonar.issue.ignore.multicriteria",
        "sonar.html.fileHeader",
    )

    @classmethod
    def setUpClass(cls):
        jobs = ADR_GUARD._dw_jobs(_load("_quality.yml"), "_quality.yml")
        cls.scan_step = next(
            step for step in ADR_GUARD._dw_job_steps(jobs["sonarcloud"]) if step.get("name") == "SonarQube Cloud scan"
        )
        cls.scan_if = cls.scan_step.get("if", "")
        cls.args = str(cls.scan_step.get("with", {}).get("args", ""))
        cls.property_keys = {
            line.split("=", 1)[0].strip()
            for line in (REPO_ROOT / "sonar-project.properties").read_text(encoding="utf-8").splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        }

    def test_identity_properties_are_not_committed(self):
        for prop in self.IDENTITY_PROPERTIES:
            self.assertNotIn(
                prop,
                self.property_keys,
                f"{prop} must not travel with the source (ADR-003-R7)",
            )

    def test_shared_analysis_configuration_stays_committed(self):
        for prop in self.SHARED_PROPERTIES:
            self.assertIn(
                prop,
                self.property_keys,
                f"{prop} is shared analysis configuration and belongs in the repo",
            )

    def test_scan_reads_identity_from_repository_variables(self):
        self.assertIn("-Dsonar.projectKey=${{ vars.SONAR_PROJECT_KEY }}", self.args)
        self.assertIn("-Dsonar.organization=${{ vars.SONAR_ORGANIZATION }}", self.args)

    def test_canonical_repository_always_attempts_the_scan(self):
        self.assertTrue(
            ADR_GUARD._dw_evaluate_if(self.scan_if, repository=self.CANONICAL_REPOSITORY),
            "the canonical repository must always attempt the Sonar scan",
        )

    def test_rename_keeps_the_scan(self):
        # The gate compares immutable IDs (ADR-069), so a renamed upstream still scans.
        self.assertTrue(ADR_GUARD._dw_evaluate_if(self.scan_if, repository="example-org/renamed-repo"))

    def test_gate_names_no_repository(self):
        self.assertNotIn("github.repository ==", self.scan_if)

    def test_recreated_canonical_slug_is_not_trusted(self):
        self.assertFalse(
            ADR_GUARD._dw_evaluate_if(self.scan_if, repository=self.CANONICAL_REPOSITORY, repository_id="999")
        )

    def test_renamed_slug_under_wrong_owner_is_not_trusted(self):
        self.assertFalse(
            ADR_GUARD._dw_evaluate_if(self.scan_if, repository=self.CANONICAL_REPOSITORY, repository_owner_id="999")
        )

    def test_unset_variables_do_not_skip_the_scan(self):
        # The regression this test exists for: a presence guard makes the
        # scanner no-op and the quality gate vanish silently. With the identity
        # gate the scanner receives an empty key and fails loudly instead.
        self.assertTrue(
            ADR_GUARD._dw_evaluate_if(
                self.scan_if,
                repository=self.CANONICAL_REPOSITORY,
                vars_set=False,
            ),
            "the scan must not be gated on SONAR_PROJECT_KEY / SONAR_ORGANIZATION "
            "being set - an unset variable has to fail the scanner, not skip it",
        )

    def test_other_repositories_skip_the_scan(self):
        self.assertFalse(
            ADR_GUARD._dw_evaluate_if(
                self.scan_if,
                repository="example-org/example-repo",
                repository_id="123456789",
                repository_owner_id="12345678",
            ),
            "SonarCloud is this project's tooling choice, not a dependency "
            "imposed on anyone who cloned the repo — their runs must skip it",
        )

    def test_fork_origin_pull_requests_skip_the_scan(self):
        # A fork PR runs in the base repository's context, so the identity test
        # passes, but GitHub withholds secrets from it. Without this the scan
        # fails on an empty SONAR_TOKEN and an outside contributor gets a red
        # check they cannot fix.
        self.assertFalse(
            ADR_GUARD._dw_evaluate_if(
                self.scan_if,
                repository=self.CANONICAL_REPOSITORY,
                event_name="pull_request",
                fork_pr=True,
            ),
            "a fork-origin pull request must skip the scan, not fail on a secret it can never be given",
        )

    def test_same_repository_pull_requests_still_scan(self):
        self.assertTrue(
            ADR_GUARD._dw_evaluate_if(
                self.scan_if,
                repository=self.CANONICAL_REPOSITORY,
                event_name="pull_request",
                fork_pr=False,
            ),
            "a branch PR inside the canonical repository must still be analyzed",
        )

    def test_token_stays_out_of_scanner_argv(self):
        self.assertEqual(
            self.scan_step.get("env", {}).get("SONAR_TOKEN"),
            "${{ secrets.SONAR_TOKEN }}",
        )
        self.assertNotIn(
            "SONAR_TOKEN",
            self.args,
            "the analysis token must never reach the scanner's argv",
        )

    def test_every_analysis_waits_for_the_quality_gate(self):
        self.assertIn("-Dsonar.qualitygate.wait=true", self.args)
        self.assertNotIn(
            "github.event_name == 'pull_request'",
            self.args,
            "push and manually dispatched release analysis must wait for the quality-gate verdict too (#2084)",
        )

    def test_manual_deploy_analysis_uses_selected_branch(self):
        self.assertIn(
            "${{ github.event_name == 'workflow_dispatch' && "
            "format('-Dsonar.branch.name={0}', github.ref_name) || '' }}",
            self.args,
        )
        self.assertNotIn("sonar.branch.name", self.property_keys)


class TestGcpReleaseSecurityClosure(unittest.TestCase):
    """#2084: release security checks fail closed and preserve exact evidence."""

    def assert_hcl_assignment(self, text, name, value):
        """Compare exact assignment values without depending on terraform fmt spacing."""
        pattern = rf"(?m)^\s*{re.escape(name)}\s*=\s*{re.escape(value)}\s*(?:#.*)?$"
        self.assertTrue(re.search(pattern, text), f"Expected HCL assignment {name} = {value}")

    def test_codeql_analysis_is_not_advisory(self):
        workflow = _load("codeql-analysis.yml")
        jobs = ADR_GUARD._dw_jobs(workflow, "codeql-analysis.yml")
        analyze = jobs["analyze"]
        step = next(item for item in ADR_GUARD._dw_job_steps(analyze) if item.get("name") == "Perform CodeQL Analysis")
        self.assertNotIn("continue-on-error", step)

    def test_osv_scans_every_owned_lockfile_and_fails_on_findings(self):
        workflow = _load("_quality.yml")
        jobs = ADR_GUARD._dw_jobs(workflow, "_quality.yml")
        job = jobs["security-osv-advisory"]
        run = "\n".join(str(step.get("run", "")) for step in job["steps"])
        self.assertIn("find . -name package-lock.json", run)
        self.assertIn("find . -name uv.lock", run)
        self.assertNotIn("|| true", run)

    def test_trivy_config_scan_blocks_on_every_root(self):
        """#2566: every root runs, any finding fails the job, and SARIF survives failure."""
        jobs = ADR_GUARD._dw_jobs(_load("_quality.yml"), "_quality.yml")
        self.assertNotIn("security-trivy-advisory", jobs)
        job = jobs["security-trivy-config"]
        self.assertNotIn("continue-on-error", job)
        steps = ADR_GUARD._dw_job_steps(job)
        run = "\n".join(str(step.get("run", "")) for step in steps)
        for root in ("shifter/engine", "shifter/shifter_platform", "shifter/packer", "platform/terraform"):
            self.assertIn(root, run)
        self.assertIn("--exit-code 1", run)
        self.assertNotIn("--exit-code 0", run)
        self.assertNotIn("|| true", run)
        self.assertIn("scan_status=1", run)
        self.assertIn('exit "${scan_status}"', run)
        self.assertIn("--ignorefile .trivyignore-config.yaml", run)
        self.assertIn('--checks-bundle-repository "${TRIVY_CHECKS_BUNDLE}"', run)
        bundles = [str(step.get("env", {}).get("TRIVY_CHECKS_BUNDLE", "")) for step in steps]
        self.assertTrue(any(re.fullmatch(r"\S+@sha256:[0-9a-f]{64}", b) for b in bundles), bundles)
        upload = next(step for step in steps if "upload-artifact" in str(step.get("uses", "")))
        self.assertEqual(upload.get("if"), "always()")

    def test_dependabot_owns_every_python_package_root(self):
        config = yaml.safe_load((REPO_ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
        configured = {
            update["directory"].lstrip("/") or "."
            for update in config["updates"]
            if update["package-ecosystem"] in {"uv", "pip"}
        }
        # Tracked package roots only: ignored local tool installs are not repository roots.
        tracked = subprocess.run(
            ["git", "ls-files", "-z", "--", "pyproject.toml", "*/pyproject.toml"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split("\0")
        discovered = {Path(path).parent.as_posix() for path in tracked if path}
        # The root uv workspace (#3061) owns its members: one `/` entry covers them.
        root = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        members = set(root["tool"]["uv"]["workspace"]["members"])
        self.assertTrue(members <= discovered, members - discovered)
        self.assertEqual(configured, discovered - members)

    def test_gcp_deploy_scans_each_exact_oci_digest(self):
        """#2084, #2571: the deploy command scans every exact digest before rollout."""
        deploy_source = (REPO_ROOT / "scripts/bootstrap/gcp_deploy.py").read_text(encoding="utf-8")
        self.assertIn("run_release_scan(", deploy_source)
        self.assertIn('identities.env("release_scan")', deploy_source)
        scanner_source = (REPO_ROOT / "scripts/bootstrap/gcp_release_scan.py").read_text(encoding="utf-8")
        self.assertIn('SEVERITIES = "HIGH,CRITICAL"', scanner_source)
        self.assertRegex(scanner_source, r'"--exit-code",\s*"1",')
        self.assertIn('"--ignore-unfixed"', scanner_source)

    def test_raw_release_evidence_is_not_uploaded_as_an_actions_artifact(self):
        for workflow_name in (
            "release-gcp.yml",
            "packer-gcp.yml",
            "packer-gcp-validate.yml",
        ):
            workflow = _load(workflow_name)
            jobs = ADR_GUARD._dw_jobs(workflow, workflow_name)
            upload_paths = [
                str(step.get("with", {}).get("path", ""))
                for job in jobs.values()
                for step in ADR_GUARD._dw_job_steps(job)
                if "actions/upload-artifact@" in str(step.get("uses", ""))
            ]
            joined = "\n".join(upload_paths)
            self.assertNotIn("gce-build-evidence.json", joined)
            self.assertNotIn("guest-sbom.spdx.json", joined)
            self.assertNotIn("running-image-ids.json", joined)
            self.assertNotIn("portal-trivy.json", joined)
        identity = (REPO_ROOT / "platform/terraform/gcp/modules/cicd-oidc-identity/main.tf").read_text()
        self.assertIn('resource "google_storage_bucket" "release_evidence"', identity)
        self.assert_hcl_assignment(identity, "role", '"roles/storage.objectCreator"')
        self.assert_hcl_assignment(identity, "role", '"roles/storage.objectViewer"')
        self.assert_hcl_assignment(identity, "public_access_prevention", '"enforced"')
        self.assert_hcl_assignment(identity, "uniform_bucket_level_access", "true")
        self.assert_hcl_assignment(identity, "retention_period", '"7776000"')
        self.assert_hcl_assignment(identity, "is_locked", "true")

    def test_gcp_guest_build_and_sbom_evidence_cross_trust_boundaries(self):
        build = (REPO_ROOT / ".github/workflows/packer-gcp.yml").read_text(encoding="utf-8")
        validate = (REPO_ROOT / ".github/workflows/packer-gcp-validate.yml").read_text(encoding="utf-8")
        verifier = (REPO_ROOT / "shifter/packer/gcp/scripts/validate/verify-build-evidence.sh").read_text(
            encoding="utf-8"
        )
        scanner = (REPO_ROOT / "shifter/packer/gcp/scripts/validate/scan-attached-disk.sh").read_text(encoding="utf-8")

        self.assertIn("PKR_VAR_source_revision=${GITHUB_SHA}", build)
        self.assertIn("Store immutable build-source evidence", build)
        self.assertIn("packer-builds/${BUILT_IMAGE_ID}/build-evidence.json", build)
        self.assertIn("packer-builds/${CANDIDATE_IMAGE_ID}/build-evidence.json", validate)
        self.assertIn('EXPECTED_SOURCE_REVISION="${GITHUB_SHA}"', validate)
        self.assertIn(".source_revision", verifier)
        self.assertIn("SYFT_ARCHIVE_SHA256", validate)
        self.assertNotIn("checksums.txt", validate)
        self.assertIn("--mode=ro", validate)
        self.assertIn("external-read-only-disk", validate)
        self.assertIn('blockdev --getro "${device}"', scanner)
        self.assertIn("ro,nosuid,nodev,noexec", scanner)
        self.assertNotIn("validator@${VALIDATION_VM}:/tmp/syft", validate)

    def test_gcp_base_image_publish_uses_gce_native_contract_and_protected_ref_gate(self):
        """#2309: GHCR base images are digest-pinned GCE-native disk tarballs (kali/ubuntu/dc)."""
        build = (REPO_ROOT / ".github/workflows/packer-gcp.yml").read_text(encoding="utf-8")

        self.assertIn("packages: write", build)
        self.assertIn("Push the guest image to the release registry", build)
        self.assertNotIn("publish_target", build)
        # The reusable DC base is the pre-promoted dc-prebaked image (the generic
        # sysprepped 'dc' needs runtime promotion, which is disabled), published
        # under the 'dc' role.
        self.assertIn('dc-prebaked) ROLE="dc" ;;', build)
        self.assertIn("oras-project/setup-oras@", build)
        self.assertIn("application/vnd.shifter.gce-image.tar.gz", build)
        self.assertIn("application/vnd.shifter.gce-image.v1", build)
        # ORAS rejects absolute file paths: the disk is pushed by relative name.
        self.assertIn('cd "${DISK_DIR}"', build)
        self.assertIn('"${DISK_FILE}:application/vnd.shifter.gce-image.tar.gz"', build)
        self.assertIn("ghcr.io/${GITHUB_REPOSITORY,,}/gce-${ROLE}", build)
        self.assertIn("${PACKAGE}@${DIGEST}", build)
        # Provenance annotations bind the artifact to its protected build.
        self.assertIn("org.opencontainers.image.revision=${GITHUB_SHA}", build)
        # F2: the export object is keyed on BUILT_IMAGE_ID (exported to GITHUB_ENV),
        # not the build-step-local IMAGE_ID which would expand empty here. The role
        # names the object (dc-prebaked maps to the 'dc' role).
        self.assertIn("${ROLE}-${BUILT_IMAGE_ID}.tar.gz", build)
        self.assertNotIn("${IMAGE_TYPE}-${IMAGE_ID}.tar.gz", build)
        self.assertIn('"${VALIDATED_IMAGE_ID}" != "${BUILT_IMAGE_ID}"', build)
        # The retired GDC VM Runtime qcow2 publish contract is gone.
        self.assertNotIn("application/vnd.shifter.vm-disk", build)
        self.assertNotIn("shifter-vm-${IMAGE_TYPE}", build)
        self.assertNotIn("GDC_${IMAGE_TYPE^^}_IMAGE_URL", build)

    def test_release_evidence_iam_is_purpose_and_prefix_scoped(self):
        identity = (REPO_ROOT / "platform/terraform/gcp/modules/cicd-oidc-identity/main.tf").read_text(encoding="utf-8")
        expected_resources = {
            "packer_build_evidence_writer": ("objectCreator", "packer-builds"),
            "validate_build_evidence_reader": ("objectViewer", "packer-builds"),
            "validate_evidence_writer": ("objectCreator", "packer-validation"),
            "release_scan_evidence_writer": ("objectCreator", "release-scans"),
            "deploy_evidence_writer": ("objectCreator", "deployments"),
        }
        for resource_name, (role, prefix) in expected_resources.items():
            marker = f'resource "google_storage_bucket_iam_member" "{resource_name}"'
            start = identity.index(marker)
            end = identity.find('\nresource "google_storage_bucket_iam_member"', start + 1)
            block = identity[start : end if end != -1 else None]
            self.assert_hcl_assignment(block, "role", f'"roles/storage.{role}"')
            self.assertIn(f"/objects/{prefix}/", block)
            self.assertIn("resource.name.startsWith", block)

    def test_platform_lifecycle_roles_cannot_mutate_release_images_or_evidence(self):
        identity_dir = REPO_ROOT / "platform/terraform/gcp/modules/cicd-oidc-identity"
        variables = (identity_dir / "variables.tf").read_text(encoding="utf-8")
        identity = (identity_dir / "main.tf").read_text(encoding="utf-8")
        for marker in ('variable "deploy_roles"', 'variable "destroy_roles"'):
            start = variables.index(marker)
            end = variables.index("\n}", start) + 2
            block = variables[start:end]
            self.assertNotIn('"roles/compute.admin"', block)
            self.assertNotIn('"roles/compute.instanceAdmin.v1"', block)
            self.assertNotIn('"roles/storage.admin"', block)
            self.assertIn('"roles/compute.networkAdmin"', block)
            self.assertIn('"roles/compute.securityAdmin"', block)
        self.assertIn("platform_storage_bucket_names", identity)
        self.assertIn("platform_storage_condition", identity)
        self.assertIn('resource "google_project_iam_custom_role" "deploy_storage"', identity)
        self.assertIn('resource "google_project_iam_custom_role" "destroy_storage"', identity)
        self.assertIn('resource "google_storage_bucket_iam_member" "deploy_bucket_iam_admin"', identity)
        self.assertIn('resource "google_storage_bucket_iam_member" "destroy_bucket_iam_admin"', identity)
        self.assert_hcl_assignment(identity, "role", '"roles/storage.legacyBucketOwner"')
        self.assertIn("platform_external_bucket_names", identity)
        # The OpenVPN pool's VM permissions (#2480) never reach images and are
        # conditioned to the pool's own instance, disk and template names.
        for marker in ('variable "deploy_vpn_pool_permissions"', 'variable "destroy_vpn_pool_permissions"'):
            start = variables.index(marker)
            block = variables[start : variables.index("\n}", start)]
            self.assertNotIn("compute.images.", block)
            self.assertNotIn("compute.snapshots.", block)
        for name in ("deploy_vpn_pool", "destroy_vpn_pool"):
            start = identity.index(f'resource "google_project_iam_member" "{name}"')
            block = identity[start : identity.index("\n}\n", start)]
            self.assert_hcl_assignment(block, "expression", "local.vpn_pool_condition")
        self.assertIn("resource.name.extract('/instances/{name}').startsWith", identity)
        condition_start = identity.index("platform_storage_bucket_names")
        condition_end = identity.index("\n}", condition_start)
        self.assertNotIn("release-evidence", identity[condition_start:condition_end])

    def test_gcp_deploy_records_running_workload_image_ids(self):
        """#2084, #2571, #2698: the deploy command records the running image of every workload."""
        rollout = (REPO_ROOT / "scripts/bootstrap/gcp_rollout.py").read_text(encoding="utf-8")
        stages = (REPO_ROOT / "scripts/bootstrap/gcp_deploy_stages.py").read_text(encoding="utf-8")
        verifier = (REPO_ROOT / "scripts/gcp/verify_running_image_ids.py").read_text(encoding="utf-8")
        self.assertIn("record_running_images(", stages)
        self.assertIn('"verify_running_image_ids"', rollout)
        # portal, guacd and guacamole-client always; the OpenFGA policy servers when pinned (#2698).
        self.assertEqual(rollout.count('"--expected-image"'), 4)
        self.assertIn('*(["--expected-image", f"openfga={pins.policy}"] if pins.policy else [])', rollout)
        self.assertIn('"--list-deployments"', rollout)
        self.assertIn('"running-pods.json"', rollout)
        self.assertIn("_RELEASE_CONTAINERS", verifier)
        self.assertIn("_RELEASE_DEPLOYMENTS", verifier)
        self.assertIn('"initContainers"', verifier)
        self.assertIn("initContainerStatuses", verifier)
        self.assertIn('"containerStatuses",', verifier)
        self.assertIn('"ephemeralContainers"', verifier)
        self.assertIn("ephemeralContainerStatuses", verifier)
        self.assertIn('container.get("imageID", "")', verifier)
        self.assertIn("declared_image != exact_reference", verifier)
        self.assertIn("runtime_image != exact_reference", verifier)
        self.assertIn("unexpected Shifter workload component", verifier)
        self.assertIn("_require_closed_names", verifier)
        self.assertIn("unexpected {kind} containers", verifier)

    def test_gcp_deploy_waits_for_superseded_pods_before_image_evidence(self):
        """The rollout waits for terminating pods before it records the running images."""
        rollout = (REPO_ROOT / "scripts/bootstrap/gcp_rollout.py").read_text(encoding="utf-8")
        stages = (REPO_ROOT / "scripts/bootstrap/gcp_deploy_stages.py").read_text(encoding="utf-8")
        self.assertIn('get("deletionTimestamp")', rollout)
        self.assertLess(stages.index("wait_for_rollouts("), stages.index("record_running_images("))

    def test_gcp_guest_publication_needs_the_validation_of_the_same_run(self):
        """#2668: publication replaces promotion and needs the exact validated candidate."""
        validate = (REPO_ROOT / ".github/workflows/packer-gcp-validate.yml").read_text(encoding="utf-8")
        build = _load("packer-gcp.yml")
        self.assertIn("candidate_binding_sha256", validate)
        self.assertIn("steps.upload_verdict.outputs.artifact-id", validate)
        self.assertIn("validated-verdict-id", validate)
        jobs = ADR_GUARD._dw_jobs(build, "packer-gcp.yml")
        self.assertEqual(jobs["publish"]["needs"], ["build", "validate"])
        self.assertEqual(jobs["validate"]["uses"], "./.github/workflows/packer-gcp-validate.yml")
        # Only the validation secret names, each from the secret of the same name (#2736).
        self.assertEqual(
            jobs["validate"]["secrets"],
            {
                name: f"${{{{ secrets.{name} }}}}"
                for name in ("GCP_WORKLOAD_IDENTITY_PROVIDER", "GCP_PACKER_VALIDATE_SERVICE_ACCOUNT", "GCP_PROJECT_ID")
            },
        )
        self.assertFalse((REPO_ROOT / ".github/workflows/packer-gcp-promote.yml").exists())

    def test_gcp_deploy_keeps_sensitive_tfvars_out_of_the_checkout(self):
        """#2084, #2571: secret-bearing deploy inputs stay private and outside the checkout."""
        inputs_mod = (REPO_ROOT / "scripts/bootstrap/gcp_inputs.py").read_text(encoding="utf-8")
        self.assertIn("0o600", inputs_mod)
        self.assertIn("0o700", inputs_mod)
        terraform = (REPO_ROOT / "scripts/bootstrap/gcp_terraform.py").read_text(encoding="utf-8")
        self.assertIn("private_workdir", terraform)
        self.assertIn("-var-file=", terraform)

    def test_gcp_bootstrap_secrets_never_reach_process_argv(self):
        """The operator password reaches the command by variable name; Secrets go through stdin."""
        cli = (REPO_ROOT / "scripts/bootstrap/gcp_cli.py").read_text(encoding="utf-8")
        self.assertIn("--operator-password-env", cli)
        control_plane = (REPO_ROOT / "scripts/bootstrap/gcp_control_plane.py").read_text(encoding="utf-8")
        self.assertNotIn("--from-literal", control_plane)
        start = control_plane.index("def sync_gcp_guacamole_runtime_secret")
        sync = control_plane[start : control_plane.index("\ndef ", start + 1)]
        self.assertIn('["kubectl", "apply", "-f", "-"]', sync)

    def test_gcp_checkov_decisions_are_resource_scoped(self):
        config = (REPO_ROOT / "platform/terraform/.checkov.yaml").read_text(encoding="utf-8")
        self.assertNotIn("- CKV_GCP_", config)
        self.assertNotIn("- CKV2_GCP_", config)

        gcp_root = REPO_ROOT / "platform/terraform/gcp/modules/portal"
        sources = "\n".join(path.read_text(encoding="utf-8") for path in sorted(gcp_root.rglob("*.tf")))
        for finding in (
            "CKV_GCP_6",
            "CKV_GCP_12",
            "CKV_GCP_21",
            "CKV_GCP_62",
            "CKV_GCP_65",
            "CKV_GCP_79",
            "CKV_GCP_107",
            "CKV_GCP_109",
            "CKV_GCP_111",
            "CKV_GCP_124",
            "CKV2_GCP_10",
        ):
            self.assertIn(f"checkov:skip={finding}", sources)

        # #3047: both Pub/Sub topics use the customer-managed messaging key.
        self.assertNotIn("checkov:skip=CKV_GCP_83", sources)
        messaging = (gcp_root / "messaging/main.tf").read_text(encoding="utf-8")
        self.assertEqual(messaging.count("kms_key_name = google_kms_crypto_key.messaging.id"), 2)

        self.assertIn("group:cloud-storage-analytics@google.com", sources)
        self.assertIn('role   = "roles/storage.objectCreator"', sources)


class TestGithubEnvironmentBinding(unittest.TestCase):
    """#935 / ADR-003-R5 / ADR-070: publication and image workflows bind purpose Environments."""

    EXPECTED: ClassVar[dict[str, tuple[tuple[str, str], ...]]] = {
        "release-gcp.yml": (("release", "gcp-release"),),
        "packer-gcp.yml": (("build", "gcp-image-build"), ("publish", "gcp-image-build")),
        "packer-gcp-validate.yml": (("validate", "gcp-image-validate"),),
    }

    def test_credentialed_jobs_bind_purpose_github_environment(self):
        for name, expected_jobs in self.EXPECTED.items():
            wf = _load(name)
            jobs = ADR_GUARD._dw_jobs(wf, name)
            for jid, expected_env in expected_jobs:
                self.assertIn(jid, jobs, f"{name}:{jid} missing")
                self.assertEqual(
                    jobs[jid].get("environment"),
                    expected_env,
                    f"{name}:{jid} must bind {expected_env} (ADR-003-R5)",
                )


class TestGcpPrivateControlPlaneAccess(unittest.TestCase):
    """#1850: every GCP deploy credential refresh stays on Connect Gateway."""

    def test_gcp_deploy_never_reverts_to_direct_endpoint_credentials(self):
        for rel in ADR_GUARD._dw_iter_workflow_files(REPO_ROOT):
            workflow = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("google-github-actions/get-gke-credentials@", workflow)
            self.assertNotIn("container clusters get-credentials", workflow)
        kube = (REPO_ROOT / "scripts/bootstrap/gcp_kube.py").read_text(encoding="utf-8")
        self.assertRegex(kube, r'"fleet",\s*"memberships",\s*"get-credentials"')
        self.assertNotRegex(kube, r'"clusters",\s*"get-credentials"')


class TestRangePlacementSingleSource(unittest.TestCase):
    """#2029: multi-region range placement and per-region NAT consume ONE input.

    ``settings.range_cells.zones`` is the canonical operator setting. It reaches
    two consumers with different shapes: the runtime renderer as CSV (the
    provisioner reads back the per-range zone chosen at creation), and Terraform
    as a list (``range_network_zones``, which derives per-region range NAT).
    """

    def test_runtime_and_terraform_derive_from_the_same_setting(self):
        projections = (REPO_ROOT / "shifter/installation/settings_gcp_deploy.py").read_text(encoding="utf-8")
        self.assertIn('env["RANGE_NETWORK_ZONES"] = ",".join(range_cells.zones)', projections)
        self.assertIn('"range_network_zones": list(range_cells.zones)', projections)


class TestEngineImageDigest(unittest.TestCase):
    """#935: the engine deploy pins an immutable ECR digest, not a tag lookup."""

    def _read(self, rel):
        return (REPO_ROOT / rel).read_text(encoding="utf-8")

    def _active_text(self, rel):
        return "\n".join(
            stripped
            for line in self._read(rel).splitlines()
            if (stripped := line.strip()) and not stripped.startswith("#")
        )


class TestWorkflowShapeContract(unittest.TestCase):
    """Config-shape layer: the model fails closed on malformed workflows."""

    def test_on_key_is_normalized(self):
        wf = _load("deploy.yml")
        self.assertIn("on", wf, "bare `on:` must be normalized from YAML True")
        self.assertNotIn(True, wf)

    def test_missing_workflow_raises(self):
        with self.assertRaises(ADR_GUARD._DwShapeError):
            ADR_GUARD._dw_load_workflow(REPO_ROOT, ".github/workflows/does-not-exist.yml")

    def test_missing_jobs_raises(self):
        with self.assertRaises(ADR_GUARD._DwShapeError):
            ADR_GUARD._dw_jobs({"name": "x"}, "fixture")

    def test_missing_paths_filter_step_raises(self):
        with self.assertRaises(ADR_GUARD._DwShapeError):
            ADR_GUARD._dw_parse_paths_filter({"jobs": {"changes": {"steps": []}}}, "changes", "filter")


class TestWorkflowActionShaPinning(unittest.TestCase):
    """ADR-037-R1: every non-local ``uses:`` in a cloud-credentialed workflow
    must pin a full 40-hex commit SHA (``workflow-action-sha-pinning`` check).

    A cloud-credentialed workflow is one that requests ``id-token: write``, runs
    on a self-hosted runner, invokes a cloud-auth action
    (``aws-actions/configure-aws-credentials`` / ``google-github-actions/auth``),
    or passes a ``workload_identity_provider``. In such a workflow an unpinned
    action is an executable dependency that can move under a maintained tag and
    run with cloud credentials, so a mutable ref is a supply-chain exposure.
    """

    RULE = "ADR-037-R1"
    SHA = "df4cb1c069e1874edd31b4311f1884172cec0e10"  # a real 40-hex commit sha

    @staticmethod
    def _write_wf(root: Path, name: str, content: str) -> None:
        wf_dir = root / ".github" / "workflows"
        wf_dir.mkdir(parents=True, exist_ok=True)
        (wf_dir / name).write_text(content, encoding="utf-8")

    def test_check_passes_on_real_workflows(self):
        self.assertEqual(ADR_GUARD.check_workflow_action_sha_pinning(REPO_ROOT, None), [])

    def test_mutable_ref_in_credentialed_workflow_is_flagged(self):
        wf = (
            "name: cred\n"
            "on: [push]\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    permissions:\n"
            "      id-token: write\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "cred.yml", wf)
            violations = ADR_GUARD.check_workflow_action_sha_pinning(root, None)
            self.assertTrue(violations)
            self.assertTrue(all(v.rule_id == self.RULE for v in violations))
            self.assertTrue(any("actions/checkout" in v.message for v in violations))

    def test_sha_pinned_ref_in_credentialed_workflow_passes(self):
        wf = (
            "name: cred\n"
            "on: [push]\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: [self-hosted]\n"
            "    steps:\n"
            f"      - uses: actions/checkout@{self.SHA} # v6.0.3\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "cred.yml", wf)
            self.assertEqual(ADR_GUARD.check_workflow_action_sha_pinning(root, None), [])

    def test_arbitrary_custom_or_computed_runner_requires_sha_pinning(self):
        for selector in ("tenant-runner-eu1", "${{ matrix.runner }}"):
            wf = (
                "name: custom-runner\n"
                "on: [workflow_dispatch]\n"
                "jobs:\n"
                "  build:\n"
                f"    runs-on: {selector}\n"
                "    steps:\n"
                "      - uses: actions/checkout@v4\n"
            )
            with self.subTest(selector=selector), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._write_wf(root, "custom-runner.yml", wf)
                violations = ADR_GUARD.check_workflow_action_sha_pinning(root, None)
                self.assertTrue(violations)
                self.assertTrue(all(v.rule_id == self.RULE for v in violations))

    def test_cloud_auth_action_marks_workflow_credentialed(self):
        wf = (
            "name: aws\n"
            "on: [push]\n"
            "jobs:\n"
            "  deploy:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: aws-actions/configure-aws-credentials@v4\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "aws.yml", wf)
            violations = ADR_GUARD.check_workflow_action_sha_pinning(root, None)
            self.assertTrue(violations)
            self.assertTrue(all(v.rule_id == self.RULE for v in violations))

    def test_noncredentialed_workflow_is_out_of_scope(self):
        wf = (
            "name: lint\n"
            "on: [push]\n"
            "jobs:\n"
            "  lint:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "lint.yml", wf)
            self.assertEqual(ADR_GUARD.check_workflow_action_sha_pinning(root, None), [])

    def test_local_reusable_workflow_ref_is_allowed(self):
        wf = (
            "name: orch\n"
            "on: [push]\n"
            "permissions:\n"
            "  id-token: write\n"
            "jobs:\n"
            "  call:\n"
            "    uses: ./.github/workflows/_core.yml\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "orch.yml", wf)
            self.assertEqual(ADR_GUARD.check_workflow_action_sha_pinning(root, None), [])

    def test_mutable_docker_action_in_credentialed_workflow_is_flagged(self):
        wf = (
            "name: cred\n"
            "on: [push]\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    permissions:\n"
            "      id-token: write\n"
            "    steps:\n"
            "      - uses: docker://registry.example/action:v1\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "cred.yml", wf)
            violations = ADR_GUARD.check_workflow_action_sha_pinning(root, None)
            self.assertTrue(violations)
            self.assertTrue(all(v.rule_id == self.RULE for v in violations))
            self.assertTrue(any("docker://" in v.message for v in violations))

    def test_digest_pinned_docker_action_passes(self):
        wf = (
            "name: cred\n"
            "on: [push]\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    permissions:\n"
            "      id-token: write\n"
            f"    steps:\n"
            f"      - uses: docker://registry.example/action@sha256:{'a' * 64}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "cred.yml", wf)
            self.assertEqual(ADR_GUARD.check_workflow_action_sha_pinning(root, None), [])

    def test_unparseable_workflow_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_wf(root, "broken.yml", "this: [is: not: valid: yaml\n")
            violations = ADR_GUARD.check_workflow_action_sha_pinning(root, None)
            self.assertTrue(violations)
            self.assertTrue(all(v.rule_id == self.RULE for v in violations))

    def test_changed_scope_ignores_unrelated_files(self):
        # With an explicit changed-file set that touches no workflow and not the
        # adr_guard script, the check is a no-op (path-gated like its siblings).
        self.assertEqual(
            ADR_GUARD.check_workflow_action_sha_pinning(REPO_ROOT, ["shifter/shifter_platform/README.md"]),
            [],
        )


class CloudCredentialClassificationTests(unittest.TestCase):
    """Broadened ADR-037-R1 credential classification (#998 codex security finding).

    A job or workflow that holds a named secret - static ``env`` / step ``with``
    values, a ``secrets:`` mapping, ``secrets: inherit``, or a workflow-level
    ``env`` secret - is credential-bearing, so its remote actions must be
    SHA-pinned even without OIDC or a recognized auth action. GITHUB_TOKEN alone
    does not qualify (it is present by default and its elevated uses are already
    covered by the permission/OIDC markers).
    """

    DW = ADR_GUARD.deploy_workflow

    def test_static_env_secret_makes_job_credentialed(self):
        job = {
            "runs-on": "ubuntu-latest",
            "env": {"AWS_SECRET_ACCESS_KEY": "${{ secrets.AWS_SECRET }}"},
        }
        self.assertTrue(self.DW._dw_job_is_cloud_credentialed(job))

    def test_secret_passed_to_step_with_makes_job_credentialed(self):
        job = {
            "runs-on": "ubuntu-latest",
            "steps": [
                {
                    "uses": "some/action@v1",
                    "with": {"token": "${{ secrets.DEPLOY_TOKEN }}"},
                }
            ],
        }
        self.assertTrue(self.DW._dw_job_is_cloud_credentialed(job))

    def test_secrets_inherit_makes_job_credentialed(self):
        self.assertTrue(
            self.DW._dw_job_is_cloud_credentialed({"uses": "./.github/workflows/reusable.yml", "secrets": "inherit"})
        )

    def test_secrets_mapping_makes_job_credentialed(self):
        job = {
            "uses": "./.github/workflows/reusable.yml",
            "secrets": {"SONAR_TOKEN": "${{ secrets.SONAR_TOKEN }}"},
        }
        self.assertTrue(self.DW._dw_job_is_cloud_credentialed(job))

    def test_github_token_alone_is_not_credentialed(self):
        job = {"runs-on": "ubuntu-latest", "env": {"GH": "${{ secrets.GITHUB_TOKEN }}"}}
        self.assertFalse(self.DW._dw_job_is_cloud_credentialed(job))

    def test_workflow_level_env_secret_makes_workflow_credentialed(self):
        wf = {
            "env": {"TF_TOKEN": "${{ secrets.TF_API_TOKEN }}"},
            "jobs": {"a": {"runs-on": "ubuntu-latest", "steps": [{"uses": "x/y@v1"}]}},
        }
        self.assertTrue(self.DW._dw_workflow_is_cloud_credentialed(wf))

    def test_github_token_only_workflow_stays_uncredentialed(self):
        wf = {
            "jobs": {
                "a": {
                    "runs-on": "ubuntu-latest",
                    "env": {"GH": "${{ secrets.GITHUB_TOKEN }}"},
                    "steps": [{"uses": "x/y@v1"}],
                }
            }
        }
        self.assertFalse(self.DW._dw_workflow_is_cloud_credentialed(wf))

    def test_quality_workflow_is_credentialed_and_all_actions_pinned(self):
        # _quality.yml receives SONAR_TOKEN, so it must classify as credentialed;
        # ADR-037-R1 then requires every remote action across the repo's workflows
        # to be SHA-pinned. Regression for the #998 finding and its fix.
        wf = ADR_GUARD._dw_load_workflow(REPO_ROOT, ".github/workflows/_quality.yml")
        self.assertTrue(self.DW._dw_workflow_is_cloud_credentialed(wf))
        self.assertEqual(ADR_GUARD.check_workflow_action_sha_pinning(REPO_ROOT, None), [])


if __name__ == "__main__":
    unittest.main()
