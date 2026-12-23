"""Bounded Keycloak evidence: signing keys, human and service tokens, and live status (#3099).

Every request goes to the one configured internal origin with verified TLS, no
redirect, no proxy, a timeout, and a size limit. A token never selects a key
address, and a failure never selects another verifier.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

import jwt
import requests
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from django.conf import settings

from config._keycloak_settings import DEDICATED_BACKEND, KEYCLOAK_PROVIDER

ASSURANCE_LEVEL = "bigrae-mfa"
_ALGORITHM = "RS256"
_DENIED = "Identity evidence denied"
_UNAVAILABLE = "Identity provider unavailable"
_MAX_TOKEN_BYTES = 16_384
_MAX_RESPONSE_BYTES = 1_048_576
_CONNECT_SECONDS = 3
_READ_SECONDS = 5
_TOTAL_SECONDS = 10
_LEEWAY_SECONDS = 10
_KEY_SECONDS = 300
_KEY_REFRESH_SECONDS = 30
_MAX_KEYS = 16
_STATUS_TOKEN_MARGIN_SECONDS = 30
_monotonic = time.monotonic


class KeycloakDenied(ValueError):
    """The presented evidence does not match this installation."""


class KeycloakUnavailable(ValueError):
    """Keycloak gave no usable answer, so the operation is refused."""


@dataclass(frozen=True)
class RealmSettings:
    """The complete fixed realm selection of one process."""

    issuer: str
    internal_url: str
    portal_url: str
    ca_file: str
    client_id: str
    client_secret: str = field(repr=False)
    status_client_id: str
    status_client_secret: str = field(repr=False)
    service_audience: str
    access_token_seconds: int

    @property
    def realm(self) -> str:
        """Return the realm name from the exact issuer."""
        return self.issuer.rsplit("/", 1)[1]

    def protocol(self, endpoint: str) -> str:
        """Return one internal protocol address."""
        return f"{self.internal_url}{urlsplit(self.issuer).path}/protocol/openid-connect/{endpoint}"

    def user(self, subject: str, suffix: str = "") -> str:
        """Return one internal read-only status address."""
        return f"{self.internal_url}/admin/realms/{self.realm}/users/{quote(subject, safe='')}{suffix}"


def keycloak_selected() -> bool:
    """Return whether any part of the dedicated identity selection is active."""
    return _setting("AUTH_PROVIDER") == KEYCLOAK_PROVIDER or _setting("CLOUD_PROVIDER") == DEDICATED_BACKEND


def _setting(name: str) -> str:
    """Return one setting as text, and empty text for an absent value."""
    return str(getattr(settings, name, "") or "")


def realm_settings() -> RealmSettings:
    """Return the realm selection, or refuse a partial or mixed one before network access."""
    values = {
        name: _setting(f"KEYCLOAK_{name.upper()}")
        for name in (
            "issuer",
            "internal_url",
            "portal_url",
            "ca_file",
            "client_id",
            "client_secret",
            "status_client_id",
            "status_client_secret",
            "service_audience",
        )
    }
    exact = _setting("AUTH_PROVIDER") == KEYCLOAK_PROVIDER and _setting("CLOUD_PROVIDER") == DEDICATED_BACKEND
    if not exact or not all(values.values()):
        raise KeycloakUnavailable(_UNAVAILABLE)
    return RealmSettings(**values, access_token_seconds=int(settings.KEYCLOAK_ACCESS_TOKEN_SECONDS))


def _bounded_body(response: requests.Response, deadline: float) -> bytes:
    """Read one response body within the size and time limits."""
    body = b""
    for chunk in response.iter_content(65_536):
        body += chunk
        if len(body) > _MAX_RESPONSE_BYTES or time.monotonic() > deadline:
            raise KeycloakUnavailable(_UNAVAILABLE)
    return body


def _exchange(
    realm: RealmSettings,
    method: str,
    url: str,
    *,
    form: Mapping[str, str] | None = None,
    bearer: str | None = None,
) -> tuple[int, Any]:
    """Send one bounded request; an error never carries a provider payload or a credential."""
    headers = {"Accept": "application/json"}
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    deadline = time.monotonic() + _TOTAL_SECONDS
    try:
        with requests.Session() as session:
            # Process proxies, netrc credentials, and CA overrides must not apply.
            session.trust_env = False
            with session.request(
                method,
                url,
                data=form,
                headers=headers,
                timeout=(_CONNECT_SECONDS, _READ_SECONDS),
                allow_redirects=False,
                verify=realm.ca_file,
                stream=True,
            ) as response:
                body = _bounded_body(response, deadline)
                return response.status_code, json.loads(body) if body else None
    except (OSError, ValueError):
        # Each error of the requests library is an OSError.
        raise KeycloakUnavailable(_UNAVAILABLE) from None


class _SigningKeys:
    """A small key cache with one bounded refresh for all concurrent callers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: dict[str, RSAPublicKey] = {}
        self._fetched = float("-inf")
        self._attempted = float("-inf")

    def _cached(self, kid: str) -> RSAPublicKey | None:
        return self._keys.get(kid) if _monotonic() - self._fetched < _KEY_SECONDS else None

    def get(self, realm: RealmSettings, kid: str) -> RSAPublicKey:
        """Return one trusted key, with at most one request in each refresh interval."""
        key = self._cached(kid)
        if key is None:
            with self._lock:
                key = self._cached(kid)
                if key is None and _monotonic() - self._attempted >= _KEY_REFRESH_SECONDS:
                    self._attempted = _monotonic()
                    self._keys = self._fetch(realm)
                    self._fetched = _monotonic()
                    key = self._keys.get(kid)
        if key is None:
            raise KeycloakDenied(_DENIED)
        return key

    @staticmethod
    def _fetch(realm: RealmSettings) -> dict[str, RSAPublicKey]:
        status, data = _exchange(realm, "GET", realm.protocol("certs"))
        items = data.get("keys") if status == 200 and isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) > _MAX_KEYS:
            raise KeycloakUnavailable(_UNAVAILABLE)
        try:
            return {
                str(item["kid"]): jwt.PyJWK(item, algorithm=_ALGORITHM).key
                for item in items
                if item.get("kty") == "RSA" and item.get("use") == "sig" and item.get("alg") == _ALGORITHM
            }
        except (jwt.PyJWTError, KeyError, TypeError, AttributeError, ValueError):
            raise KeycloakUnavailable(_UNAVAILABLE) from None


