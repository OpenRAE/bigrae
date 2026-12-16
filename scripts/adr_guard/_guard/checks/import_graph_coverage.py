"""Every importable module under an Import Linter root is in its graph (ADR-001, ADR-031).

Grimp analyzes only regular packages: a directory without ``__init__.py`` is
outside the import graph. Python can still import that directory as a
namespace package, so its modules would bypass every layer import contract.
A directory or file name that is not a Python identifier cannot be imported,
so the check skips it.
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path

from .._common import Violation

CHECK = "import-graph-coverage"
# (Import Linter configuration, directory that holds its root packages, rule)
IMPORT_SCOPES = (
    (".importlinter", "shifter/shifter_platform", "ADR-001-R1"),
    ("shifter/packer/.importlinter", "shifter/packer", "ADR-031-R1"),
)


def _root_packages(config_path: Path) -> list[str]:
    """Return the root packages that an Import Linter configuration names."""
    parser = configparser.ConfigParser()
    try:
        if not parser.read(config_path, encoding="utf-8"):
            raise ValueError("configuration is missing")
    except configparser.Error as exc:
        raise ValueError(f"configuration is not valid INI: {exc}") from exc
    roots = parser.get("importlinter", "root_packages", fallback="").split()
    if not roots:
        raise ValueError("[importlinter] names no root_packages")
    return roots


def _missing_package_markers(root_dir: Path) -> dict[Path, int]:
    """Map each directory without ``__init__.py`` to the importable modules it hides."""
    hidden: dict[Path, int] = {}
    for current, dirs, names in os.walk(root_dir):
        dirs[:] = sorted(name for name in dirs if name.isidentifier())
        modules = [name for name in names if name.endswith(".py") and name[:-3].isidentifier()]
        if not modules:
            continue
        directory = Path(current)
        while True:
            if not (directory / "__init__.py").is_file():
                hidden[directory] = hidden.get(directory, 0) + len(modules)
            if directory == root_dir:
                break
            directory = directory.parent
    return hidden


def _in_scope(files: list[str], config: str, base: str) -> bool:
    """Return whether a changed file is in an Import Linter scope."""
    return any(path == config or path.startswith(base + "/") for path in files)


def check_import_graph_coverage(repo_root: Path, files: list[str] | None) -> list[Violation]:
    """Fail when Import Linter cannot see an importable module under a root package."""
    violations: list[Violation] = []
    for config, base, rule_id in IMPORT_SCOPES:
        if files is not None and not _in_scope(files, config, base):
            continue
        try:
            roots = _root_packages(repo_root / config)
        except ValueError as exc:
            violations.append(Violation(CHECK, rule_id, config, str(exc)))
            continue
        for root in roots:
            root_dir = repo_root / base / root
            if not root_dir.is_dir():
                message = f"root package {root} has no directory {base}/{root}"
                violations.append(Violation(CHECK, rule_id, config, message))
                continue
            for directory, count in sorted(_missing_package_markers(root_dir).items()):
                rel = directory.relative_to(repo_root).as_posix()
                violations.append(
                    Violation(
                        CHECK,
                        rule_id,
                        rel,
                        f"{rel} has no __init__.py, so Import Linter cannot see {count} importable module(s) under it; "
                        "add __init__.py",
                    )
                )
    return violations
