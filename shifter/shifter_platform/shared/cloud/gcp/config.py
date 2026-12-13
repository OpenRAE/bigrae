"""Django-settings bridge for request-adjacent GCP client configuration."""

from __future__ import annotations

from django.conf import settings

from shared.contracts.cloud.gcp.config import DEFAULT_SECRETS_REQUEST_TIMEOUT_SECONDS
from shared.contracts.cloud.gcp.config import secrets_request_timeout as _secrets_request_timeout


def secrets_request_timeout() -> float:
    """Return the bounded per-request timeout (seconds) for Secret Manager calls."""
    timeout = float(getattr(settings, "GCP_SECRETS_REQUEST_TIMEOUT_SECONDS", DEFAULT_SECRETS_REQUEST_TIMEOUT_SECONDS))
    return _secrets_request_timeout(timeout)
