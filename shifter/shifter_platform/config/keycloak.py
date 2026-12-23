"""Dedicated Keycloak human login and first-administrator assurance (#3099).

This adapter uses the Mozilla OIDC protocol classes directly. It never searches
by email, reads group or role claims, or applies bootstrap flags.
"""

from __future__ import annotations

import hmac
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlencode, urlsplit

from django.contrib.auth import get_user_model
from django.core.exceptions import SuspiciousOperation
from django.db import IntegrityError, transaction
from django.utils.crypto import get_random_string
from mozilla_django_oidc.auth import OIDCAuthenticationBackend
from mozilla_django_oidc.utils import generate_code_challenge
from mozilla_django_oidc.views import OIDCAuthenticationCallbackView, OIDCAuthenticationRequestView

from config._keycloak_settings import BOOTSTRAP_CALLBACK_PATH, CALLBACK_PATH
from config.keycloak_verification import (
    KeycloakDenied,
    exchange_code,
    realm_settings,
    require_active_identity,
    require_userinfo_subject,
    verify_human_token,
)
from config.workspace_invitation_auth import attach_fresh_verified_identity
from management.services import (
    BindingConflictError,
    BindOutcome,
    bind_provider_identity,
    native_account_conflicts,
    resolve_user_by_exact_provider_identity,
)
from shared.audit import (
    AuditAction,
    AuditActorType,
    AuditEntityType,
    AuditEvent,
    AuthPrincipal,
    audit_auth_event,
    audit_log,
    get_client_ip,
)
from shared.verified_identity import VerifiedIdentity

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.http import HttpRequest, HttpResponse

logger = logging.getLogger(__name__)
_SCOPES = "openid email"
_BOOTSTRAP_DENIED = "Bootstrap administrator assurance denied"


class KeycloakAuthenticationRequestView(OIDCAuthenticationRequestView):
    """Start one login with the fixed public callback, not the request host."""

    def get_extra_params(self, request: HttpRequest) -> dict[str, str]:
        """Return the configured callback address and the only scopes that the realm permits."""
        return {"redirect_uri": realm_settings().portal_url + CALLBACK_PATH, "scope": _SCOPES}


class KeycloakCallbackView(OIDCAuthenticationCallbackView):
    """Complete only a login that this session started."""

    def get(self, request: HttpRequest) -> HttpResponse:
        """Refuse a foreign error response, because the library ends the session for any error."""
        if request.GET.get("error") and request.GET.get("state") not in request.session.get("oidc_states", {}):
            raise SuspiciousOperation("OIDC error response has no login in this session")
        return super().get(request)


def provider_logout_url(request: HttpRequest) -> str:
    """Return the logout address; the application session holds no token to send as a hint."""
    del request
    realm = realm_settings()
    query = {"client_id": realm.client_id, "post_logout_redirect_uri": f"{realm.portal_url}/"}
    return f"{realm.issuer}/protocol/openid-connect/logout?{urlencode(query)}"


