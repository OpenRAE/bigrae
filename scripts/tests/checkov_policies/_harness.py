"""Run the Shifter Checkov policies through the pinned Checkov scanner.

The harness writes synthetic Terraform text to a temporary directory and scans
it with the Checkov Terraform runner. Checkov loads the policies through its
external-check loader, so each test exercises the parser, the loader, and the
policy together. Fixtures stay text: a tracked ``.tf`` fixture would enter the
Terraform validation inventory.
"""

from __future__ import annotations

import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path

from checkov.runner_filter import RunnerFilter
from checkov.terraform.runner import Runner

REPO_ROOT = Path(__file__).resolve().parents[3]
POLICY_DIR = REPO_ROOT / "scripts" / "checkov_policies"
CHECKOV_CONFIG = REPO_ROOT / "platform" / "terraform" / ".checkov.yaml"


@dataclass(frozen=True)
class Result:
    check_id: str
    resource: str
    file: str
    passed: bool
    details: tuple[str, ...]


def scan_tree(root: Path, check_ids: tuple[str, ...]) -> list[Result]:
    """Scan a directory with the given policies and return their results."""
    report = Runner().run(
        root_folder=str(root),
        external_checks_dir=[str(POLICY_DIR)],
        runner_filter=RunnerFilter(framework=["terraform"], checks=list(check_ids)),
    )
    return [
        Result(
            record.check_id,
            record.resource,
            record.file_path,
            record in report.passed_checks,
            tuple(record.details or ()),
        )
        for record in report.failed_checks + report.passed_checks
        if record.check_id in check_ids
    ]


def scan_sources(files: dict[str, str], *check_ids: str) -> list[Result]:
    """Write ``{relative path: Terraform text}`` to a directory and scan it."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for relative, text in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
        return scan_tree(root, check_ids)


def reasons(files: dict[str, str], *check_ids: str) -> list[str]:
    """Return the violation reasons of every failed result."""
    return [reason for result in scan_sources(files, *check_ids) if not result.passed for reason in result.details]


def evaluated(files: dict[str, str], *check_ids: str) -> list[Result]:
    """Return every result, so a test can prove that a policy ran."""
    return scan_sources(files, *check_ids)
