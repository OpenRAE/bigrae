"""Shared client configuration for request-adjacent GCP clients."""

from __future__ import annotations

DEFAULT_SECRETS_REQUEST_TIMEOUT_SECONDS = 5.0


def secrets_request_timeout(timeout: float = DEFAULT_SECRETS_REQUEST_TIMEOUT_SECONDS) -> float:
    """Return the bounded per-request timeout (seconds) for Secret Manager calls."""
    return max(1.0, float(timeout))
