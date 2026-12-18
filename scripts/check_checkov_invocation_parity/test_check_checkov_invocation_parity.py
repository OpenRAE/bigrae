"""Tests for check_checkov_invocation_parity.py.

Run from the repo root:
    python3 -m unittest scripts.check_checkov_invocation_parity.test_check_checkov_invocation_parity -v
"""

from __future__ import annotations

import tempfile
import textwrap
import unittest
from pathlib import Path

from .check_checkov_invocation_parity import check_repo


class CheckCheckovInvocationParityTest(unittest.TestCase):
    def test_missing_or_changed_compatibility_adapter_fails(self) -> None:
        for value in ("", "wrong/path"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / ".pre-commit-config.yaml").write_text("repos: []\n")
                workflow = root / ".github/workflows/_quality.yml"
                workflow.parent.mkdir(parents=True)
                text = _valid_ci_workflow().replace("scripts/check_checkov_invocation_parity/compat", value)
                workflow.write_text(text)
                self.assertTrue(any("compatibility adapter" in item for item in check_repo(root)))

    def test_repo_root_passes_when_precommit_and_ci_match(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        violations = check_repo(repo_root)
        self.assertEqual(violations, [], f"unexpected violations: {violations}")

    def test_ci_policy_is_enforced_without_a_local_hook(self) -> None:
        for replacement in (None, "soft_fail: true", "download_external_modules: false"):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
                workflow = root / ".github/workflows/_quality.yml"
                workflow.parent.mkdir(parents=True)
                text = _valid_ci_workflow()
                if replacement:
                    key = replacement.split(":")[0]
                    text = text.replace(f"{key}: {'false' if key == 'soft_fail' else 'true'}", replacement)
                workflow.write_text(text, encoding="utf-8")
                config = root / "platform/terraform/.checkov.yaml"
                config.parent.mkdir(parents=True)
                config.write_text(VALID_CONFIG, encoding="utf-8")
                violations = check_repo(root)
                if replacement:
                    self.assertTrue(any(key in item for item in violations), violations)
                else:
                    self.assertEqual(violations, [])

    def test_present_local_hook_without_arguments_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                "repos:\n  - repo: local\n    hooks:\n      - id: checkov\n", encoding="utf-8"
            )
            workflow = root / ".github/workflows/_quality.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text(_valid_ci_workflow(), encoding="utf-8")
            self.assertTrue(check_repo(root))

    def test_missing_download_external_modules_in_precommit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                textwrap.dedent(
                    """
                    repos:
                      - repo: https://github.com/bridgecrewio/checkov
                        hooks:
                          - id: checkov
                            args:
                              [--config-file, platform/terraform/.checkov.yaml, --directory, platform/terraform/]
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                textwrap.dedent(
                    """
                    jobs:
                      security-iac:
                        steps:
                          - name: Checkov IaC Security
                            uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                            with:
                              directory: platform/terraform/
                              config_file: platform/terraform/.checkov.yaml
                              download_external_modules: true
                              soft_fail: false
                    """
                ).lstrip(),
                encoding="utf-8",
            )

            violations = check_repo(root)

        self.assertTrue(
            any("download-external-modules" in v for v in violations),
            f"expected download-external-modules violation, got: {violations}",
        )

    def test_precommit_soft_fail_arg_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                textwrap.dedent(
                    """
                    repos:
                      - repo: https://github.com/bridgecrewio/checkov
                        hooks:
                          - id: checkov
                            args:
                              [--config-file, platform/terraform/.checkov.yaml, --directory, platform/terraform/, --download-external-modules, --soft-fail]
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                textwrap.dedent(
                    """
                    jobs:
                      security-iac:
                        steps:
                          - name: Checkov IaC Security
                            uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                            with:
                              directory: platform/terraform/
                              config_file: platform/terraform/.checkov.yaml
                              download_external_modules: true
                              soft_fail: false
                    """
                ).lstrip(),
                encoding="utf-8",
            )

            violations = check_repo(root)

        self.assertTrue(
            any("soft-fail" in v for v in violations),
            f"expected soft-fail violation, got: {violations}",
        )

    def test_missing_quality_workflow_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text("repos: []\n")
            self.assertEqual(check_repo(root), ["missing .github/workflows/_quality.yml"])

    def test_ci_soft_fail_true_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                textwrap.dedent(
                    """
                    repos:
                      - repo: https://github.com/bridgecrewio/checkov
                        hooks:
                          - id: checkov
                            args:
                              [--config-file, platform/terraform/.checkov.yaml, --directory, platform/terraform/, --download-external-modules, "true"]
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                textwrap.dedent(
                    """
                    jobs:
                      security-iac:
                        steps:
                          - name: Checkov IaC Security
                            uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                            with:
                              directory: platform/terraform/
                              config_file: platform/terraform/.checkov.yaml
                              download_external_modules: true
                              soft_fail: true
                    """
                ).lstrip(),
                encoding="utf-8",
            )

            violations = check_repo(root)

        self.assertTrue(
            any("soft_fail" in v for v in violations),
            f"expected soft_fail violation, got: {violations}",
        )

    def test_wrong_config_file_in_precommit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                textwrap.dedent(
                    """
                    repos:
                      - repo: https://github.com/bridgecrewio/checkov
                        hooks:
                          - id: checkov
                            args:
                              [--config-file, wrong/.checkov.yaml, --directory, platform/terraform/, --download-external-modules, "true"]
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                _valid_ci_workflow(),
                encoding="utf-8",
            )
            violations = check_repo(root)

        self.assertTrue(
            any("config-file" in v and "pre-commit" in v for v in violations),
            f"expected pre-commit config violation, got: {violations}",
        )

    def test_wrong_directory_in_precommit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                textwrap.dedent(
                    """
                    repos:
                      - repo: https://github.com/bridgecrewio/checkov
                        hooks:
                          - id: checkov
                            args:
                              [--config-file, platform/terraform/.checkov.yaml, --directory, wrong/, --download-external-modules, "true"]
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                _valid_ci_workflow(),
                encoding="utf-8",
            )
            violations = check_repo(root)

        self.assertTrue(
            any("directory" in v and "pre-commit" in v for v in violations),
            f"expected pre-commit directory violation, got: {violations}",
        )

    def test_wrong_config_file_in_ci_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                _valid_precommit_config(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                textwrap.dedent(
                    """
                    jobs:
                      security-iac:
                        steps:
                          - name: Checkov IaC Security
                            uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                            with:
                              directory: platform/terraform/
                              config_file: wrong/.checkov.yaml
                              download_external_modules: true
                              soft_fail: false
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            violations = check_repo(root)

        self.assertTrue(
            any("config_file" in v for v in violations),
            f"expected CI config_file violation, got: {violations}",
        )

    def test_wrong_directory_in_ci_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                _valid_precommit_config(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                textwrap.dedent(
                    """
                    jobs:
                      security-iac:
                        steps:
                          - name: Checkov IaC Security
                            uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                            with:
                              directory: wrong/
                              config_file: platform/terraform/.checkov.yaml
                              download_external_modules: true
                              soft_fail: false
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            violations = check_repo(root)

        self.assertTrue(
            any("directory" in v and "CI" in v for v in violations),
            f"expected CI directory violation, got: {violations}",
        )

    def test_missing_download_external_modules_in_ci_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".pre-commit-config.yaml").write_text(
                _valid_precommit_config(),
                encoding="utf-8",
            )
            (root / ".github").mkdir()
            (root / ".github" / "workflows").mkdir()
            (root / ".github" / "workflows" / "_quality.yml").write_text(
                textwrap.dedent(
                    """
                    jobs:
                      security-iac:
                        steps:
                          - name: Checkov IaC Security
                            uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                            with:
                              directory: platform/terraform/
                              config_file: platform/terraform/.checkov.yaml
                              download_external_modules: false
                              soft_fail: false
                    """
                ).lstrip(),
                encoding="utf-8",
            )
            violations = check_repo(root)

        self.assertTrue(
            any("download_external_modules" in v for v in violations),
            f"expected CI download_external_modules violation, got: {violations}",
        )


def _valid_precommit_config() -> str:
    return textwrap.dedent(
        """
        repos:
          - repo: https://github.com/bridgecrewio/checkov
            hooks:
              - id: checkov
                args:
                  [--config-file, platform/terraform/.checkov.yaml, --directory, platform/terraform/, --download-external-modules, "true", --external-checks-dir, scripts/check_checkov_invocation_parity/compat, --external-checks-dir, scripts/checkov_policies]
        """
    ).lstrip()


def _valid_ci_workflow() -> str:
    return textwrap.dedent(
        """
        jobs:
          security-iac:
            steps:
              - name: Checkov IaC Security
                uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                with:
                  directory: platform/terraform/
                  config_file: platform/terraform/.checkov.yaml
                  download_external_modules: true
                  external_checks_dirs: scripts/check_checkov_invocation_parity/compat,scripts/checkov_policies
                  soft_fail: false

              - name: Checkov IaC Security (provisioner)
                uses: bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61
                with:
                  directory: shifter/engine/provisioner/terraform/
                  config_file: platform/terraform/.checkov.yaml
                  download_external_modules: true
                  external_checks_dirs: scripts/check_checkov_invocation_parity/compat,scripts/checkov_policies
                  soft_fail: false
          next-job:
            steps:
              - name: Checkov IaC Security
                with:
                  directory: elsewhere/
        """
    ).lstrip()


VALID_CONFIG = "framework:\n  - terraform\nquiet: true\ncompact: true\nsoft-fail: false\nskip-check:\n  - CKV_AWS_1\n"


def _repo(workflow: str, files: dict[str, str] | None = None) -> Path:
    """Write a repository with the given workflow and files to a temporary directory."""
    root = Path(tempfile.mkdtemp())
    (root / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    path = root / ".github/workflows/_quality.yml"
    path.parent.mkdir(parents=True)
    path.write_text(workflow, encoding="utf-8")
    files = {"platform/terraform/.checkov.yaml": VALID_CONFIG, **(files or {})}
    for relative, text in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


class ShifterPolicyScanTest(unittest.TestCase):
    """Issue #2878: both Terraform trees run every Shifter policy."""

    def test_valid_scans_pass(self) -> None:
        self.assertEqual(check_repo(_repo(_valid_ci_workflow())), [])

    def test_missing_provisioner_scan_fails(self) -> None:
        workflow = _valid_ci_workflow().replace("shifter/engine/provisioner/terraform/", "platform/terraform/")
        violations = check_repo(_repo(workflow))
        self.assertTrue(any("shifter/engine/provisioner/terraform/" in item for item in violations), violations)
        self.assertTrue(any("'platform/terraform/' exactly once" in item for item in violations), violations)

    def test_unexpected_scan_root_fails(self) -> None:
        workflow = _valid_ci_workflow().replace("shifter/engine/provisioner/terraform/", "shifter/")
        self.assertTrue(any("not an expected scan root" in item for item in check_repo(_repo(workflow))))

    def test_scan_without_shifter_policies_fails(self) -> None:
        workflow = _valid_ci_workflow().replace(",scripts/checkov_policies", "", 1)
        violations = check_repo(_repo(workflow))
        self.assertTrue(any("Shifter policies" in item and "platform/terraform/" in item for item in violations))

    def test_unexpected_external_checks_fail(self) -> None:
        workflow = _valid_ci_workflow().replace(",scripts/checkov_policies", ",scripts/checkov_policies,other", 1)
        self.assertTrue(any("unexpected external checks" in item for item in check_repo(_repo(workflow))))

    def test_check_selection_inputs_fail(self) -> None:
        for name in ("check", "skip_check", "skip_path", "file", "framework", "skip_framework", "CHECKOV_SKIP_PATH"):
            with self.subTest(name=name):
                indent = " " * 10
                workflow = _valid_ci_workflow().replace(
                    f"{indent}soft_fail: false\n", f"{indent}soft_fail: false\n{indent}{name}: CKV_SHIFTER_1\n", 1
                )
                self.assertIn(f"{name}: CKV_SHIFTER_1", workflow)
                self.assertTrue(any(repr(name) in item for item in check_repo(_repo(workflow))))

    def test_config_skip_of_a_shifter_policy_fails(self) -> None:
        config = VALID_CONFIG + "  - CKV_SHIFTER_10\n"
        violations = check_repo(_repo(_valid_ci_workflow(), {"platform/terraform/.checkov.yaml": config}))
        self.assertTrue(any("must not name a Shifter policy" in item for item in violations), violations)

    def test_config_comment_naming_a_shifter_policy_passes(self) -> None:
        config = "# CKV_SHIFTER_10 is enforced, not skipped.\n" + VALID_CONFIG
        self.assertEqual(check_repo(_repo(_valid_ci_workflow(), {"platform/terraform/.checkov.yaml": config})), [])

    def test_config_coverage_selection_fails(self) -> None:
        for key in ("check", "skip-path", "file", "skip-framework", "baseline", "directory"):
            with self.subTest(key=key):
                config = VALID_CONFIG + f"{key}:\n  - modules/iam\n"
                violations = check_repo(_repo(_valid_ci_workflow(), {"platform/terraform/.checkov.yaml": config}))
                self.assertTrue(any(f"must not set {key!r}" in item for item in violations), violations)

    def test_config_framework_must_be_terraform(self) -> None:
        for framework in ("  - kubernetes\n", "  - terraform\n  - kubernetes\n", ""):
            with self.subTest(framework=framework):
                config = VALID_CONFIG.replace("framework:\n  - terraform\n", f"framework:\n{framework}")
                violations = check_repo(_repo(_valid_ci_workflow(), {"platform/terraform/.checkov.yaml": config}))
                self.assertTrue(any("framework must be exactly" in item for item in violations), violations)

    def test_config_soft_fail_must_be_false(self) -> None:
        config = VALID_CONFIG.replace("soft-fail: false", "soft-fail: true")
        violations = check_repo(_repo(_valid_ci_workflow(), {"platform/terraform/.checkov.yaml": config}))
        self.assertTrue(any("soft-fail must be false" in item for item in violations), violations)

    def test_missing_config_fails_closed(self) -> None:
        root = _repo(_valid_ci_workflow())
        (root / "platform/terraform/.checkov.yaml").unlink()
        self.assertIn("missing platform/terraform/.checkov.yaml", check_repo(root))

    def test_ci_step_must_use_the_pinned_checkov_action(self) -> None:
        pinned = "bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61"
        for replacement in ("actions/checkout@v4", "bridgecrewio/checkov-action@v12", None):
            with self.subTest(replacement=replacement):
                if replacement is None:
                    workflow = _valid_ci_workflow().replace(f"        uses: {pinned}\n", "", 1)
                else:
                    workflow = _valid_ci_workflow().replace(pinned, replacement, 1)
                violations = check_repo(_repo(workflow))
                self.assertTrue(any(f"must use {pinned!r}" in item for item in violations), violations)

    def test_ci_step_env_block_fails(self) -> None:
        indent = " " * 10
        workflow = _valid_ci_workflow().replace(
            f"{indent}soft_fail: false\n",
            f"{indent}soft_fail: false\n        env:\n{indent}CHECKOV_SKIP_PATH: modules/iam\n",
            1,
        )
        violations = check_repo(_repo(workflow))
        self.assertTrue(any("'CHECKOV_SKIP_PATH'" in item for item in violations), violations)

    def test_inline_shifter_skip_fails_in_each_tree(self) -> None:
        for tree in ("platform/terraform/modules/x", "shifter/engine/provisioner/terraform/modules/ngfw"):
            with self.subTest(tree=tree):
                files = {f"{tree}/main.tf": 'resource "a" "b" {\n  # checkov:skip=CKV_SHIFTER_10: reason\n}\n'}
                violations = check_repo(_repo(_valid_ci_workflow(), files))
                self.assertTrue(any("must not skip a Shifter policy inline" in item for item in violations))

    def test_inline_skip_of_a_built_in_check_passes(self) -> None:
        files = {"platform/terraform/main.tf": 'resource "a" "b" {\n  # checkov:skip=CKV_AWS_1: reason\n}\n'}
        self.assertEqual(check_repo(_repo(_valid_ci_workflow(), files)), [])

    def test_local_hook_without_shifter_policies_fails(self) -> None:
        root = _repo(_valid_ci_workflow())
        (root / ".pre-commit-config.yaml").write_text(
            _valid_precommit_config().replace(", --external-checks-dir, scripts/checkov_policies", ""), encoding="utf-8"
        )
        self.assertTrue(any("pre-commit Checkov must load the Shifter policies" in item for item in check_repo(root)))
