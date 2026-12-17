"""Backend-neutral provisioner code selects a range backend only through its interface (#2870).

These checks read source, not runtime state: they hold for every import, also
the function-local and ``TYPE_CHECKING`` imports that a fresh process can skip.
"""

import ast
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_NEUTRAL = ("realization/range", "realization/guest", "realization/plan", "realization/ec2", "runtime_plugin")
#: The composition root maps each backend slug to its provider implementation.
_COMPOSITION_ROOT = _ROOT / "realization/range/backend.py"
_GCP_NAME = re.compile(r"^(gcp|gce)(_|$)", re.IGNORECASE)
_BACKEND_SLUGS = frozenset({"ec2", "gce", "gdc"})


def _neutral_modules() -> list[Path]:
    """Every neutral module, plus the shared realization modules below the backends."""
    paths = [path for package in _NEUTRAL for path in sorted((_ROOT / package).rglob("*.py"))]
    paths.extend(
        _ROOT / name for name in ("realization/errors.py", "realization/backend_interface.py", "realization/members.py")
    )
    return [path for path in paths if path != _COMPOSITION_ROOT and "__pycache__" not in path.parts]


def _imported_names(tree: ast.AST) -> list[str]:
    """Return each imported module path and each name it imports."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
            names.extend(alias.name for alias in node.names)
    return names


def _gcp_imports(path: Path) -> list[str]:
    """Return every import that names a GCP or GCE module or symbol."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [name for name in _imported_names(tree) if any(_GCP_NAME.match(part) for part in name.split("."))]


@pytest.mark.parametrize("path", _neutral_modules(), ids=lambda path: str(path.relative_to(_ROOT)))
def test_neutral_module_imports_no_gcp_module(path: Path) -> None:
    assert _gcp_imports(path) == []


def test_the_scan_detects_a_gcp_import(tmp_path: Path) -> None:
    module = tmp_path / "module.py"
    module.write_text(
        "from gcp import ensure_raes_ssh_secret\n"
        "def f():\n"
        "    from realization.gcp.apply import apply_raes_range_cell\n"
        "    import shared.contracts.gcp_range_projects\n",
        encoding="utf-8",
    )
    assert _gcp_imports(module) == [
        "gcp",
        "realization.gcp.apply",
        "shared.contracts.gcp_range_projects",
    ]


def test_range_lifecycle_never_names_a_backend() -> None:
    tree = ast.parse((_ROOT / "realization/range/ops.py").read_text(encoding="utf-8"))
    slugs = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and node.value in _BACKEND_SLUGS]
    compared = [
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "range_backend"
    ]
    assert slugs == []
    assert compared == []
