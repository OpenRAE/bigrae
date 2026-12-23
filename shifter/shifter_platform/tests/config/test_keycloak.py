"""Dedicated Keycloak login, session, service proof, and bootstrap tests.

The fake realm signs real tokens and answers at the HTTP exchange boundary.
``test_keycloak_native.py`` repeats the protocol checks against a real server.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import BACKEND_SESSION_KEY, get_user_model
from django.core.management import CommandError
from django.test import RequestFactory

from config import keycloak, keycloak_verification
from config.session_credentials import KEYCLOAK_BACKEND, establish_identity_session, validate_session

PLATFORM_DIR = Path(__file__).resolve().parents[2]
ISSUER = "https://id.example.test/realms/bigrae"
INTERNAL = "https://keycloak.example.test"
AUDIENCE = "https://portal.example.test/api"
SUBJECT = "2f0d3f5e-6f43-4df4-8f0f-0c9f2a5c1a10"
SID = "provider-session-0000001"
ENVIRONMENT = {
    "AUTH_PROVIDER": "keycloak",
    "CLOUD_PROVIDER": "onprem",
    "KEYCLOAK_ISSUER": ISSUER,
    "KEYCLOAK_INTERNAL_URL": INTERNAL,
    "KEYCLOAK_CA_FILE": "/etc/bigrae/identity-ca.crt",
    "KEYCLOAK_PORTAL_URL": "https://portal.example.test",
    "KEYCLOAK_CLIENT_ID": "bigrae-browser-1",
    "KEYCLOAK_CLIENT_SECRET": "synthetic-browser-secret",
    "KEYCLOAK_STATUS_CLIENT_ID": "bigrae-status-1",
    "KEYCLOAK_STATUS_CLIENT_SECRET": "synthetic-status-secret",
    "KEYCLOAK_SERVICE_AUDIENCE": AUDIENCE,
}


class FakeRealm:
    """Issue signed tokens and serve the realm endpoints that the application uses."""

    def __init__(self) -> None:
        self.keys = {"key-1": rsa.generate_private_key(public_exponent=65537, key_size=2048)}
        self.calls: list[str] = []
        self.user = {"id": SUBJECT, "enabled": True, "emailVerified": True}
        self.sessions = [{"id": SID}]
        self.down = False
        self.id_token = ""
        self.userinfo = {"sub": SUBJECT}
        self.exchanged: dict[str, str] = {}

    def sign(self, claims: dict[str, object], *, kid: str = "key-1", key=None, algorithm: str = "RS256") -> str:
        return jwt.encode(claims, key or self.keys["key-1"], algorithm=algorithm, headers={"kid": kid})

    def human(self, **changes: object) -> dict[str, object]:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "sub": SUBJECT,
            "aud": "bigrae-browser-1",
            "azp": "bigrae-browser-1",
            "typ": "ID",
            "iat": now,
            "exp": now + 300,
            "auth_time": now - 5,
            "nonce": "nonce",
            "acr": "bigrae-mfa",
            "sid": SID,
            "email": "person@example.test",
            "email_verified": True,
            **changes,
        }
        return {key: value for key, value in claims.items() if value is not None}

    def service(self, **changes: object) -> dict[str, object]:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "sub": SUBJECT,
            "aud": AUDIENCE,
            "azp": "bigrae-service-gateway-1",
            "client_id": "bigrae-service-gateway-1",
            "preferred_username": "service-account-bigrae-service-gateway-1",
            "typ": "Bearer",
            "iat": now,
            "exp": now + 300,
            "jti": "synthetic",
            **changes,
        }
        return {key: value for key, value in claims.items() if value is not None}

    def exchange(self, _settings, method, url, *, form=None, bearer=None):
        self.calls.append(f"{method} {urlsplit(url).path}")
        if self.down:
            raise keycloak_verification.KeycloakUnavailable("Identity provider unavailable")
        assert url.startswith(INTERNAL + "/"), "the application must use only the fixed internal origin"
        path = urlsplit(url).path
        if path.endswith("/certs"):
            keys = []
            for kid, key in self.keys.items():
                public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
                keys.append({**public, "kid": kid, "alg": "RS256", "use": "sig"})
            return 200, {"keys": keys}
        if path.endswith("/token"):
            if form["grant_type"] == "client_credentials":
                return 200, {"access_token": "status-token", "expires_in": 300}
            self.exchanged = dict(form)
            return 200, {"access_token": "human-token", "id_token": self.id_token}
        if path.endswith("/userinfo"):
            return 200, self.userinfo
        assert bearer == "status-token"
        if path.endswith("/sessions"):
            return 200, self.sessions
        return (200, self.user) if self.user else (404, None)


@pytest.fixture
def realm(settings, monkeypatch):
    for name, value in ENVIRONMENT.items():
        setattr(settings, name, value)
    settings.KEYCLOAK_ACCESS_TOKEN_SECONDS = 300
    settings.AUTHENTICATION_BACKENDS = [KEYCLOAK_BACKEND, "config.auth.CTFParticipantBackend"]
    settings.OIDC_RP_CLIENT_ID = ENVIRONMENT["KEYCLOAK_CLIENT_ID"]
    settings.OIDC_RP_CLIENT_SECRET = ENVIRONMENT["KEYCLOAK_CLIENT_SECRET"]
    settings.OIDC_OP_TOKEN_ENDPOINT = settings.OIDC_OP_USER_ENDPOINT = settings.OIDC_OP_JWKS_ENDPOINT = INTERNAL
    settings.OIDC_OP_AUTHORIZATION_ENDPOINT = f"{ISSUER}/protocol/openid-connect/auth"
    settings.OIDC_USE_PKCE = True
    fake = FakeRealm()
    monkeypatch.setattr(keycloak_verification, "_exchange", fake.exchange)
    keycloak_verification.reset_realm_caches()
    yield fake
    keycloak_verification.reset_realm_caches()


def _login(realm, **changes):
    realm.id_token = realm.sign(realm.human(**changes))
    request = RequestFactory().get("/oidc/callback/", {"code": "code", "state": "state"})
    request.session = {}
    user = keycloak.KeycloakBackend().authenticate(request, nonce="nonce", code_verifier="v" * 64)
    return user, request


@pytest.mark.django_db
def test_login_that_loses_the_first_login_race_resolves_its_own_binding(realm, monkeypatch):
    winner, _ = _login(realm)
    real, answers = keycloak.resolve_user_by_exact_provider_identity, iter([None])
    monkeypatch.setattr(
        keycloak,
        "resolve_user_by_exact_provider_identity",
        lambda issuer, subject: next(answers, real(issuer, subject)),
    )
    user, _ = _login(realm)
    assert user == winner


# --- provider selection -------------------------------------------------------------------------


def _import_settings(**changes: str) -> subprocess.CompletedProcess[str]:
    dropped = ("OIDC_", "KEYCLOAK_", "IDENTITY_PLATFORM_", "GCP_SERVICE", "AWS_SERVICE")
    env = {key: value for key, value in os.environ.items() if not key.startswith(dropped) and key != "TESTING"}
    env |= {
        "PYTHONPATH": os.pathsep.join([str(PLATFORM_DIR), str(PLATFORM_DIR.parent)]),
        "DJANGO_DEBUG": "false",
        "ENVIRONMENT": "production",
        **ENVIRONMENT,
        **changes,
    }
    code = "import config._oidc_settings as s; print(s.AUTHENTICATION_BACKENDS, s.LOGIN_URL, s.OIDC_USE_PKCE)"
    return subprocess.run(  # noqa: S603 - fixed interpreter and code
        [sys.executable, "-c", code], env=env, cwd=PLATFORM_DIR, capture_output=True, text=True
    )


def test_dedicated_selection_has_only_native_and_temporary_ctf_backends():
    result = _import_settings()
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("] ")[0] == ("['config.keycloak.KeycloakBackend', 'config.auth.CTFParticipantBackend'")
    assert "platform_login True" in result.stdout


@pytest.mark.parametrize(
    "changes",
    [
        {"AUTH_PROVIDER": "oidc"},
        {"AUTH_PROVIDER": ""},
        {"AUTH_PROVIDER": "identity_platform"},
        {"CLOUD_PROVIDER": "aws"},
        {"CLOUD_PROVIDER": "gcp"},
        {"KEYCLOAK_ISSUER": ""},
        {"KEYCLOAK_ISSUER": "http://id.example.test/realms/bigrae"},
        {"KEYCLOAK_ISSUER": "https://id.example.test/realms/bigrae/"},
        {"KEYCLOAK_ISSUER": "https://id.example.test/realms/master"},
        {"KEYCLOAK_INTERNAL_URL": "https://user@keycloak.example.test"},
        {"KEYCLOAK_CA_FILE": "relative.crt"},
        {"KEYCLOAK_STATUS_CLIENT_SECRET": ""},
        {"KEYCLOAK_STATUS_CLIENT_ID": "bigrae-browser-1"},
        {"KEYCLOAK_SERVICE_AUDIENCE": "portal"},
        {"KEYCLOAK_ACCESS_TOKEN_SECONDS": "3600"},
        {"OIDC_AUTH_DOMAIN": "https://auth.example.test"},
        {"IDENTITY_PLATFORM_PROJECT_ID": "synthetic"},
        {"GCP_SERVICE_TOKEN_AUDIENCE": "https://portal.example.test"},
        {"AWS_SERVICE_TOKEN_ISSUER": "https://x.tokens.sts.global.api.aws"},
        {"DJANGO_DEBUG": "true"},
    ],
)
def test_missing_mixed_or_unsafe_selection_is_refused(changes):
    result = _import_settings(**changes)
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert "synthetic-status-secret" not in result.stderr


# --- human evidence -----------------------------------------------------------------------------


@pytest.mark.django_db
def test_login_binds_the_exact_identity_without_privilege(realm):
    from management.models import ProviderBinding

    user, request = _login(realm, groups=["admins"], realm_access={"roles": ["admin"]}, **{"custom:user_type": "staff"})
    assert user is not None
    assert (user.is_staff, user.is_superuser, user.groups.count()) == (False, False, 0)
    binding = ProviderBinding.objects.get(principal=user.identity_principal)
    assert (binding.issuer, binding.subject) == (ISSUER, SUBJECT)
    assert request.verified_session_claims["sid"] == SID
    assert realm.exchanged["redirect_uri"] == "https://portal.example.test/oidc/callback/"
    assert realm.exchanged["code_verifier"] == "v" * 64
    again, _ = _login(realm)
    assert again == user


@pytest.mark.django_db
@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "https://id.example.test/realms/other"},
        {"iss": ISSUER + "/"},
        {"aud": "bigrae-service-gateway-1"},
        {"aud": ["bigrae-browser-1", "other"]},
        {"azp": "other"},
        {"azp": None},
        {"typ": "Bearer"},
        {"nonce": "other"},
        {"acr": "1"},
        {"acr": None},
        {"sid": None},
        {"auth_time": None},
        {"auth_time": True},
        {"auth_time": 4102444800},
        {"exp": 1},
        {"sub": "person@example.test"},
        {"sub": SUBJECT.upper()},
        {"email_verified": "true"},
        {"email_verified": False},
        {"email": ""},
    ],
)
def test_substituted_human_evidence_creates_nothing(realm, changes):
    before = get_user_model().objects.count()
    user, request = _login(realm, **changes)
    assert user is None
    assert not hasattr(request, "verified_session_claims")
    assert get_user_model().objects.count() == before


@pytest.mark.django_db
def test_untrusted_key_algorithm_and_userinfo_are_refused(realm):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    request = RequestFactory().get("/oidc/callback/", {"code": "code", "state": "state"})
    request.session = {}
    backend = keycloak.KeycloakBackend()
    for token in (
        realm.sign(realm.human(), key=other),
        realm.sign(realm.human(), kid="unknown"),
        jwt.encode(realm.human(), "s" * 64, algorithm="HS256", headers={"kid": "key-1"}),
        jwt.encode(realm.human(), None, algorithm="none", headers={"kid": "key-1"}),
        "malformed",
    ):
        realm.id_token = token
        assert backend.authenticate(request, nonce="nonce", code_verifier="v" * 64) is None
    realm.id_token = realm.sign(realm.human())
    assert backend.authenticate(request, nonce="nonce", code_verifier=None) is None
    assert backend.authenticate(request, nonce=None, code_verifier="v" * 64) is None
    realm.userinfo = {"sub": str(uuid.uuid4())}
    assert backend.authenticate(request, nonce="nonce", code_verifier="v" * 64) is None
    assert get_user_model().objects.count() == 0


@pytest.mark.django_db
def test_equal_email_never_joins_accounts(realm):
    from management.models import UserProfile

    existing = get_user_model().objects.create_user("existing", email="Person@example.test")
    user, _ = _login(realm)
    assert user is None
    assert not existing.identity_principal.provider_bindings.exists()
    # A legacy row with this subject and no issuer is not exact evidence.
    existing.email = "other@example.test"
    existing.save()
    UserProfile.objects.filter(user=existing).update(cognito_sub=SUBJECT, issuer="")
    user, _ = _login(realm)
    assert user != existing


@pytest.mark.django_db
def test_inactive_account_cannot_use_native_login(realm):
    user, _ = _login(realm)
    user.is_active = False
    user.save()
    assert _login(realm)[0] is None


@pytest.mark.django_db
def test_temporary_ctf_account_with_the_same_address_stays_separate(realm):
    from management.models import UserProfile

    temporary = get_user_model().objects.create_user("temporary", email="person@example.test")
    UserProfile.objects.filter(user=temporary).update(is_ctf_account=True, user_type="ctf_participant")
    user, _ = _login(realm)
    assert user is not None and user != temporary
    assert not temporary.identity_principal.provider_bindings.exists()


@pytest.mark.django_db
def test_provider_failure_and_audit_failure_leave_no_account(realm, monkeypatch):
    realm.down = True
    assert _login(realm)[0] is None
    realm.down = False

    def fail(*_args, **_kwargs):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(keycloak, "audit_log", fail)
    with pytest.raises(RuntimeError):
        _login(realm)
    assert get_user_model().objects.count() == 0


@pytest.mark.django_db
def test_foreign_error_response_does_not_end_the_session(client):
    from django.contrib.auth import get_user_model
    from django.core.exceptions import SuspiciousOperation
    from django.test import RequestFactory

    user = get_user_model().objects.create_user("signed-in", email="signed-in@example.test")
    client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
    view = keycloak.KeycloakCallbackView.as_view()

    def answer(state):
        request = RequestFactory().get("/oidc/callback/", {"error": "access_denied", **state})
        request.session, request.user = client.session, user
        return request, view

    for state in ({}, {"state": "foreign"}):
        request, callback = answer(state)
        with pytest.raises(SuspiciousOperation):
            callback(request)
        assert request.session["_auth_user_id"] == str(user.pk)
    # The provider's own answer to a login that this session started still ends in a clean failure.
    session = client.session
    session["oidc_states"] = {"own": {"nonce": "n", "code_verifier": "v"}}
    session.save()
    request, callback = answer({"state": "own"})
    assert callback(request).status_code == 302
    assert "_auth_user_id" not in request.session


@pytest.mark.django_db
def test_authorization_request_uses_pkce_nonce_and_the_fixed_callback(realm, client):
    request = RequestFactory().get("/oidc/authenticate/", HTTP_HOST="testserver")
    request.session = client.session
    response = keycloak.KeycloakAuthenticationRequestView.as_view()(request)
    query = parse_qs(urlsplit(response["Location"]).query)
    assert response["Location"].startswith(f"{ISSUER}/protocol/openid-connect/auth?")
    assert query["redirect_uri"] == ["https://portal.example.test/oidc/callback/"]
    assert query["code_challenge_method"] == ["S256"]
    # The realm refuses each scope beyond these two.
    assert query["scope"] == ["openid email"]
    assert query["nonce"] and query["state"]
    url = keycloak.provider_logout_url(request)
    assert url.startswith(f"{ISSUER}/protocol/openid-connect/logout?")
    assert parse_qs(urlsplit(url).query)["post_logout_redirect_uri"] == ["https://portal.example.test/"]


# --- signing keys -------------------------------------------------------------------------------


def test_signing_keys_are_cached_and_refresh_is_bounded(realm, monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(keycloak_verification, "_monotonic", lambda: clock.now)
    keycloak_verification.verify_service_token(realm.sign(realm.service()))
    keycloak_verification.verify_service_token(realm.sign(realm.service()))
    assert len(realm.calls) == 1
    for index in range(20):
        with pytest.raises(ValueError):
            keycloak_verification.verify_service_token(realm.sign(realm.service(), kid=f"unknown-{index}"))
    assert len(realm.calls) == 1
    clock.now += 31
    new = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    realm.keys["key-2"] = new
    keycloak_verification.verify_service_token(realm.sign(realm.service(), kid="key-2", key=new))
    assert len(realm.calls) == 2
    # An outage cannot extend expired keys or cause one request for each token.
    clock.now += 301
    realm.down = True
    for _ in range(5):
        with pytest.raises(ValueError):
            keycloak_verification.verify_service_token(realm.sign(realm.service()))
    assert len(realm.calls) == 3


# --- sessions -----------------------------------------------------------------------------------


@pytest.fixture
def native_session(realm, db):
    user, request = _login(realm)
    now = float(int(time.time()))
    session = {BACKEND_SESSION_KEY: KEYCLOAK_BACKEND}
    establish_identity_session(session, request.verified_session_claims, now=now)
    realm.calls.clear()
    return user, session, now


def test_due_check_requires_the_live_account_and_provider_session(realm, native_session):
    user, session, now = native_session
    assert "token" not in json.dumps(session)
    assert validate_session(user, session, now=now + 299)
    assert realm.calls == []
    assert validate_session(user, session, now=now + 300)
    assert session["identity_assurance"]["checked"] == now + 300


@pytest.mark.parametrize(
    "change",
    [
        {"user": {"id": SUBJECT, "enabled": False, "emailVerified": True}},
        {"user": {"id": SUBJECT, "enabled": True, "emailVerified": False}},
        {"user": {"id": SUBJECT, "enabled": True, "emailVerified": "true"}},
        {"user": {"id": str(uuid.UUID(int=1)), "enabled": True, "emailVerified": True}},
        {"user": None},
        {"sessions": []},
        {"sessions": [{"id": "another-provider-session"}]},
        {"sessions": {"id": SID}},
        {"down": True},
    ],
)
def test_revoked_or_unavailable_provider_state_denies_and_keeps_the_check_time(realm, native_session, change):
    user, session, now = native_session
    for name, value in change.items():
        setattr(realm, name, value)
    assert not validate_session(user, session, now=now + 300)
    assert session["identity_assurance"]["checked"] == now


def test_foreign_user_or_assurance_ends_the_session(realm, native_session, django_user_model):
    user, session, now = native_session
    assert validate_session(user, session, now=now + 1)
    for changes in ({"provider_session": ""}, {"issuer": "https://id.example.test/realms/other"}):
        changed = {**session, "identity_assurance": {**session["identity_assurance"], **changes}}
        assert not validate_session(user, changed, now=now + 1)
    # The binding is immutable, so only another account can present another subject's session.
    other = django_user_model.objects.create_user("other")
    assert not validate_session(other, session, now=now + 1)


# --- service proofs -----------------------------------------------------------------------------


@pytest.mark.django_db
def test_admitted_service_proof_resolves_only_its_service(realm):
    from config.service_identity import service_proof_profile, verify_service_credential
    from management import services
    from management.models import ProviderBinding, ServiceCredentialAdmission

    token = realm.sign(realm.service())
    with pytest.raises(ValueError):
        verify_service_credential(token)
    principal = services.create_service_principal("Gateway")
    services.bind_principal_provider_identity(principal, ISSUER, SUBJECT)
    ServiceCredentialAdmission.objects.create(
        binding=ProviderBinding.objects.get(principal__uuid=principal.uuid),
        audience=AUDIENCE,
        scopes=["ctf:event:read"],
    )
    assert verify_service_credential(token).principal == principal
    profile = service_proof_profile()
    assert (profile.issuer, profile.audience) == (ISSUER, AUDIENCE)
    assert profile.subject_valid(SUBJECT) and not profile.subject_valid("123456789012345678901")
    ServiceCredentialAdmission.objects.update(is_active=False)
    with pytest.raises(ValueError):
        verify_service_credential(token)


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "https://other.example.test/api"},
        {"aud": [AUDIENCE, "account"]},
        {"iss": "https://accounts.google.com"},
        {"typ": "ID"},
        {"azp": "bigrae-browser-1", "client_id": "bigrae-browser-1"},
        {"client_id": None},
        {"client_id": "other"},
        {"preferred_username": "person"},
        {"sid": SID},
        {"exp": 4102444800},
        {"exp": 1},
        {"sub": "123456789012345678901"},
        {"jti": None},
    ],
)
def test_substituted_service_proof_is_refused(realm, changes):
    with pytest.raises(ValueError):
        keycloak_verification.verify_service_token(realm.sign(realm.service(**changes)))


def test_dedicated_service_proofs_have_no_cloud_fallback(realm, settings, monkeypatch):
    from config import service_identity

    def forbidden(*_args, **_kwargs):
        raise AssertionError("a cloud verifier was used")

    monkeypatch.setattr(service_identity, "verify_google_id_token", forbidden)
    monkeypatch.setattr(service_identity, "verify_aws_web_identity_token", forbidden)
    settings.GCP_SERVICE_TOKEN_AUDIENCE = "https://portal.example.test"
    realm.down = True
    with pytest.raises(ValueError):
        service_identity.verify_service_credential(realm.sign(realm.service()))
    # A mixed selection closes both the verifier and the admission profile.
    for provider, cloud in (("oidc", "onprem"), ("keycloak", "gcp"), ("keycloak", "aws")):
        settings.AUTH_PROVIDER, settings.CLOUD_PROVIDER = provider, cloud
        with pytest.raises(ValueError):
            service_identity.verify_service_credential("a.b.c")
        assert service_identity.service_proof_profile().issuer == ""


# --- bootstrap ----------------------------------------------------------------------------------


def _ceremony(realm, *, answer=None, **changes):
    shown: list[str] = []

    def read(prompt: str) -> str:
        shown.append(prompt)
        query = parse_qs(urlsplit(prompt).query)
        now = int(time.time())
        realm.id_token = realm.sign(realm.human(nonce=query["nonce"][0], auth_time=now, **changes))
        return answer or f"{query['redirect_uri'][0]}?state={query['state'][0]}&code=code\n"

    keycloak.require_bootstrap_assurance(ISSUER, SUBJECT, read=read)
    return shown[0]


def test_bootstrap_requires_a_fresh_multifactor_login_by_the_exact_subject(realm):
    query = parse_qs(urlsplit(_ceremony(realm)).query)
    assert query["prompt"] == ["login"]
    assert query["redirect_uri"] == ["https://portal.example.test/oidc/bootstrap/"]
    assert realm.exchanged["redirect_uri"] == "https://portal.example.test/oidc/bootstrap/"


@pytest.mark.parametrize(
    "changes",
    [
        {"sub": str(uuid.UUID(int=1))},
        {"acr": "1"},
        {"answer": "https://portal.example.test/oidc/bootstrap/?state=other&code=code"},
        {"answer": "https://other.example.test/oidc/bootstrap/?code=code"},
        {"answer": "\n"},
    ],
)
def test_bootstrap_substitution_is_refused(realm, changes):
    with pytest.raises(ValueError):
        _ceremony(realm, **changes)


def test_bootstrap_refuses_an_earlier_login_and_a_disabled_account(realm):
    def stale(prompt):
        query = parse_qs(urlsplit(prompt).query)
        realm.id_token = realm.sign(realm.human(nonce=query["nonce"][0], auth_time=int(time.time()) - 60))
        return f"{query['redirect_uri'][0]}?state={query['state'][0]}&code=code"

    with pytest.raises(ValueError):
        keycloak.require_bootstrap_assurance(ISSUER, SUBJECT, read=stale)
    realm.user = {**realm.user, "enabled": False}
    with pytest.raises(ValueError):
        _ceremony(realm)


@pytest.mark.django_db
def test_cutover_commands_stop_before_any_grant_without_assurance(realm, monkeypatch, tmp_path):
    from config.management.commands import identity_cutover, identity_cutover_bootstrap

    def refuse(*_args, **_kwargs):
        raise ValueError("no assurance")

    def forbidden():
        raise AssertionError("the policy provider was used before assurance")

    monkeypatch.setattr(keycloak, "require_bootstrap_assurance", refuse)
    monkeypatch.setattr("config.identity_bootstrap.principal_provider_subject", lambda *_: SUBJECT)
    facts = tmp_path / "facts.json"
    facts.write_text(
        json.dumps({"schema": "shifter.identity-bootstrap-facts/v1", "issuer": ISSUER, "subject": SUBJECT})
    )
    facts.chmod(0o600)
    state = SimpleNamespace(
        state="policy_pending", plan_digest="d", bootstrap_principal_uuid=uuid.UUID(int=1), plan_payload={}
    )
    for module in (identity_cutover, identity_cutover_bootstrap):
        monkeypatch.setattr(module, "configured_authorization_provider", forbidden)
        monkeypatch.setattr(module, "get_identity_cutover_state", lambda **_: state)
    monkeypatch.setattr(identity_cutover_bootstrap, "bootstrap_principal_uuid", lambda *_: uuid.UUID(int=1))
    with pytest.raises(CommandError, match="multifactor"):
        identity_cutover_bootstrap.Command().handle(facts=str(facts), plan_digest="d", prepare=False)
    with pytest.raises(CommandError, match="multifactor"):
        identity_cutover.Command._verify({"plan_digest": "d"})
