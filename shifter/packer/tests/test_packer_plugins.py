"""Packer plugins come only from archives whose SHA-256 is committed (#3063).

The tests run scripts/bake/install-packer-plugins.sh with a stand-in for curl that
serves a fixture archive, and a stand-in for packer that records the install.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import zipfile
from pathlib import Path

import hcl2
import pytest

PACKER_DIR = Path(__file__).parent.parent
SCRIPT = PACKER_DIR / "scripts" / "bake" / "install-packer-plugins.sh"
LOCK = PACKER_DIR / "packer-plugins.lock"
BASH = shutil.which("bash")

CURL = """#!/bin/bash
# Serve the fixture archive named by the URL's last path segment.
out=""; url=""
while [[ $# -gt 0 ]]; do
  case "$1" in -o) out="$2"; shift 2 ;; -*) shift ;; *) url="$1"; shift ;; esac
done
printf '%s\\n' "${url}" >> "${CALL_LOG}"
cp "${FIXTURES}/${url##*/}" "${out}"
"""
PACKER = """#!/bin/bash
printf 'packer %s\\n' "$*" >> "${CALL_LOG}"
path=""
while [[ $# -gt 0 ]]; do
  case "$1" in -path) path="$2"; shift 2 ;; *) shift ;; esac
done
cp "${path}" "${INSTALLED}/$(basename "${path}")"
"""


def _lock_entries(text: str) -> dict[str, tuple[str, str]]:
    entries = {}
    for line in text.splitlines():
        fields = line.split()
        if fields and not fields[0].startswith("#"):
            entries[fields[0]] = (fields[1], fields[2])
    return entries


@pytest.fixture
def install(tmp_path):
    if not BASH or platform.system() != "Linux" or platform.machine() != "x86_64":
        pytest.skip("the installer pins linux_amd64 archives")
    bin_dir, fixtures, installed = tmp_path / "bin", tmp_path / "fixtures", tmp_path / "installed"
    for directory in (bin_dir, fixtures, installed):
        directory.mkdir()
    for name, body in (("curl", CURL), ("packer", PACKER)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o700)
    log = tmp_path / "calls.log"
    log.touch()

    def archive(name: str, version: str) -> str:
        """Write a release archive fixture; return its SHA-256."""
        path = fixtures / f"packer-plugin-{name}_{version}_linux_amd64.zip"
        with zipfile.ZipFile(path, "w") as zipped:
            zipped.writestr("LICENSE.txt", "license\n")
            zipped.writestr(f"packer-plugin-{name}_v{version}_x5.0_linux_amd64", f"{name} {version} binary\n")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def run(lock_text: str):
        lock = tmp_path / "packer-plugins.lock"
        lock.write_text(lock_text)
        result = subprocess.run(  # noqa: S603  # checked-in build script with local stand-ins
            [BASH, str(SCRIPT), str(lock)],
            env={
                "PATH": f"{bin_dir}{os.pathsep}{os.defpath}",
                "CALL_LOG": str(log),
                "FIXTURES": str(fixtures),
                "INSTALLED": str(installed),
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return result, log.read_text().splitlines(), installed

    run.archive = archive
    return run


def test_matching_archive_installs_its_plugin_binary(install):
    sha = install.archive("amazon", "1.8.4")
    result, calls, installed = install(f"# comment\ngithub.com/hashicorp/amazon 1.8.4 {sha}\n")
    assert result.returncode == 0, result.stderr
    assert (
        calls[0]
        == "https://releases.hashicorp.com/packer-plugin-amazon/1.8.4/packer-plugin-amazon_1.8.4_linux_amd64.zip"
    )
    assert calls[1].startswith("packer plugins install -force -path ")
    assert calls[1].endswith("packer-plugin-amazon_v1.8.4_x5.0_linux_amd64 github.com/hashicorp/amazon")
    binary = installed / "packer-plugin-amazon_v1.8.4_x5.0_linux_amd64"
    assert binary.read_text() == "amazon 1.8.4 binary\n"


def test_changed_archive_is_not_installed(install):
    install.archive("amazon", "1.8.4")
    result, calls, installed = install(f"github.com/hashicorp/amazon 1.8.4 {'0' * 64}\n")
    assert result.returncode != 0
    assert "does not match its SHA-256" in result.stderr
    assert [call for call in calls if call.startswith("packer ")] == []
    assert list(installed.iterdir()) == []


def test_a_bad_entry_stops_before_later_plugins(install):
    good = install.archive("googlecompute", "1.2.9")
    result, calls, _ = install(
        f"github.com/hashicorp/amazon latest {good}\ngithub.com/hashicorp/googlecompute 1.2.9 {good}\n"
    )
    assert result.returncode != 0
    assert calls == []


def test_an_empty_lock_fails(install):
    result, _, _ = install("# no plugins\n")
    assert result.returncode != 0


@pytest.mark.parametrize(
    "template",
    [PACKER_DIR / "kali.pkr.hcl", PACKER_DIR / "gcp" / "packer.pkr.hcl"],
    ids=["aws", "gcp"],
)
def test_templates_require_exactly_the_locked_plugin_versions(template):
    locked = _lock_entries(LOCK.read_text())
    required = [
        plugin
        for block in hcl2.loads(template.read_text()).get("packer", [])
        for plugins in block.get("required_plugins", [])
        for name, plugin in plugins.items()
        if not name.startswith("__")
    ]
    assert required
    for plugin in required:
        source = plugin["source"].strip('"')
        assert plugin["version"].strip('"') == f"= {locked[source][0]}"
