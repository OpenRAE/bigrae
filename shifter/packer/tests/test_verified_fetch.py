"""The Linux bakes keep a download only when its pinned digest or key matches (#3063).

The tests source scripts/common/verified-fetch.sh in bash. A stand-in for curl
serves fixture files; sha256sum and gpg are the real tools.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PACKER_DIR = Path(__file__).parent.parent
HELPER = PACKER_DIR / "scripts" / "common" / "verified-fetch.sh"
BASH = shutil.which("bash")
GPG = shutil.which("gpg")

CURL = """#!/bin/bash
out=""; url=""
while [[ $# -gt 0 ]]; do
  case "$1" in -o) out="$2"; shift 2 ;; -*) shift ;; *) url="$1"; shift ;; esac
done
printf '%s\\n' "${url}" >> "${CALL_LOG}"
[[ -f "${FIXTURES}/${url##*/}" ]] || exit 22
cp "${FIXTURES}/${url##*/}" "${out}"
"""


def _gpg(home: Path, *args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(  # noqa: S603  # resolved gpg, test-owned home directory
        [GPG, "--homedir", str(home), "--batch", *args],
        input=stdin,
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout


def _primary_fingerprints(keyring: bytes, home: Path) -> list[str]:
    listing = _gpg(home, "--with-colons", "--show-keys", stdin=keyring).decode()
    fingerprints, want = [], False
    for line in listing.splitlines():
        fields = line.split(":")
        if fields[0] == "pub":
            want = True
        elif fields[0] == "fpr" and want:
            fingerprints.append(fields[9])
            want = False
    return fingerprints


@pytest.fixture(scope="module")
def signing_keys(tmp_path_factory):
    """Three real OpenPGP keys: two the bake trusts and one it does not."""
    if not GPG:
        pytest.skip("gpg is not installed")
    home = tmp_path_factory.mktemp("gnupg")
    home.chmod(0o700)
    keys = {}
    for name in ("archive", "previous", "intruder"):
        _gpg(home, "--passphrase", "", "--quick-gen-key", f"{name} <{name}@example.test>", "ed25519", "sign", "1d")
        exported = _gpg(home, "--export", f"{name}@example.test")
        keys[name] = (exported, _primary_fingerprints(exported, home)[0])
    yield keys
    subprocess.run([shutil.which("gpgconf") or "gpgconf", "--homedir", str(home), "--kill", "all"], check=False)  # noqa: S603


@pytest.fixture
def helper(tmp_path):
    if not BASH:
        pytest.skip("bash is not installed")
    bin_dir, fixtures = tmp_path / "bin", tmp_path / "fixtures"
    bin_dir.mkdir()
    fixtures.mkdir()
    (bin_dir / "curl").write_text(CURL)
    (bin_dir / "curl").chmod(0o700)
    log = tmp_path / "calls.log"
    log.touch()

    def run(command: str):
        result = subprocess.run(  # noqa: S603  # checked-in helper with a local curl stand-in
            [BASH, "-c", f'set -euo pipefail; source "{HELPER}"; {command}'],
            env={
                "PATH": f"{bin_dir}{os.pathsep}{os.defpath}",
                "CALL_LOG": str(log),
                "FIXTURES": str(fixtures),
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path),
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return result, log.read_text().splitlines()

    run.fixtures = fixtures
    run.root = tmp_path
    return run


def test_fetch_keeps_a_file_with_the_pinned_digest(helper):
    (helper.fixtures / "agent.deb").write_bytes(b"package bytes")
    digest = hashlib.sha256(b"package bytes").hexdigest()
    out = helper.root / "agent.deb"
    result, calls = helper(f'fetch_verified https://downloads.example/v1/agent.deb {digest} "{out}"')
    assert result.returncode == 0, result.stderr
    assert calls == ["https://downloads.example/v1/agent.deb"]
    assert out.read_bytes() == b"package bytes"


def test_fetch_removes_a_changed_file_and_stops_the_script(helper):
    (helper.fixtures / "agent.deb").write_bytes(b"changed bytes")
    out = helper.root / "agent.deb"
    result, _ = helper(f'fetch_verified https://downloads.example/v1/agent.deb {"0" * 64} "{out}"; echo after')
    assert result.returncode != 0
    assert "does not match SHA-256" in result.stderr
    assert "after" not in result.stdout
    assert not out.exists()


def test_fetch_stops_when_the_download_fails(helper):
    out = helper.root / "agent.deb"
    result, _ = helper(f'fetch_verified https://downloads.example/missing.deb {"0" * 64} "{out}"; echo after')
    assert result.returncode != 0
    assert "after" not in result.stdout


def test_key_install_keeps_only_the_pinned_primary_keys(helper, signing_keys, tmp_path):
    archive, previous, intruder = (signing_keys[name] for name in ("archive", "previous", "intruder"))
    (helper.fixtures / "archive-keyring.gpg").write_bytes(archive[0] + previous[0] + intruder[0])
    keyring = helper.root / "archive.gpg"
    result, calls = helper(
        f'install_apt_key https://keys.example/archive-keyring.gpg "{keyring}" {archive[1]} {previous[1]}'
    )
    assert result.returncode == 0, result.stderr
    assert calls == ["https://keys.example/archive-keyring.gpg"]
    home = tmp_path / "inspect"
    home.mkdir(mode=0o700)
    assert sorted(_primary_fingerprints(keyring.read_bytes(), home)) == sorted([archive[1], previous[1]])
    assert oct(keyring.stat().st_mode & 0o777) == "0o644"


@pytest.mark.parametrize("served", ["intruder", "none"])
def test_key_install_writes_nothing_without_the_pinned_key(helper, signing_keys, served):
    archive, intruder = signing_keys["archive"], signing_keys["intruder"]
    (helper.fixtures / "archive-keyring.gpg").write_bytes(intruder[0] if served == "intruder" else b"not a key")
    keyring = helper.root / "archive.gpg"
    result, _ = helper(f'install_apt_key https://keys.example/archive-keyring.gpg "{keyring}" {archive[1]}; echo after')
    assert result.returncode != 0
    assert f"does not hold the key {archive[1]}" in result.stderr
    assert "after" not in result.stdout
    assert not keyring.exists()


def test_key_install_needs_a_fingerprint(helper):
    keyring = helper.root / "archive.gpg"
    result, calls = helper(f'install_apt_key https://keys.example/archive-keyring.gpg "{keyring}"')
    assert result.returncode != 0
    assert calls == []
    assert not keyring.exists()


def test_key_install_leaves_no_working_directory(helper, signing_keys):
    archive = signing_keys["archive"]
    (helper.fixtures / "archive-keyring.gpg").write_bytes(archive[0])
    before = set(helper.root.iterdir())
    keyring = helper.root / "archive.gpg"
    result, _ = helper(f'install_apt_key https://keys.example/archive-keyring.gpg "{keyring}" {archive[1]}')
    assert result.returncode == 0, result.stderr
    assert set(helper.root.iterdir()) - before == {keyring}
