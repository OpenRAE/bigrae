"""Shared botocore client configuration for request-adjacent AWS clients."""

from __future__ import annotations

from botocore.config import Config

DEFAULT_SECRETS_CONNECT_TIMEOUT_SECONDS = 2
DEFAULT_SECRETS_READ_TIMEOUT_SECONDS = 5
DEFAULT_SECRETS_MAX_ATTEMPTS = 2


def secrets_client_config(
    *,
    connect_timeout: int = DEFAULT_SECRETS_CONNECT_TIMEOUT_SECONDS,
    read_timeout: int = DEFAULT_SECRETS_READ_TIMEOUT_SECONDS,
    max_attempts: int = DEFAULT_SECRETS_MAX_ATTEMPTS,
) -> Config:
    """Return a botocore ``Config`` with bounded timeouts for Secrets Manager.

    Values are clamped to a sane minimum so a misconfigured ``0`` never disables
    the bound entirely.
    """
    return Config(
        connect_timeout=max(1, int(connect_timeout)),
        read_timeout=max(1, int(read_timeout)),
        retries={"max_attempts": max(1, int(max_attempts)), "mode": "standard"},
    )
