"""Guacamole client construction, below session orchestration and authority renewal.

The session launcher, the bootstrap runner, and the authority controller bind
a client here. This module does not import those modules.
"""

from __future__ import annotations

import logging

from django.conf import settings

from mission_control._guacamole_bootstrap_failure import BootstrapFailure
from mission_control.guacamole import GuacamoleClient, GuacamoleClientConfig, get_guacamole_client

# The function moved from ``mission_control.guacamole_session`` and keeps its logger name.
logger = logging.getLogger("mission_control.guacamole_session")

_GUAC_AUTH_NOT_CONFIGURED = "Guacamole JSON auth is not configured"
_GUACAMOLE_BASE_PATH = "/guacamole"


def _bind_guacamole_client(service_name: str, *, require_signing_key: bool = True) -> GuacamoleClient:
    """Bind Guacamole runtime configuration into a client, or raise a 503.

    Runs synchronously on the request thread so a missing signing secret fails
    closed before any bootstrap is enqueued (matching the prior view behaviour).
    Reads the existing ``GUACAMOLE_*`` settings once at this application-service
    edge; the client and its retry loop never read Django settings (issue #993).
    """
    signing_secret = getattr(settings, "GUACAMOLE_JSON_AUTH_SECRET", "")
    if require_signing_key and not signing_secret:
        logger.error("Guacamole JSON auth is not configured")
        raise BootstrapFailure(f"{service_name} service not configured", status_code=503)
    config = GuacamoleClientConfig(
        base_url=getattr(settings, "GUACAMOLE_BASE_URL", _GUACAMOLE_BASE_PATH),
        secret_key=signing_secret,
        api_base_url=getattr(settings, "GUACAMOLE_API_BASE_URL", None),
        retry_attempts=getattr(settings, "GUACAMOLE_TOKEN_RETRY_ATTEMPTS", 3),
        retry_base_delay_ms=getattr(settings, "GUACAMOLE_TOKEN_RETRY_BASE_DELAY_MS", 200),
    )
    return get_guacamole_client(config)
