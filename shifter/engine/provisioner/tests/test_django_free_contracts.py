"""Structural and isolated-runtime tests for the Django-free provisioner contract boundary (#2869)."""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

DOCKERFILE_PATH = Path(__file__).resolve().parent.parent / "Dockerfile"
PROVISIONER_DIR = DOCKERFILE_PATH.parent
SHIFTER_DIR = PROVISIONER_DIR.parent.parent
SHARED_DIR = SHIFTER_DIR / "shifter_platform" / "shared"
CONTRACTS_DIR = SHARED_DIR / "contracts"

_FORBIDDEN_FRAMEWORKS = frozenset({"django", "rest_framework"})
_PIN_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==", re.MULTILINE)


def _iter_python_files(root: Path) -> list[Path]:
    excluded = {".venv", "venv", "__pycache__", "tests", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
    return sorted(path for path in root.rglob("*.py") if not (set(path.relative_to(root).parts) & excluded))


def _imported_roots_and_shared_targets(path: Path) -> tuple[set[str], set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    shared_targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".", 1)[0])
                if alias.name == "shared" or alias.name.startswith("shared."):
                    shared_targets.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".", 1)[0])
            if node.module == "shared":
                for alias in node.names:
                    shared_targets.add(f"shared.{alias.name}")
            elif node.module.startswith("shared."):
                shared_targets.add(node.module)
    return roots, shared_targets


def test_dockerfile_copies_only_contracts_subpackage():
    content = DOCKERFILE_PATH.read_text(encoding="utf-8")
    active_lines = [line.strip() for line in content.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert not any(
        re.match(r"^COPY\s+shifter_platform/shared/?\s+/opt/shifter-libs/shared/?$", line) for line in active_lines
    ), "Provisioner Dockerfile must not copy the full shifter_platform/shared package"
    assert any(
        "shifter_platform/shared/__init__.py" in line and "/opt/shifter-libs/shared/__init__.py" in line
        for line in active_lines
    ), "Provisioner Dockerfile must copy shifter_platform/shared/__init__.py"
    assert any(
        "shifter_platform/shared/contracts" in line and "/opt/shifter-libs/shared/contracts" in line
        for line in active_lines
    ), "Provisioner Dockerfile must copy shifter_platform/shared/contracts"


def test_production_locks_exclude_django_and_debugpy():
    forbidden_packages = {"django", "djangorestframework", "debugpy"}
    for lock_name in ("requirements.lock", "requirements-gcp.lock"):
        lock_text = (PROVISIONER_DIR / lock_name).read_text(encoding="utf-8")
        installed = {re.sub(r"[-_.]+", "-", name).lower() for name in _PIN_NAME_RE.findall(lock_text)}
        offending = sorted(installed & forbidden_packages)
        assert not offending, f"{lock_name} must not include {offending}"


def test_provisioner_and_contracts_contain_no_django_or_portal_shared_imports():
    assert CONTRACTS_DIR.is_dir(), "shared/contracts package must exist"
    for root in (PROVISIONER_DIR, CONTRACTS_DIR):
        for py_file in _iter_python_files(root):
            imported_roots, shared_targets = _imported_roots_and_shared_targets(py_file)
            bad_frameworks = sorted(imported_roots & _FORBIDDEN_FRAMEWORKS)
            assert not bad_frameworks, f"{py_file} imports forbidden framework(s): {bad_frameworks}"
            portal_shared = sorted(
                target
                for target in shared_targets
                if target != "shared.contracts" and not target.startswith("shared.contracts.")
            )
            assert not portal_shared, f"{py_file} imports non-contract shared module(s): {portal_shared}"


def test_isolated_shipped_layout_imports_cleanly_without_portal_tree(tmp_path: Path):
    assert CONTRACTS_DIR.is_dir(), "shared/contracts package must exist"
    libs_dir = tmp_path / "shifter-libs"
    (libs_dir / "shared").mkdir(parents=True)
    shutil.copy2(SHARED_DIR / "__init__.py", libs_dir / "shared" / "__init__.py")
    shutil.copytree(CONTRACTS_DIR, libs_dir / "shared" / "contracts")
    shutil.copytree(SHIFTER_DIR / "installation", libs_dir / "installation", symlinks=False)
    shutil.copytree(SHIFTER_DIR / "shifter_adapter_sdk", libs_dir / "shifter_adapter_sdk")

    contract_modules = []
    for py_file in sorted((libs_dir / "shared" / "contracts").rglob("*.py")):
        rel = py_file.relative_to(libs_dir).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        contract_modules.append(".".join(parts))

    probe = (
        "import importlib, sys\n"
        f"mods = {contract_modules!r}\n"
        "for name in mods:\n"
        "    importlib.import_module(name)\n"
        "import main\n"
        "from shared.contracts.schemas import InstanceSpec, NGFWAppSpec, RangeSpec, SubnetSpec\n"
        "assert 'django' not in sys.modules\n"
        "assert 'rest_framework' not in sys.modules\n"
    )
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.pathsep.join([str(PROVISIONER_DIR), str(libs_dir)]),
    }
    result = subprocess.run(  # noqa: S603 — sys.executable with fixed argv, no shell
        [sys.executable, "-S", "-c", f"import site; site.main()\n{probe}"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Isolated import probe failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
