"""Release-gated commands verify the checkout before any repository module runs (#3152)."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import cli
import deploy

BOOTSTRAP_DIR = Path(__file__).resolve().parents[1]
LAUNCHER = BOOTSTRAP_DIR / "verified-deploy.sh"
GATED_COMMANDS = (
    "gcp-deploy",
    "gcp-destroy",
    "gcp-install",
    "onprem-bootstrap",
    "onprem-database",
    "onprem-keycloak",
    "onprem-messaging",
    "onprem-openbao",
    "onprem-range",
    "onprem-storage",
)


@pytest.fixture
def checkout(tmp_path):
    """Return a committed checkout, a marker that its sibling module writes on import, and a release."""
    repo = tmp_path / "checkout"
    modules = repo / "scripts/bootstrap"
    modules.mkdir(parents=True)
    shutil.copy2(BOOTSTRAP_DIR / "deploy.py", modules / "deploy.py")
    marker = tmp_path / "imported.marker"
    sibling = f"from pathlib import Path\nPath({str(marker)!r}).touch()\nraise SystemExit(7)\n"
    (modules / "aws_rollout.py").write_text(sibling, encoding="utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "release", "--no-gpg-sign"], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    release = tmp_path / "release"
    release.mkdir()
    (release / "onprem-release.json").write_text(json.dumps({"source_revision": head}), encoding="utf-8")
    return repo, marker, release


def _run(argv, **extra_env):
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "BIGRAE_SOURCE_REVISION")}
    env |= {"BIGRAE_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1", **extra_env}
    return subprocess.run([str(item) for item in argv], env=env, capture_output=True, text=True, check=False)


def _direct(repo, *args):
    return [sys.executable, repo / "scripts/bootstrap/deploy.py", *args]


def _launcher(repo, release, command):
    if command.startswith("onprem-"):
        return [LAUNCHER, "--repo", repo, command, "--release", release]
    return [LAUNCHER, "--repo", repo, command, "--release-manifest", release / "onprem-release.json"]


@pytest.mark.parametrize("arguments", [(), ("--help",), ("-h",)], ids=["run", "help", "short-help"])
@pytest.mark.parametrize("command", GATED_COMMANDS)
def test_modified_checkout_stops_before_repository_imports(checkout, command, arguments):
    repo, marker, _ = checkout
    with (repo / "scripts/bootstrap/aws_rollout.py").open("a", encoding="utf-8") as module:
        module.write("# local change\n")

    result = _run(_direct(repo, command, *arguments))

    assert (result.returncode, marker.exists()) == (1, False), result.stderr
    assert "local changes" in result.stderr


@pytest.mark.parametrize("arguments", [(), ("--help",)], ids=["run", "help"])
@pytest.mark.parametrize("command", GATED_COMMANDS)
def test_caller_pythonpath_stops_before_repository_imports(checkout, tmp_path, command, arguments):
    repo, marker, _ = checkout

    result = _run(_direct(repo, command, *arguments), PYTHONPATH=str(tmp_path / "untrusted"))

    assert (result.returncode, marker.exists()) == (1, False), result.stderr
    assert "PYTHONPATH" in result.stderr


@pytest.mark.parametrize("command", GATED_COMMANDS)
def test_unmodified_checkout_passes_both_gates(checkout, command):
    repo, marker, release = checkout

    for argv in (_direct(repo, command, "--help"), _launcher(repo, release, command)):
        marker.unlink(missing_ok=True)
        result = _run(argv)
        assert (result.returncode, marker.exists()) == (7, True), result.stderr


@pytest.mark.parametrize("command", GATED_COMMANDS)
def test_launcher_stops_on_a_modified_checkout(checkout, command):
    repo, marker, release = checkout
    (repo / "scripts/bootstrap/untracked.py").touch()

    result = _run(_launcher(repo, release, command))

    assert (result.returncode, marker.exists()) == (1, False), result.stderr
    assert "untracked files" in result.stderr


def test_gated_commands_are_registered_and_cover_every_onprem_command():
    subparsers = next(
        action for action in cli._build_parser()._actions if isinstance(action, argparse._SubParsersAction)
    )
    registered = set(subparsers.choices)

    assert frozenset(GATED_COMMANDS) == deploy._RELEASE_GATED_COMMANDS
    assert registered >= deploy._RELEASE_GATED_COMMANDS
    assert {name for name in registered if name.startswith("onprem-")} <= deploy._RELEASE_GATED_COMMANDS
