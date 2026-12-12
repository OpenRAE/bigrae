"""Validated provisioner backend selection without configuration-facade imports."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

# Invocation names that signal a dev/test/build tooling context (mirrors
# ``config._runtime_env._TOOLING_INVOKERS`` on the Django side).
_DEV_DEFAULT_TOOLING_INVOKERS = frozenset({"pytest", "mypy", "dmypy"})


def runtime_allows_dev_defaults(env: Mapping[str, str] | None = None) -> bool:
    """Return True when ``CLOUD_PROVIDER`` may fall back to the historical default.

    Mirrors ``config._runtime_env.runtime_allows_dev_defaults`` on the Django
    side exactly, so the provisioner and Django agree on when a missing
    backend selection may default rather than fail closed, without importing
    Django or duplicating a second policy definition here. Note that
    ``ENVIRONMENT=development``/``dev`` is deliberately NOT one of these
    signals: a deployed dev provisioner must still receive ``CLOUD_PROVIDER``
    explicitly (see docs/architecture/root-configured-backend-bundles.md,
    "Runtime Binding").
    """
    source = env if env is not None else os.environ
    return (
        source.get("TESTING") == "1"
        or Path(sys.argv[0]).name in _DEV_DEFAULT_TOOLING_INVOKERS
        or source.get("ENVIRONMENT", "").strip().lower() == "build"
        or source.get("DJANGO_DEBUG", "").strip().lower() == "true"
    )


def resolve_cloud_provider(env: Mapping[str, str] | None = None) -> str:
    """Return the validated active cloud backend for this process (PLAT-2005).

    ``CLOUD_PROVIDER`` is the deploy-time projection of the selected
    installation backend, delivered to every consuming process role (see
    docs/architecture/root-configured-backend-bundles.md, "Runtime Binding").
    This is the provisioner's single resolution point: normalize to
    lowercase and validate against the ``installation`` registry -- the
    single source of truth for supported backends -- rather than re-reading
    the environment with an implicit ``aws`` default at every call site.

    Fails closed with ``CloudProviderNotImplementedError`` when the value is
    missing in a deployed process (the historical ``aws`` default is allowed
    only under ``runtime_allows_dev_defaults``) or names an unsupported backend, so a
    misconfigured deploy cannot silently behave as AWS.
    """
    # Keep registry loading lazy and provider selection free of import-time effects.
    from installation.registry import KNOWN_BACKENDS, get_backend_bundle

    from cloud.exceptions import CloudProviderNotImplementedError

    source = env if env is not None else os.environ
    raw = source.get("CLOUD_PROVIDER", "").strip().lower()
    if not raw:
        if not runtime_allows_dev_defaults(source):
            raise CloudProviderNotImplementedError("")
        raw = "aws"
    if raw not in KNOWN_BACKENDS:
        raise CloudProviderNotImplementedError(raw)
    bundle = get_backend_bundle(raw)
    if bundle is None or not bundle.capabilities:
        raise CloudProviderNotImplementedError(raw)
    return raw
