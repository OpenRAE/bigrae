"""Tests for the cms package import boundary (ADR-001, ADR-001-R6)."""

import subprocess
import sys
from pathlib import Path
from types import ModuleType

import cms

_PLATFORM_ROOT = Path(__file__).resolve().parents[2]


class TestCMSExports:
    """The root package exports nothing; ``cms.services`` is the public interface."""

    def test_cms_error_is_exported_by_services(self):
        from cms.exceptions import CMSError as OwnedError
        from cms.services import CMSError

        assert CMSError is OwnedError

    def test_root_package_exports_no_names(self):
        public = {
            name for name, value in vars(cms).items() if not name.startswith("_") and not isinstance(value, ModuleType)
        }

        assert public == set()
        assert not hasattr(cms, "__all__")

    def test_root_package_imports_without_django(self):
        """Django imports ``cms`` before the model registry is ready."""
        probe = "import sys, cms; assert not any(m.startswith('cms.') for m in sys.modules), sorted(sys.modules)"

        result = subprocess.run(  # noqa: S603 -- fixed interpreter and literal probe; no untrusted input
            [sys.executable, "-c", probe], cwd=_PLATFORM_ROOT, capture_output=True, text=True, check=False
        )

        assert result.returncode == 0, result.stderr
