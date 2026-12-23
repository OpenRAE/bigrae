"""Closed environment contract for the dedicated Keycloak identity provider (#3099).

The dedicated backend selects Keycloak for human login, sessions, and service
proofs together. A missing, mixed, or unsafe value stops the process before any
network access, and no value selects a cloud provider instead.
"""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

KEYCLOAK_PROVIDER = "keycloak"
DEDICATED_BACKEND = "onprem"
CALLBACK_PATH = "/oidc/callback/"
BOOTSTRAP_CALLBACK_PATH = "/oidc/bootstrap/"
_REALM_PATH = re.compile(r"/realms/(?!master$)[a-z][a-z0-9-]{0,62}")
_CLIENT_ID = re.compile(r"[a-z][a-z0-9-]{0,127}")
# Another provider's selector beside Keycloak is a mixed selection.
_FOREIGN_PREFIXES = (
    "AWS_SERVICE_TOKEN_",
    "GCP_SERVICE_TOKEN_",
    "IDENTITY_PLATFORM_PROJECT_ID",
    "IDENTITY_PLATFORM_TENANT_ID",
    "OIDC_AUTH_DOMAIN",
    "OIDC_ISSUER_URL",
    "OIDC_RP_CLIENT_",
)


def _https_url(name: str, value: str, *, path: str = "") -> str:
    """Require one exact lowercase HTTPS origin with the expected path pattern."""
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError:
        port = -1
    origin = f"https://{parts.hostname}" + (f":{port}" if port is not None else "")
    valid = bool(parts.hostname) and port != -1 and value == origin + parts.path
    if not valid or re.fullmatch(path, parts.path) is None:
        raise ImproperlyConfigured(f"{name} must be one exact HTTPS address")
    return value


def _present(name: str, value: str) -> str:
    """Require one value without repeating it in an error."""
    if not value or value != value.strip():
        raise ImproperlyConfigured(f"{name} environment variable is required")
    return value


def _client_id(name: str, value: str) -> str:
    """Require one bounded client identifier."""
    if _CLIENT_ID.fullmatch(value) is None:
        raise ImproperlyConfigured(f"{name} must be one Keycloak client identifier")
    return value


def _token_seconds(value: str) -> int:
    """Require the access token lifetime that the installation contract permits."""
    if not value.isascii() or not value.isdecimal() or not 60 <= int(value) <= 600:
        raise ImproperlyConfigured("KEYCLOAK_ACCESS_TOKEN_SECONDS must be between 60 and 600")
    return int(value)


def require_exact_selection(auth_provider: str, *, debug: bool) -> bool:
    """Return whether Keycloak is selected, and refuse every partial or mixed selection."""
    dedicated = os.environ.get("CLOUD_PROVIDER", "").strip().lower() == DEDICATED_BACKEND
    selected = auth_provider == KEYCLOAK_PROVIDER
    if dedicated != selected:
        raise ImproperlyConfigured("The dedicated backend and Keycloak authentication require each other")
    if selected and debug:
        raise ImproperlyConfigured("Keycloak authentication does not permit development login")
    if selected and any(value and name.startswith(_FOREIGN_PREFIXES) for name, value in os.environ.items()):
        raise ImproperlyConfigured("Keycloak authentication does not permit another provider's settings")
    return selected


def keycloak_settings() -> dict[str, object]:
    """Validate the complete Keycloak environment and return its Django settings."""
    issuer = _https_url("KEYCLOAK_ISSUER", os.environ.get("KEYCLOAK_ISSUER", ""), path=_REALM_PATH.pattern)
    internal = _https_url("KEYCLOAK_INTERNAL_URL", os.environ.get("KEYCLOAK_INTERNAL_URL", ""))
    portal = _https_url("KEYCLOAK_PORTAL_URL", os.environ.get("KEYCLOAK_PORTAL_URL", ""))
    audience = _https_url("KEYCLOAK_SERVICE_AUDIENCE", os.environ.get("KEYCLOAK_SERVICE_AUDIENCE", ""), path="/api")
    ca_file = _present("KEYCLOAK_CA_FILE", os.environ.get("KEYCLOAK_CA_FILE", ""))
    if not ca_file.startswith("/"):
        raise ImproperlyConfigured("KEYCLOAK_CA_FILE must be an absolute path")
    browser = _client_id("KEYCLOAK_CLIENT_ID", os.environ.get("KEYCLOAK_CLIENT_ID", ""))
    status = _client_id("KEYCLOAK_STATUS_CLIENT_ID", os.environ.get("KEYCLOAK_STATUS_CLIENT_ID", ""))
    if browser == status:
        raise ImproperlyConfigured("Keycloak browser and status clients must differ")
    browser_secret = _present("KEYCLOAK_CLIENT_SECRET", os.environ.get("KEYCLOAK_CLIENT_SECRET", ""))
    status_secret = _present("KEYCLOAK_STATUS_CLIENT_SECRET", os.environ.get("KEYCLOAK_STATUS_CLIENT_SECRET", ""))
    seconds = _token_seconds(os.environ.get("KEYCLOAK_ACCESS_TOKEN_SECONDS", "300"))
    protocol = f"{urlsplit(issuer).path}/protocol/openid-connect"
    return {
        "KEYCLOAK_ISSUER": issuer,
        "KEYCLOAK_INTERNAL_URL": internal,
        "KEYCLOAK_PORTAL_URL": portal,
        "KEYCLOAK_SERVICE_AUDIENCE": audience,
        "KEYCLOAK_CA_FILE": ca_file,
        "KEYCLOAK_CLIENT_ID": browser,
        "KEYCLOAK_CLIENT_SECRET": browser_secret,
        "KEYCLOAK_STATUS_CLIENT_ID": status,
        "KEYCLOAK_STATUS_CLIENT_SECRET": status_secret,
        "KEYCLOAK_ACCESS_TOKEN_SECONDS": seconds,
        # The protocol classes read these names. Browsers use the public issuer only.
        "OIDC_RP_CLIENT_ID": browser,
        "OIDC_RP_CLIENT_SECRET": browser_secret,
        "OIDC_ISSUER_URL": issuer,
        "OIDC_OP_AUTHORIZATION_ENDPOINT": f"{issuer}/protocol/openid-connect/auth",
        "OIDC_OP_TOKEN_ENDPOINT": f"{internal}{protocol}/token",
        "OIDC_OP_USER_ENDPOINT": f"{internal}{protocol}/userinfo",
        "OIDC_OP_JWKS_ENDPOINT": f"{internal}{protocol}/certs",
    }
