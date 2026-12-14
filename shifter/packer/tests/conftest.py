"""Pytest configuration for Packer tests."""

import os
import shutil

import pytest


@pytest.fixture(scope="session")
def packer_bin() -> str:
    """Return the Packer executable. CI must supply it; a local run without it skips."""
    path = shutil.which("packer")
    if path:
        return path
    if os.environ.get("CI") == "true":
        pytest.fail("Packer is required in CI; the Packer validation checks cannot be skipped there.")
    pytest.skip("Packer not installed")


@pytest.fixture(scope="session")
def pwsh_bin() -> str:
    """Return PowerShell 7. CI must supply it; a local run without it skips."""
    path = shutil.which("pwsh")
    if path:
        return path
    if os.environ.get("CI") == "true":
        pytest.fail("PowerShell 7 is required in CI; the Windows script checks cannot be skipped there.")
    pytest.skip("PowerShell 7 not installed")
