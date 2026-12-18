#!/usr/bin/env -S python3 -P
"""Compatibility facade and executable entrypoint for the Shifter deployment CLI."""

from __future__ import annotations

import sys

# Strip CWD and the checkout script directory before importing any standard-library module so an
# untracked file under scripts/bootstrap (such as json.py) cannot shadow stdlib even without -P.
_RAW_SCRIPT_DIR = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
sys.path[:] = [entry for entry in sys.path if entry not in ("", ".", _RAW_SCRIPT_DIR)]

import argparse  # noqa: E402
import functools  # noqa: E402
import getpass  # noqa: E402
import importlib.util  # noqa: E402
import inspect  # noqa: E402
import ipaddress  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402  # nosec B404
import tempfile  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from collections.abc import Callable  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from pathlib import Path  # noqa: E402
from textwrap import dedent  # noqa: E402
from types import ModuleType  # noqa: E402
from typing import Any as TypingAny  # noqa: E402
from typing import cast  # noqa: E402
from urllib import error as urllib_error  # noqa: E402
from urllib import parse as urllib_parse  # noqa: E402
from urllib import request as urllib_request  # noqa: E402

_RELEASE_GATED_COMMANDS = frozenset({"gcp-deploy", "gcp-destroy", "onprem-foundation", "onprem-openbao"})
_PREIMPORT_CACHE_DIRS = frozenset({".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis"})
_PREIMPORT_UNSAFE_SUFFIXES = (
    ".py",
    ".pth",
    ".so",
    ".dll",
    ".dylib",
    ".tf",
    ".tfvars",
    ".yaml",
    ".yml",
    ".json",
    ".sh",
    ".j2",
    ".tpl",
)


def _preimport_unsafe_ignored(lines: list[str]) -> bool:
    """Return True when gitignored checkout paths contain importable code or deployment templates."""
    for entry in (raw.strip() for raw in lines if raw.strip()):
        parts = Path(entry).parts
        if any(part in _PREIMPORT_CACHE_DIRS for part in parts):
            continue
        if (entry.endswith(".pyc") and "__pycache__" not in parts) or entry.endswith(_PREIMPORT_UNSAFE_SUFFIXES):
            return True
    return False


def _preimport_manifest_revision(command: str, argv: list[str]) -> str | None:
    """Extract source_revision from the CLI release manifest before importing repository modules."""
    is_onprem = command.startswith("onprem-")
    flag = "--release" if is_onprem else "--release-manifest"
    raw = next(
        (
            argv[idx + 1] if tok == flag and idx + 1 < len(argv) else tok.split("=", 1)[1]
            for idx, tok in enumerate(argv)
            if (tok == flag and idx + 1 < len(argv)) or tok.startswith(flag + "=")
        ),
        "" if is_onprem else os.environ.get("BIGRAE_RELEASE_MANIFEST", "").strip(),
    )
    candidate = (Path(raw) / "onprem-release.json" if is_onprem else Path(raw)) if raw else None
    if candidate is None or not candidate.is_file():
        return None
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rev = data.get("source_revision") if isinstance(data, dict) else None
    return rev if isinstance(rev, str) and rev else None


def _preimport_sealed_revision(repo_root: Path, embedded: str) -> bool:
    """Verify a read-only non-Git sealed deployer root before importing repository modules."""
    git_marker, manifest_path = repo_root / ".git", repo_root / "release.json"
    if (
        re.fullmatch(r"[0-9a-f]{40}", embedded) is None
        or git_marker.exists()
        or git_marker.is_symlink()
        or os.access(repo_root, os.W_OK)
        or not manifest_path.is_file()
        or manifest_path.is_symlink()
        or os.access(manifest_path, os.W_OK)
    ):
        return False
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("source_revision") == embedded