class _StatusToken:
    """One short-lived read-only administration token, held in memory only."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires = float("-inf")

    def get(self, realm: RealmSettings, *, rejected: str | None = None) -> str:
        """Return a current token, and replace one that Keycloak rejected."""
        with self._lock:
            if self._token is None or self._token == rejected or _monotonic() >= self._expires:
                form = {
                    "grant_type": "client_credentials",
                    "client_id": realm.status_client_id,
                    "client_secret": realm.status_client_secret,
                }
                started = _monotonic()
                status, data = _exchange(realm, "POST", realm.protocol("token"), form=form)
                token = data.get("access_token") if status == 200 and isinstance(data, dict) else None
                lifetime = data.get("expires_in") if isinstance(data, dict) else None
                if not isinstance(token, str) or not token or type(lifetime) is not int:
                    raise KeycloakUnavailable(_UNAVAILABLE)
                self._token = token
                self._expires = started + lifetime - _STATUS_TOKEN_MARGIN_SECONDS
            return self._token


_signing_keys = _SigningKeys()
_status_token = _StatusToken()


def reset_realm_caches() -> None:
    """Discard cached keys and the status token, for a changed realm selection."""
    global _signing_keys, _status_token
    _signing_keys, _status_token = _SigningKeys(), _StatusToken()


def valid_subject(value: object) -> bool:
    """Return whether the value is one canonical Keycloak user identifier."""
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _verified_claims(realm: RealmSettings, token: object, *, audience: str, required: list[str]) -> dict[str, Any]:
    """Verify the signature, exact issuer, sole audience, times, and subject of one token."""
    try:
        if not isinstance(token, str) or not token.isascii() or len(token) > _MAX_TOKEN_BYTES:
            raise KeycloakDenied(_DENIED)
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if header.get("alg") != _ALGORITHM or not isinstance(kid, str):
            raise KeycloakDenied(_DENIED)
        claims: dict[str, Any] = jwt.decode(
            token,
            _signing_keys.get(realm, kid),
            algorithms=[_ALGORITHM],
            audience=audience,
            issuer=realm.issuer,
            leeway=_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "azp", *required]},
        )
    except (jwt.PyJWTError, TypeError, KeyError):
        raise KeycloakDenied(_DENIED) from None
    if claims["aud"] != audience or not valid_subject(claims["sub"]):
        raise KeycloakDenied(_DENIED)
    return claims


def _valid_login_facts(claims: Mapping[str, Any]) -> bool:
    """Return whether the login time, provider session, and verified email have their exact types."""
    auth_time, sid, email = claims["auth_time"], claims["sid"], claims["email"]
    return (
        type(auth_time) is int
        and 0 <= auth_time <= int(time.time())
        and isinstance(sid, str)
        and 1 <= len(sid) <= 128
        and isinstance(email, str)
        and bool(email.strip())
        and claims["email_verified"] is True
    )


def verify_human_token(token: object, *, nonce: str) -> dict[str, Any]:
    """Return the claims of one completed multifactor login for this browser client."""
    realm = realm_settings()
    required = ["auth_time", "nonce", "acr", "sid", "email", "email_verified"]
    claims = _verified_claims(realm, token, audience=realm.client_id, required=required)
    if (
        claims["azp"] != realm.client_id
        or claims.get("typ") != "ID"
        or not nonce
        or claims["nonce"] != nonce
        or claims["acr"] != ASSURANCE_LEVEL
        or not _valid_login_facts(claims)
    ):
        raise KeycloakDenied(_DENIED)
    return claims


def verify_service_token(token: object) -> str:
    """Return the service account subject of one short-lived client credentials token."""
    realm = realm_settings()
    claims = _verified_claims(realm, token, audience=realm.service_audience, required=["jti", "client_id"])
    client = claims["azp"]
    if (
        claims.get("typ") != "Bearer"
        or not isinstance(client, str)
        or claims["client_id"] != client
        or client in (realm.client_id, realm.status_client_id)
        or claims.get("preferred_username") != f"service-account-{client}"
        or any(name in claims for name in ("sid", "nonce", "auth_time"))
        or not 0 < claims["exp"] - claims["iat"] <= realm.access_token_seconds
    ):
        raise KeycloakDenied(_DENIED)
    return str(claims["sub"])


def exchange_code(code: str, *, code_verifier: str, redirect_uri: str) -> dict[str, Any]:
    """Exchange one authorization code for its tokens."""
    realm = realm_settings()
    form = {
        "grant_type": "authorization_code",
        "client_id": realm.client_id,
        "client_secret": realm.client_secret,
        "code": code,
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
    }
    status, data = _exchange(realm, "POST", realm.protocol("token"), form=form)
    if status != 200 or not isinstance(data, dict):
        raise KeycloakDenied(_DENIED)
    return data


def require_userinfo_subject(access_token: object, subject: str) -> None:
    """Require UserInfo for the access token to name the ID token subject."""
    realm = realm_settings()
    if not isinstance(access_token, str) or not access_token:
        raise KeycloakDenied(_DENIED)
    status, data = _exchange(realm, "GET", realm.protocol("userinfo"), bearer=access_token)
    if status != 200 or not isinstance(data, dict) or data.get("sub") != subject:
        raise KeycloakDenied(_DENIED)


def _status_read(realm: RealmSettings, url: str) -> object:
    """Read one status document, with one fresh token after a rejected one."""
    token = _status_token.get(realm)
    status, data = _exchange(realm, "GET", url, bearer=token)
    if status == 401:
        status, data = _exchange(realm, "GET", url, bearer=_status_token.get(realm, rejected=token))
    if status == 404:
        raise KeycloakDenied(_DENIED)
    if status != 200:
        raise KeycloakUnavailable(_UNAVAILABLE)
    return data


def require_active_identity(subject: str, provider_session: str) -> None:
    """Require the exact enabled, verified account and its live provider session."""
    realm = realm_settings()
    if not valid_subject(subject) or not provider_session:
        raise KeycloakDenied(_DENIED)
    user = _status_read(realm, realm.user(subject))
    if (
        not isinstance(user, dict)
        or user.get("id") != subject
        or user.get("enabled") is not True
        or user.get("emailVerified") is not True
    ):
        raise KeycloakDenied(_DENIED)
    sessions = _status_read(realm, realm.user(subject, "/sessions"))
    if not isinstance(sessions, list) or not any(
        isinstance(item, dict) and item.get("id") == provider_session for item in sessions
    ):
        raise KeycloakDenied(_DENIED)
