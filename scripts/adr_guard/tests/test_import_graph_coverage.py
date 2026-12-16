"""Tests for the Import Linter graph coverage check (#2879)."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "adr_guard.py"
SPEC = importlib.util.spec_from_file_location("adr_guard", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
ADR_GUARD = importlib.util.module_from_spec(SPEC)
sys.modules["adr_guard"] = ADR_GUARD
SPEC.loader.exec_module(ADR_GUARD)

PLATFORM = "shifter/shifter_platform"
PACKER = "shifter/packer"


def _write(root: Path, rel: str, text: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _repo(root: Path) -> None:
    """Write a clean tree: each configuration names one regular root package."""
    _write(root, ".importlinter", "[importlinter]\nroot_packages =\n    cms\n")
    _write(root, f"{PLATFORM}/cms/__init__.py")
    _write(root, f"{PLATFORM}/cms/services/__init__.py")
    _write(root, f"{PLATFORM}/cms/services/api.py")
    _write(root, f"{PACKER}/.importlinter", "[importlinter]\nroot_packages = preparation\n")
    _write(root, f"{PACKER}/preparation/__init__.py")
    _write(root, f"{PACKER}/preparation/worker.py")


def _check(root: Path, files: list[str] | None = None) -> list:
    return ADR_GUARD.check_import_graph_coverage(root, files)


class ImportGraphCoverageTests(unittest.TestCase):
    def test_clean_tree_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _repo(root)
            self.assertEqual(_check(root), [])

    def test_namespace_directory_with_forbidden_import_fails_in_each_scope(self) -> None:
        cases = (
            (f"{PLATFORM}/cms/hidden", "views.py", "from ctf.models import Event\n", "ADR-001-R1"),
            (f"{PACKER}/preparation/hidden", "run.py", "import raes_runtime\n", "ADR-031-R1"),
        )
        for directory, name, source, rule_id in cases:
            module = f"{directory}/{name}"
            with self.subTest(module=module), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _repo(root)
                _write(root, module, source)
                violations = _check(root)
                self.assertEqual([(item.rule_id, item.path) for item in violations], [(rule_id, directory)])
                self.assertIn("1 importable module(s)", violations[0].message)

    def test_nested_namespace_directories_each_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _repo(root)
            _write(root, f"{PLATFORM}/cms/outer/inner/__init__.py")
            _write(root, f"{PLATFORM}/cms/outer/inner/mod.py")
            paths = [item.path for item in _check(root)]
            self.assertEqual(paths, [f"{PLATFORM}/cms/outer"])

    def test_non_identifier_names_are_not_importable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _repo(root)
            _write(root, f"{PACKER}/preparation/contexts/http-smoke/server.py", "import raes_runtime\n")
            _write(root, f"{PLATFORM}/cms/.venv/lib/site.py")
            _write(root, f"{PLATFORM}/cms/services/build-step.py")
            self.assertEqual(_check(root), [])

    def test_invalid_configuration_fails_closed(self) -> None:
        cases = {
            "missing": None,
            "no roots": "[importlinter]\nroot_packages =\n",
            "not ini": "root_packages = cms\n",
            "no directory": "[importlinter]\nroot_packages = gone\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _repo(root)
                if text is None:
                    (root / ".importlinter").unlink()
                else:
                    _write(root, ".importlinter", text)
                violations = _check(root)
                self.assertEqual([item.path for item in violations], [".importlinter"])

    def test_changed_files_select_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _repo(root)
            _write(root, f"{PACKER}/preparation/hidden/run.py")
            self.assertEqual(_check(root, ["docs/readme.md"]), [])
            self.assertEqual(_check(root, [f"{PLATFORM}/cms/services/api.py"]), [])
            self.assertEqual(len(_check(root, [f"{PACKER}/preparation/hidden/run.py"])), 1)
            self.assertEqual(len(_check(root, [f"{PACKER}/.importlinter"])), 1)

    def test_real_repository_passes(self) -> None:
        self.assertEqual(_check(ADR_GUARD.REPO_ROOT), [])


if __name__ == "__main__":
    unittest.main()
