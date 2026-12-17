"""The runtime import-cycle contract counts implicit parent-package imports (ADR-001-R6)."""

from __future__ import annotations

import importlib.util
import textwrap
from pathlib import Path

import pytest

_SHIFTER_PLATFORM = Path(__file__).resolve().parents[2]


def _load_contracts():
    spec = importlib.util.spec_from_file_location("import_contracts", _SHIFTER_PLATFORM / "scripts/import_contracts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


contracts = _load_contracts()


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source))


def _check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], *, roots=("app",)):
    _write_tree(tmp_path, files)
    monkeypatch.syspath_prepend(str(tmp_path))
    contract = contracts.AcyclicRuntimeImportsContract(
        name="runtime cycles",
        session_options={"root_packages": list(roots)},
        contract_options={"containers": ["app"]},
    )
    return contract.check(graph=None, verbose=False)


def test_explicit_module_cycle_breaks_the_contract(tmp_path, monkeypatch):
    check = _check(
        tmp_path,
        monkeypatch,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.b import B\nA = 1\n",
            "app/b.py": "from app.a import A\nB = 2\n",
        },
    )
    assert not check.kept
    assert check.metadata["cycles"] == [["app.a", "app.b"]]


def test_module_importing_itself_breaks_the_contract(tmp_path, monkeypatch):
    check = _check(
        tmp_path,
        monkeypatch,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.a import A\nA = 1\n",
        },
    )
    assert not check.kept
    assert check.metadata["cycles"] == [["app.a"]]


def test_parent_package_facade_cycle_breaks_the_contract(tmp_path, monkeypatch):
    # app.low imports app.pkg.leaf; Python first runs app/pkg/__init__.py, which
    # imports app.pkg.high, which imports app.low again.
    check = _check(
        tmp_path,
        monkeypatch,
        {
            "app/__init__.py": "",
            "app/low.py": "from app.pkg.leaf import LEAF\n",
            "app/pkg/__init__.py": "from app.pkg.high import HIGH\n",
            "app/pkg/high.py": "from app.low import LEAF as HIGH\n",
            "app/pkg/leaf.py": "LEAF = 1\n",
        },
    )
    assert not check.kept
    assert check.metadata["cycles"] == [["app.low", "app.pkg", "app.pkg.high"]]


def test_direct_self_import_breaks_the_contract(tmp_path, monkeypatch):
    check = _check(
        tmp_path,
        monkeypatch,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.a import A\nA = 1\n",
        },
    )
    assert not check.kept
    assert check.metadata["cycles"] == [["app.a"]]


def test_import_of_an_enclosing_package_child_adds_no_parent_edge(tmp_path, monkeypatch):
    check = _check(
        tmp_path,
        monkeypatch,
        {
            "app/__init__.py": "",
            "app/pkg/__init__.py": "from app.pkg.high import HIGH\n",
            "app/pkg/high.py": "from app.pkg.leaf import LEAF as HIGH\n",
            "app/pkg/leaf.py": "LEAF = 1\n",
        },
    )
    assert check.kept


def test_type_checking_imports_are_not_runtime_edges(tmp_path, monkeypatch):
    check = _check(
        tmp_path,
        monkeypatch,
        {
            "app/__init__.py": "",
            "app/a.py": "from app.b import B\nA = 1\n",
            "app/b.py": ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from app.a import A\nB = 2\n"),
        },
    )
    assert check.kept


def test_cycles_outside_the_containers_are_ignored(tmp_path, monkeypatch):
    check = _check(
        tmp_path,
        monkeypatch,
        {
            "app/__init__.py": "",
            "other/__init__.py": "",
            "other/a.py": "from other.b import B\nA = 1\n",
            "other/b.py": "from other.a import A\nB = 2\n",
        },
        roots=("app", "other"),
    )
    assert check.kept
