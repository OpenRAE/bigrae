"""Real Keycloak login, session, revocation, and service proof checks (#3099).

The harness in ``scripts/bootstrap/tests/keycloak_harness.py`` starts the pinned
server and PostgreSQL with the installer's own SQL and realm. These tests prove
protocol and application behavior. They do not prove cluster isolation.

Run: ``KEYCLOAK_NATIVE_TESTS=1 uv run pytest -n0 tests/config/test_keycloak_native.py``
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import requests
from django.test import Client
from django.urls import path, reverse

from config import keycloak, keycloak_verification
from config import urls as base_urls
from config.session_credentials import (
    KEYCLOAK_BACKEND,
    resolve_session_credential,
    validate_session,
    validate_socket_session,
)

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(
        os.environ.get("KEYCLOAK_NATIVE_TESTS") != "1",
        reason="set KEYCLOAK_NATIVE_TESTS=1 to start the pinned Keycloak and PostgreSQL containers",
    ),
]
BOOTSTRAP_DIR = Path(__file__).resolve().parents[4] / "scripts" / "bootstrap"


class Realm:
    """Drive the harness process over a private socket with JSON lines."""

    def __init__(self) -> None:
        uv = shutil.which("uv")
        assert uv is not None
        self.channel, remote = socket.socketpair()
        with remote:
            self.process = subprocess.Popen(  # noqa: S603 - fixed local harness
                [uv, "run", "python", "-m", "tests.keycloak_harness", str(remote.fileno())],
                cwd=BOOTSTRAP_DIR,
                pass_fds=(remote.fileno(),),
            )
        self.replies = self.channel.makefile()
        self.facts = self._read()

    def _read(self):
        line = self.replies.readline()
        assert line, "the Keycloak harness stopped"
        return json.loads(line)

    def call(self, operation: str, **values):
        self.channel.sendall(json.dumps({"op": operation, **values}).encode() + b"\n")
        return self._read()

    def admin(self, method: str, target: str, payload=None):
        result = self.call("admin", method=method, path=target, payload=payload)
        assert 200 <= result["status"] < 300, result
        return result["data"]

    def follow(self, url: str, *, browser: str, user: str = "first-admin") -> str:
        return self.call("follow", url=url, browser=browser, user=user)["url"]

    def token(self, client_id: str, secret: str) -> dict:
        form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret}
        url = f"{self.facts['issuer']}/protocol/openid-connect/token"
        response = requests.post(url, data=form, verify=self.facts["ca_file"], timeout=30)
        assert response.status_code == 200, response.text
        return response.json()

    def close(self) -> None:
        self.replies.close()
        self.channel.close()
        self.process.wait(timeout=60)


@pytest.fixture(scope="module")
def realm():
    value = Realm()
    yield value
    value.close()


class _Routes:
    """The login routes that ``config.urls`` adds when a process selects Keycloak."""

    urlpatterns = [
        path("oidc/login/", keycloak.KeycloakAuthenticationRequestView.as_view(), name="oidc_authentication_init"),
        path("oidc/callback/", keycloak.KeycloakCallbackView.as_view(), name="oidc_authentication_callback"),
        # The test process loads the generic provider's routes, which a dedicated process never adds.
        *(item for item in base_urls.urlpatterns if str(item.pattern) != "oidc/"),
    ]


@pytest.fixture(autouse=True)
def dedicated(realm, settings):
    """Select the dedicated provider as the environment contract does."""
    facts = realm.facts
    browser, status = facts["clients"]["browser"], facts["clients"]["status"]
    values = {
        "AUTH_PROVIDER": "keycloak",
        "CLOUD_PROVIDER": "onprem",
        "KEYCLOAK_ISSUER": facts["issuer"],
        "KEYCLOAK_INTERNAL_URL": facts["internal_url"],
        "KEYCLOAK_PORTAL_URL": facts["portal_url"],
        "KEYCLOAK_CA_FILE": facts["ca_file"],
        "KEYCLOAK_CLIENT_ID": browser[0],
        "KEYCLOAK_CLIENT_SECRET": browser[1],
        "KEYCLOAK_STATUS_CLIENT_ID": status[0],
        "KEYCLOAK_STATUS_CLIENT_SECRET": status[1],
        "KEYCLOAK_SERVICE_AUDIENCE": facts["service_audience"],
        "KEYCLOAK_ACCESS_TOKEN_SECONDS": 300,
        "OIDC_RP_CLIENT_ID": browser[0],
        "OIDC_RP_CLIENT_SECRET": browser[1],
        "OIDC_OP_AUTHORIZATION_ENDPOINT": f"{facts['issuer']}/protocol/openid-connect/auth",
        "OIDC_OP_TOKEN_ENDPOINT": facts["internal_url"],
        "OIDC_OP_USER_ENDPOINT": facts["internal_url"],
        "OIDC_OP_JWKS_ENDPOINT": facts["internal_url"],
        "OIDC_OP_LOGOUT_URL_METHOD": "config.keycloak.provider_logout_url",
        "OIDC_USE_PKCE": True,
        "AUTHENTICATION_BACKENDS": [KEYCLOAK_BACKEND, "config.auth.CTFParticipantBackend"],
        "ALLOWED_HOSTS": ["*"],
        "LOGIN_URL": "platform_login",
        "ROOT_URLCONF": _Routes,
        "IDENTITY_SESSION_RECHECK_SECONDS": 1,
    }
    for name, value in values.items():
        setattr(settings, name, value)
    keycloak_verification.reset_realm_caches()


def _login(realm, browser: str) -> Client:
    """Complete one real browser login through the Django views."""
    client = Client()
    start = client.get(reverse("oidc_authentication_init"), secure=True)
    callback = urlsplit(realm.follow(start["Location"], browser=browser))
    done = client.get(f"{callback.path}?{callback.query}", secure=True)
    assert done.status_code == 302
    assert "_auth_user_id" in client.session, done["Location"]
    # One code and state work once.
    assert client.get(f"{callback.path}?{callback.query}", secure=True).status_code == 400
    return client


@pytest.fixture
def signed_in(realm):
    # The first browser enrolls OTP; Keycloak may accept enrollment as the second factor.
    client = _login(realm, f"browser-{uuid.uuid4()}")
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.get(pk=client.session["_auth_user_id"])
    return client, user


def _denied_after(checks, event: float, limit: float) -> dict[str, tuple[float, float]]:
    """Return the seconds from the event to the last access and to the first refusal of each consumer."""
    last, first = dict.fromkeys(checks, 0.0), {}
    while len(first) < len(checks):
        for name in checks.keys() - first.keys():
            allowed = checks[name]()
            elapsed = time.monotonic() - event
            assert elapsed <= limit, f"{name} had no refusal inside the limit"
            if allowed:
                last[name] = elapsed
            else:
                first[name] = elapsed
        time.sleep(0.05)
    return {name: (last[name], first[name]) for name in checks}


def test_browser_login_binds_the_exact_subject_without_privilege(realm, signed_in):
    from management.models import ProviderBinding

    client, user = signed_in
    binding = ProviderBinding.objects.get(principal=user.identity_principal)
    assert (binding.issuer, binding.subject) == (realm.facts["issuer"], realm.facts["administrator"])
    assert (user.is_staff, user.is_superuser, user.groups.count()) == (False, False, 0)
    assurance = client.session["identity_assurance"]
    assert assurance["provider_session"]
    stored = json.dumps(dict(client.session.items()))
    assert "eyJ" not in stored
    assert client.get(reverse("dashboard_router"), secure=True).status_code == 302
    time.sleep(1.1)
    assert validate_session(user, client.session)


@pytest.mark.parametrize("event", ["provider_logout", "disabled"])
def test_provider_revocation_ends_every_session_consumer(realm, event, record_testsuite_property):
    subject, browser = realm.facts["administrator"], f"browser-{uuid.uuid4()}"
    # A refused HTTP request ends its own session, so each consumer needs a separate one.
    web, connected, referenced = (_login(realm, browser) for _ in range(3))
    assert len({item.session.credential_uuid for item in (web, connected, referenced)}) == 3
    credential, channel = referenced.session.credential_uuid, connected.session

    def http() -> bool:
        return web.get(reverse("dashboard_router"), secure=True)["Location"] == reverse("home")

    def socket() -> bool:
        return validate_socket_session({"session": channel})

    def stored() -> bool:
        try:
            resolve_session_credential(credential)
        except ValueError:
            return False
        return True

    assert http() and socket() and stored()
    record = realm.admin("GET", f"/users/{subject}")
    # The time before the request is the earliest possible time of the provider event.
    started = time.monotonic()
    if event == "disabled":
        realm.admin("PUT", f"/users/{subject}", {**record, "enabled": False})
    else:
        realm.admin("POST", f"/users/{subject}/logout")
    try:
        measured = _denied_after({"stored": stored, "socket": socket, "http": http}, started, 5)
        for name, (last, first) in measured.items():
            record_testsuite_property(f"{event}_{name}_last_access_seconds", round(last, 3))
            record_testsuite_property(f"{event}_{name}_first_refusal_seconds", round(first, 3))
    finally:
        realm.admin("PUT", f"/users/{subject}", {**record, "enabled": True})
    # A restored account does not restore the ended session.
    assert not http()


def test_local_logout_ends_the_session_before_the_provider_redirect(realm, signed_in):
    client, _ = signed_in
    response = client.post(reverse("logout"), secure=True)
    assert response["Location"].startswith(f"{realm.facts['issuer']}/protocol/openid-connect/logout?")
    assert "_auth_user_id" not in client.session
    # This request has no provider session, so Keycloak checks the address and redirects at once.
    page = requests.get(response["Location"], verify=realm.facts["ca_file"], timeout=30, allow_redirects=False)
    assert page.status_code in (302, 303)
    assert page.headers["Location"] == f"{realm.facts['portal_url']}/"


def test_administrator_password_reset_needs_an_explicit_session_end(realm, signed_in):
    """Record the native behavior that the operator procedure depends on."""
    client, user = signed_in
    subject = realm.facts["administrator"]
    realm.call("reset-password", user="first-admin")
    time.sleep(1.1)
    assert realm.admin("GET", f"/users/{subject}/sessions")
    assert validate_session(user, client.session)
    started = time.monotonic()
    realm.admin("POST", f"/users/{subject}/logout")
    _denied_after({"session": lambda: validate_session(user, client.session)}, started, 5)


def test_bootstrap_assurance_uses_a_new_native_login(realm, signed_in):
    del signed_in
    facts = realm.facts
    seen: list[str] = []

    def read(url: str) -> str:
        seen.append(url)
        return realm.follow(url, browser="bootstrap")

    keycloak.require_bootstrap_assurance(facts["issuer"], facts["administrator"], read=read)
    assert "prompt=login" in seen[0]
    with pytest.raises(ValueError):
        keycloak.require_bootstrap_assurance(facts["issuer"], str(uuid.uuid4()), read=read)
    # A used callback address gives no second assurance.
    used = realm.follow(seen[0], browser="bootstrap")
    with pytest.raises(ValueError):
        keycloak.require_bootstrap_assurance(facts["issuer"], facts["administrator"], read=lambda _url: used)


def test_service_proof_rotation_and_audience_substitution(realm):
    from config.service_identity import verify_service_credential
    from management import services
    from management.models import ProviderBinding, ServiceCredentialAdmission

    facts = realm.facts
    principal = services.create_service_principal("Gateway")

    def admit(token: str) -> ServiceCredentialAdmission:
        subject = keycloak_verification.verify_service_token(token)
        services.bind_principal_provider_identity(principal, facts["issuer"], subject)
        return ServiceCredentialAdmission.objects.create(
            binding=ProviderBinding.objects.get(issuer=facts["issuer"], subject=subject),
            audience=facts["service_audience"],
            scopes=["ctf:event:read"],
        )

    old_token = realm.token(*facts["clients"]["service-gateway"])["access_token"]
    with pytest.raises(ValueError):
        verify_service_credential(old_token)
    old = admit(old_token)
    assert verify_service_credential(old_token).principal == principal

    rotated = realm.call("rotate", duty="service-gateway")
    new_token = realm.token(rotated["client_id"], rotated["secret"])["access_token"]
    admit(new_token)
    assert verify_service_credential(old_token).principal == verify_service_credential(new_token).principal
    # A signed token outlives its client, so the local admission closes first.
    old.is_active = False
    old.save(update_fields=["is_active"])
    with pytest.raises(ValueError):
        verify_service_credential(old_token)
    assert verify_service_credential(new_token).principal == principal

    status = realm.token(*facts["clients"]["status"])["access_token"]
    with pytest.raises(ValueError):
        verify_service_credential(status)


def test_provider_outage_denies_and_never_extends_assurance(realm, signed_in):
    """Keep this test last: it stops the server of this module."""
    client, user = signed_in
    session = client.session
    checked = session["identity_assurance"]["checked"]
    realm.call("stop")
    time.sleep(1.1)
    assert not validate_session(user, session)
    assert session["identity_assurance"]["checked"] == checked
    with pytest.raises(ValueError):
        keycloak_verification.exchange_code("code", code_verifier="v" * 64, redirect_uri="https://x.example.test/")