class KeycloakBackend(OIDCAuthenticationBackend):
    """Bind one exact verified issuer and subject to one unprivileged human."""

    def get_user(self, user_id: int) -> User | None:
        """Load the session user, and return none for an inactive account."""
        user = get_user_model()._default_manager.select_related("profile").filter(pk=user_id).first()
        return user if user is not None and user.is_active else None

    def authenticate(
        self,
        request: HttpRequest | None,
        nonce: str | None = None,
        code_verifier: str | None = None,
        **kwargs: object,
    ) -> User | None:
        """Complete one code exchange; every refusal gives the same outcome to the caller."""
        if request is None or not request.GET.get("code"):
            return None
        context = {"source_ip": get_client_ip(request), "user_agent": request.META.get("HTTP_USER_AGENT", "")[:500]}
        try:
            if not nonce or not code_verifier:
                raise KeycloakDenied(_BOOTSTRAP_DENIED)
            tokens = exchange_code(
                request.GET["code"],
                code_verifier=code_verifier,
                redirect_uri=realm_settings().portal_url + CALLBACK_PATH,
            )
            claims = verify_human_token(tokens.get("id_token"), nonce=nonce)
            require_userinfo_subject(tokens.get("access_token"), claims["sub"])
            identity = VerifiedIdentity(claims["iss"], claims["sub"], claims["email"], claims["email_verified"])
            user = self._resolve_or_create(identity)
        except (ValueError, BindingConflictError) as exc:
            # The type names the refusal; an exception text can carry provider context.
            audit_auth_event(
                action=AuditAction.LOGIN_FAILED,
                context=f"Keycloak authentication refused: {type(exc).__name__}",
                **context,
            )
            return None
        attach_fresh_verified_identity(request, identity)
        request.verified_session_claims = {  # type: ignore[attr-defined]
            name: claims[name] for name in ("iss", "sub", "auth_time", "sid")
        }
        audit_auth_event(
            action=AuditAction.LOGIN,
            principal=AuthPrincipal(user_id=user.id, email=user.email, cognito_sub=identity.subject),
            context="Keycloak callback login",
            **context,
        )
        return user

    def _resolve_or_create(self, identity: VerifiedIdentity) -> User:
        """Resolve the exact binding, or create one unprivileged human without a conflict."""
        user = resolve_user_by_exact_provider_identity(identity.issuer, identity.subject)
        if user is None:
            try:
                return self._create(identity)
            except (IntegrityError, KeycloakDenied):
                # A concurrent first login for the same subject can win; any other conflict is a refusal.
                user = resolve_user_by_exact_provider_identity(identity.issuer, identity.subject)
        if user is None or not user.is_active:
            raise KeycloakDenied("Account unavailable")
        with transaction.atomic():
            self._bind(user, identity)
            if not user.email and not native_account_conflicts(identity.email):
                # The prepared first administrator has no address before the first login.
                user.email = identity.email
                user.save(update_fields=["email"])
        return user

    def _create(self, identity: VerifiedIdentity) -> User:
        """Create, bind, and audit one human in a single transaction."""
        with transaction.atomic():
            if native_account_conflicts(identity.email):
                raise KeycloakDenied("Account conflict")
            username = self.get_username({"email": identity.email})
            user = get_user_model().objects.create_user(username, email=identity.email)
            self._bind(user, identity)
        return user

    @staticmethod
    def _bind(user: User, identity: VerifiedIdentity) -> None:
        """Bind once or compare, with a strict audit record for each change."""
        outcome = bind_provider_identity(user, identity.issuer, identity.subject)
        if outcome != BindOutcome.UNCHANGED:
            audit_log(
                AuditEvent(
                    entity_type=AuditEntityType.USER,
                    entity_id=user.id,
                    action=AuditAction.CREATE,
                    actor_type=AuditActorType.SYSTEM,
                    new_state={"bind": outcome.value},
                    context="keycloak verified-identity bind",
                ),
                strict=True,
            )


def _callback_code(answer: str, redirect_uri: str, state: str) -> str:
    """Read the code from the exact callback address of this transaction."""
    parts = urlsplit(answer.strip())
    query = parse_qs(parts.query)
    states, codes = query.get("state", []), query.get("code", [])
    exact = f"{parts.scheme}://{parts.netloc}{parts.path}" == redirect_uri
    if not exact or len(states) != 1 or len(codes) != 1 or not hmac.compare_digest(states[0], state):
        raise KeycloakDenied(_BOOTSTRAP_DENIED)
    return codes[0]


def require_bootstrap_assurance(issuer: str, subject: str, *, read: Callable[[str], str]) -> None:
    """Require a new password and OTP login by the exact first administrator.

    ``read`` shows the login address and returns the callback address that the
    browser received. The code works once, and only with the verifier that this
    process holds in memory. The ceremony creates no application session.
    """
    realm = realm_settings()
    if issuer != realm.issuer:
        raise KeycloakDenied(_BOOTSTRAP_DENIED)
    started = int(time.time())
    state, nonce, verifier = (get_random_string(64) for _ in range(3))
    redirect_uri = realm.portal_url + BOOTSTRAP_CALLBACK_PATH
    query = {
        "response_type": "code",
        "scope": _SCOPES,
        "client_id": realm.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": generate_code_challenge(verifier, "S256"),
        "code_challenge_method": "S256",
        "prompt": "login",
    }
    answer = read(f"{realm.issuer}/protocol/openid-connect/auth?{urlencode(query)}")
    code = _callback_code(answer, redirect_uri, state)
    tokens = exchange_code(code, code_verifier=verifier, redirect_uri=redirect_uri)
    claims = verify_human_token(tokens.get("id_token"), nonce=nonce)
    # Whole seconds are the token's resolution, so equality with the start is current.
    if claims["sub"] != subject or claims["auth_time"] < started:
        raise KeycloakDenied(_BOOTSTRAP_DENIED)
    require_active_identity(subject, claims["sid"])
