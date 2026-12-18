#!/usr/bin/env python3
"""Ensure blocking CI Checkov policy and parity for any optional local hook.

ADR-004-R11 requires one canonical policy at platform/terraform/.checkov.yaml
and blocking (non-soft-fail) execution. Issue #147: inline module skips only
apply when Checkov loads module sources; CI already sets
download_external_modules. A local hook is optional; if installed, it must match.

Issue #2878: CI scans the platform and the engine provisioner Terraform trees
with the Shifter custom policies. No input, configuration entry, or inline
comment may skip a Shifter policy. The CI steps and the configuration accept
only an allowlist of keys, so no check, path, or framework selection can
remove Terraform from a scan.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

EXPECTED_CONFIG = "platform/terraform/.checkov.yaml"
EXPECTED_DIRECTORY = "platform/terraform/"
EXPECTED_EXTERNAL_CHECKS = "scripts/check_checkov_invocation_parity/compat"
SHIFTER_POLICIES = "scripts/checkov_policies"
EXPECTED_CI_DIRECTORIES = (EXPECTED_DIRECTORY, "shifter/engine/provisioner/terraform/")
EXPECTED_CI_EXTERNAL_CHECKS = frozenset({EXPECTED_EXTERNAL_CHECKS, SHIFTER_POLICIES})
# The pinned Checkov action. A step that names any other action does not scan.
CHECKOV_ACTION = "bridgecrewio/checkov-action@02a4c5d6a02367e5ea493c34c26b094302fd3f61"
# The only keys a CI Checkov step may set. Any other key, for example `check`,
# `skip_check`, `skip_path`, `file`, `framework`, or an `env` entry, can change
# what the scan covers.
ALLOWED_CI_STEP_KEYS = frozenset(
    {"uses", "directory", "config_file", "download_external_modules", "external_checks_dirs", "soft_fail"}
)
# The only top-level keys of the canonical configuration. `skip-check` may name
# built-in checks only; any path, check, or framework selection is rejected.
ALLOWED_CONFIG_KEYS = frozenset({"framework", "quiet", "compact", "soft-fail", "skip-check"})
_SHIFTER_ID = re.compile(r"CKV_SHIFTER_\d+")
_INLINE_SHIFTER_SKIP = re.compile(r"checkov:skip\s*=\s*CKV_SHIFTER_\d+")


def _parse_precommit_checkov_args(precommit_text: str) -> list[str]:
    """Return flattened checkov hook args from .pre-commit-config.yaml."""
    in_checkov_hook = False
    in_args = False
    args: list[str] = []

    for line in precommit_text.splitlines():
        stripped = line.strip()
        if re.match(r"-\s+id:\s+checkov\s*$", stripped):
            in_checkov_hook = True
            in_args = False
            continue
        if not in_checkov_hook:
            continue
        if re.match(r"-\s+id:\s+", stripped):
            break
        if stripped.startswith("args:"):
            in_args = True
            bracket = stripped.split("[", 1)
            if len(bracket) == 2 and bracket[1].strip().endswith("]"):
                inner = bracket[1].rsplit("]", 1)[0]
                args.extend(_split_args(inner))
                in_args = False
            continue
        if in_args:
            if stripped.startswith("[") and stripped.endswith("]"):
                args.extend(_split_args(stripped[1:-1]))
                in_args = False
            elif stripped.endswith("]"):
                args.extend(_split_args(stripped.rstrip("]")))
                in_args = False

    return args


def _split_args(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def _precommit_download_external_modules(args: list[str]) -> bool:
    for idx, token in enumerate(args):
        if token in ("--download-external-modules", "download-external-modules"):
            if idx + 1 < len(args) and args[idx + 1].lower() == "false":
                return False
            return True
    return False


def _precommit_soft_fail_enabled(args: list[str]) -> bool:
    for idx, token in enumerate(args):
        if token in ("--soft-fail", "soft-fail", "--soft_fail", "soft_fail"):
            if idx + 1 >= len(args):
                return True
            value = args[idx + 1].lower()
            if value in ("false", "0", "no"):
                return False
            return True
    return False


def _parse_ci_checkov_steps(workflow_text: str) -> list[dict[str, str]]:
    """Parse the inputs of each security-iac Checkov action step in _quality.yml."""
    in_security_iac = False
    steps: list[dict[str, str]] = []
    current: dict[str, str] | None = None

    for line in workflow_text.splitlines():
        if re.match(r"^  security-iac:\s*$", line):
            in_security_iac = True
            current = None
            continue
        if in_security_iac and re.match(r"^  [a-z][\w-]*:\s*$", line):
            in_security_iac = False
            current = None
        if not in_security_iac:
            continue
        if line.strip().startswith("- name:"):
            current = {} if "Checkov IaC Security" in line else None
            if current is not None:
                steps.append(current)
            continue
        if current is None:
            continue
        content = line.split("#", 1)[0].rstrip()
        match = re.match(r"\s+([\w-]+):\s*(.+)$", content)
        if match:
            current[match.group(1)] = match.group(2).strip()

    return steps


def _ci_step_violations(inputs: dict[str, str]) -> list[str]:
    """Return the policy violations of one CI Checkov step."""
    directory = inputs.get("directory")
    violations: list[str] = []
    if inputs.get("uses") != CHECKOV_ACTION:
        violations.append(f"CI Checkov step for {directory!r} must use {CHECKOV_ACTION!r}, got {inputs.get('uses')!r}")
    if inputs.get("config_file") != EXPECTED_CONFIG:
        violations.append(
            f"CI Checkov config_file must be {EXPECTED_CONFIG!r} for {directory!r}, got {inputs.get('config_file')!r}"
        )
    if inputs.get("download_external_modules") != "true":
        violations.append(
            f"CI Checkov download_external_modules must be true for {directory!r} "
            f"(got {inputs.get('download_external_modules')!r})"
        )
    if inputs.get("soft_fail") != "false":
        violations.append(f"CI Checkov soft_fail must be false for {directory!r} (got {inputs.get('soft_fail')!r})")
    external = {item.strip() for item in inputs.get("external_checks_dirs", "").split(",") if item.strip()}
    if EXPECTED_EXTERNAL_CHECKS not in external:
        violations.append(f"CI Checkov must load the pinned immutable-subject compatibility adapter for {directory!r}")
    if SHIFTER_POLICIES not in external:
        violations.append(f"CI Checkov must load the Shifter policies from {SHIFTER_POLICIES!r} for {directory!r}")
    unexpected = sorted(external - EXPECTED_CI_EXTERNAL_CHECKS)
    if unexpected:
        violations.append(f"CI Checkov loads unexpected external checks {unexpected!r}")
    violations.extend(
        f"CI Checkov must not set {name!r} for {directory!r}; it can change the scan coverage"
        for name in sorted(set(inputs) - ALLOWED_CI_STEP_KEYS)
    )
    return violations


def _ci_violations(steps: list[dict[str, str]]) -> list[str]:
    """Require one blocking scan of each expected tree, each with the canonical inputs."""
    directories = [step.get("directory") for step in steps]
    violations = [
        f"CI Checkov directory must include {directory!r} exactly once, got {directories!r}"
        for directory in EXPECTED_CI_DIRECTORIES
        if directories.count(directory) != 1
    ]
    violations.extend(
        f"CI Checkov directory {directory!r} is not an expected scan root"
        for directory in directories
        if directory not in EXPECTED_CI_DIRECTORIES
    )
    for step in steps:
        violations.extend(_ci_step_violations(step))
    return violations


def _config_top_level(config: str) -> dict[str, list[str]]:
    """Return each top-level key of the comment-free configuration and its values."""
    entries: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in config.splitlines():
        if not line.strip():
            continue
        top = re.match(r"([^\s:][^:]*):\s*(.*)$", line)
        if top:
            current = entries.setdefault(top.group(1).strip(), [])
            if top.group(2).strip():
                current.append(top.group(2).strip())
            continue
        item = re.match(r"\s+-\s*(.+)$", line)
        if current is not None and item:
            current.append(item.group(1).strip())
    return entries


def _config_violations(config: str) -> list[str]:
    """Require the configuration to scan all Terraform with every Shifter policy."""
    violations: list[str] = []
    if _SHIFTER_ID.search(config):
        violations.append(f"{EXPECTED_CONFIG} must not name a Shifter policy")
    entries = _config_top_level(config)
    violations.extend(
        f"{EXPECTED_CONFIG} must not set {key!r}; it can change the scan coverage"
        for key in sorted(set(entries) - ALLOWED_CONFIG_KEYS)
    )
    if entries.get("framework") != ["terraform"]:
        framework = entries.get("framework")
        violations.append(f"{EXPECTED_CONFIG} framework must be exactly ['terraform'], got {framework!r}")
    if entries.get("soft-fail") != ["false"]:
        violations.append(f"{EXPECTED_CONFIG} soft-fail must be false")
    return violations


def _shifter_skip_violations(repo_root: Path) -> list[str]:
    """Reject a configuration entry or an inline comment that skips a Shifter policy."""
    violations: list[str] = []
    config_path = repo_root / EXPECTED_CONFIG
    if not config_path.is_file():
        violations.append(f"missing {EXPECTED_CONFIG}")
    else:
        config = "\n".join(line.split("#", 1)[0] for line in config_path.read_text(encoding="utf-8").splitlines())
        violations.extend(_config_violations(config))
    for directory in EXPECTED_CI_DIRECTORIES:
        for path in sorted((repo_root / directory).rglob("*.tf")):
            if _INLINE_SHIFTER_SKIP.search(path.read_text(encoding="utf-8")):
                violations.append(f"{path.relative_to(repo_root)} must not skip a Shifter policy inline")
    return violations


def check_repo(repo_root: Path) -> list[str]:
    violations: list[str] = []

    precommit_path = repo_root / ".pre-commit-config.yaml"
    workflow_path = repo_root / ".github" / "workflows" / "_quality.yml"

    if not precommit_path.is_file():
        return ["missing .pre-commit-config.yaml"]
    if not workflow_path.is_file():
        return ["missing .github/workflows/_quality.yml"]

    precommit_text = precommit_path.read_text(encoding="utf-8")
    precommit_args = _parse_precommit_checkov_args(precommit_text)
    ci_steps = _parse_ci_checkov_steps(workflow_path.read_text(encoding="utf-8"))

    # Absence is intentional for fast commits; malformed existing hooks still fail.
    if re.search(r"(?m)^\s*-\s+id:\s+checkov\s*$", precommit_text):
        config_tokens = [t for t in precommit_args if "checkov.yaml" in t]
        if EXPECTED_CONFIG not in config_tokens:
            violations.append(
                f"pre-commit checkov must use config-file {EXPECTED_CONFIG!r}, got args {precommit_args!r}"
            )

        directory_tokens = [t for t in precommit_args if t.endswith("platform/terraform/")]
        if EXPECTED_DIRECTORY not in directory_tokens:
            violations.append(
                f"pre-commit checkov must scan directory {EXPECTED_DIRECTORY!r}, got args {precommit_args!r}"
            )

        if not _precommit_download_external_modules(precommit_args):
            violations.append(
                "pre-commit checkov args must include --download-external-modules (issue #147 / ADR-004-R11 CI parity)"
            )

        if _precommit_soft_fail_enabled(precommit_args):
            violations.append(
                "pre-commit checkov args must not include --soft-fail "
                "(ADR-004-R11 blocking gate; parity with CI soft_fail: false)"
            )
        if EXPECTED_EXTERNAL_CHECKS not in precommit_args:
            violations.append("pre-commit Checkov must load the pinned immutable-subject compatibility adapter")
        if SHIFTER_POLICIES not in precommit_args:
            violations.append(f"pre-commit Checkov must load the Shifter policies from {SHIFTER_POLICIES!r}")

    violations.extend(_ci_violations(ci_steps))
    violations.extend(_shifter_skip_violations(repo_root))

    return violations


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    violations = check_repo(repo_root)
    if violations:
        for item in violations:
            print(item)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
