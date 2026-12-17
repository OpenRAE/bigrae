#!/usr/bin/env python3
"""Run ADR guard and the layer import contracts on files edited by Claude."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_GUARD = REPO_ROOT / "scripts" / "adr_guard" / "adr_guard.py"
# ADR-001 and ADR-031-R1: import-linter owns the layer import rules. Each scope
# is (path prefix, working directory, lint-imports arguments).
IMPORT_SCOPES = (
    ("shifter/shifter_platform/", "shifter/shifter_platform", ("--config", "../../.importlinter")),
    (".importlinter", "shifter/shifter_platform", ("--config", "../../.importlinter")),
    ("shifter/packer/preparation/", "shifter/packer", ()),
    ("shifter/packer/.importlinter", "shifter/packer", ()),
)


def _commands(rel_path: str) -> list[tuple[list[str], Path]]:
    """Return each check command for an edited file, with its working directory."""
    commands = [
        (
            ["python3", str(ADR_GUARD), "--files", rel_path, "--checks", "adr-registry", "import-graph-coverage"],
            REPO_ROOT,
        ),
    ]
    if rel_path.endswith(".py") or rel_path.endswith(".importlinter"):
        for prefix, workdir, arguments in IMPORT_SCOPES:
            if rel_path == prefix or (prefix.endswith("/") and rel_path.startswith(prefix)):
                commands.append((["uv", "run", "lint-imports", *arguments], REPO_ROOT / workdir))
                break
    return commands


def main() -> int:
    """Run the checks for the edited file and return the hook exit status."""
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0

    file_path = data.get("tool_input", {}).get("file_path", "")
    if not file_path:
        return 0

    path = Path(file_path)
    if not path.is_absolute():
        path = REPO_ROOT / path

    try:
        rel_path = path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return 0

    failed = False
    for command, workdir in _commands(rel_path):
        result = subprocess.run(command, cwd=workdir, capture_output=True, text=True, check=False)
        if result.returncode == 0:
            continue
        failed = True
        if result.stdout:
            print(result.stdout, file=sys.stderr, end="")
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="")
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