def _fail_preimport(message: str) -> None:
    """Write a pre-import refusal message and terminate before importing repository modules."""
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def _verify_checkout_before_repo_imports(argv: list[str], repo_root: Path) -> None:
    """Fail closed before importing checkout Python modules for privileged release-gated subcommands."""
    command = next((token for token in argv if not token.startswith("-")), "")
    if command not in _RELEASE_GATED_COMMANDS or "-h" in argv or "--help" in argv:
        return
    if os.environ.get("PYTHONPATH", "").strip():
        _fail_preimport("Refusing release-gated deployment with caller-supplied PYTHONPATH")
    embedded = os.environ.get("BIGRAE_SOURCE_REVISION", "").strip()
    if embedded:
        if not _preimport_sealed_revision(repo_root, embedded):
            _fail_preimport("Refusing BIGRAE_SOURCE_REVISION outside a read-only sealed deployer image")
        revision = embedded
    else:
        git = shutil.which("git")
        if git is None:
            _fail_preimport("Release-gated checkout execution requires git to verify an unmodified tree")

        def run_git(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run([git, "-C", str(repo_root), *args], capture_output=True, text=True, check=False)  # nosec B603

        head = run_git("rev-parse", "--verify", "HEAD")
        status = run_git("status", "--porcelain", "--untracked-files=all")
        ignored = run_git("ls-files", "--others", "-i", "--exclude-standard", "--", "scripts", "platform", "shifter")
        if (
            any(r.returncode != 0 for r in (head, status, ignored))
            or status.stdout.strip()
            or _preimport_unsafe_ignored(ignored.stdout.splitlines())
        ):
            _fail_preimport("the deploy tooling has local changes or untracked files; run unmodified release tooling")
        revision = head.stdout.strip()
    expected = _preimport_manifest_revision(command, argv)
    if (
        expected is not None
        and revision != expected
        and not (command == "gcp-deploy" and "--allow-unreleased-tooling" in argv)
    ):
        _fail_preimport("the deploy tooling revision does not match the release manifest source_revision")


_RESOLVED_BOOTSTRAP_DIR = str(Path(__file__).resolve().parent)
if __name__ == "__main__":
    _verify_checkout_before_repo_imports(sys.argv[1:], Path(__file__).resolve().parents[2])
if _RESOLVED_BOOTSTRAP_DIR not in sys.path:
    sys.path.append(_RESOLVED_BOOTSTRAP_DIR)

import aws_rollout as _aws_rollout  # noqa: E402
import bootstrap_core as _bootstrap_core  # noqa: E402
import cli as _cli  # noqa: E402
import gcp_control_plane as _gcp_control_plane  # noqa: E402
import gdc_cluster as _gdc_cluster  # noqa: E402
import preflight as _preflight  # noqa: E402

_OWNING_MODULES: tuple[ModuleType, ...] = (
    _aws_rollout,
    _gdc_cluster,
    _gcp_control_plane,
    _preflight,
    _cli,
)
_SYNC_MODULES: tuple[ModuleType, ...] = (_bootstrap_core, *_OWNING_MODULES)
_ORIGINAL_EXPORTS: dict[str, tuple[ModuleType, object]] = {}
_THIS_MODULE = sys.modules[__name__]
# Module CLI entrypoints (``if __name__ == "__main__"`` targets) are per-module, not shared
# helpers: cli.main and preflight.main are distinct functions. They must not be recorded as
# facade exports, because _sync_modules would then propagate one across every module that has a
# ``main`` and clobber another module's entrypoint (#1828). deploy.main is built explicitly.
_ENTRYPOINT_NAMES: frozenset[str] = frozenset({"main"})
_COMPAT_EXPORTS: dict[str, object] = {
    "Any": TypingAny,
    "Path": Path,
    "argparse": argparse,
    "contextmanager": contextmanager,
    "dataclass": dataclass,
    "dedent": dedent,
    "getpass": getpass,
    "importlib": importlib,
    "ipaddress": ipaddress,
    "json": json,
    "os": os,
    "re": re,
    "shutil": shutil,
    "subprocess": subprocess,
    "sys": sys,
    "tempfile": tempfile,
    "time": time,
    "urllib_error": urllib_error,
    "urllib_parse": urllib_parse,
    "urllib_request": urllib_request,
    "uuid": uuid,
}


def _copy_core_exports() -> None:
    """Expose bootstrap_core names through the legacy deploy module."""
    for name, value in _bootstrap_core.__dict__.items():
        if name.startswith("__"):
            continue
        _ORIGINAL_EXPORTS[name] = (_bootstrap_core, value)
        if inspect.isfunction(value):
            globals()[name] = _make_facade(name, _bootstrap_core, value)
        else:
            globals()[name] = value


def _should_export_from_owner(name: str, value: object, module: ModuleType) -> bool:
    """Return True for definitions owned by the delegated module."""
    if name.startswith("__"):
        return False
    if name in _ENTRYPOINT_NAMES:
        return False
    owner = getattr(value, "__module__", None)
    return owner == module.__name__


def _make_facade(name: str, module: ModuleType, original: Callable[..., object]) -> Callable[..., object]:
    """Build a wrapper that syncs monkeypatchable globals before delegation."""

    @functools.wraps(original)
    def facade(*args: object, **kwargs: object) -> object:
        """Delegate one legacy deploy export after syncing patched globals."""
        _sync_modules()
        return getattr(module, name)(*args, **kwargs)

    facade.__module__ = __name__
    facade._facade_original = original  # type: ignore[attr-defined]
    return facade


def _copy_owner_exports() -> None:
    """Expose functions/classes owned by the focused bootstrap modules."""
    for module in _OWNING_MODULES:
        for name, value in module.__dict__.items():
            if not _should_export_from_owner(name, value, module):
                continue
            _ORIGINAL_EXPORTS[name] = (module, value)
            if inspect.isfunction(value):
                globals()[name] = _make_facade(name, module, value)
            else:
                globals()[name] = value


def _copy_compat_exports() -> None:
    """Expose legacy imported modules and aliases expected by old tests/users."""
    for name, value in _COMPAT_EXPORTS.items():
        _ORIGINAL_EXPORTS[name] = (_THIS_MODULE, value)
        globals()[name] = value


def _unwrapped_export(current: object, original: object) -> object:
    """Return the original callable when the deploy facade was not patched."""
    if getattr(current, "_facade_original", None) is original:
        return original
    return current


def _sync_modules() -> None:
    """Propagate deploy-module monkeypatches into the delegated modules.

    Entrypoint names in ``_ENTRYPOINT_NAMES`` are excluded (see ``_copy_owner_exports``): a
    per-module ``main`` is a distinct CLI entrypoint, not a shared helper, so it is never
    recorded as an export and never propagated across modules.
    """
    for name, (_owner, original) in _ORIGINAL_EXPORTS.items():
        value = _unwrapped_export(globals().get(name, original), original)
        for module in _SYNC_MODULES:
            if hasattr(module, name):
                setattr(module, name, value)


_copy_core_exports()
_copy_owner_exports()
_copy_compat_exports()
# deploy.main is the top-level CLI entrypoint and delegates to cli.main. It is built here
# explicitly rather than through _copy_owner_exports (which excludes _ENTRYPOINT_NAMES), so a
# per-module ``main`` is never a synced export and can never clobber another module's distinct
# entrypoint such as preflight.main (#1828). The facade still syncs shared helpers before it runs.
main: Callable[..., object] = cast(Callable[..., object], _make_facade("main", _cli, _cli.main))


if __name__ == "__main__":
    main()
