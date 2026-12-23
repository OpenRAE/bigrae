"""Native Keycloak checks against a real server, PostgreSQL duties, and login pages."""

from __future__ import annotations

import time
import uuid
from dataclasses import replace
from types import SimpleNamespace

import pytest

from gcp_inputs import DeploymentInputError
from onprem_keycloak import IdentityCustody, IdentityRun, IdentityRunOptions, _operate
from onprem_keycloak_client import (
    BROWSER_DUTY,
    STATUS_DUTY,
    ClientRecord,
    KeycloakAdmin,
    client_credentials,
    credential_accepted,
    realm_document,
    verify_discovery,
)
from onprem_state import foundation_state
from tests.keycloak_harness import PASSWORDS, claims, keycloak_harness, require_docker
from tests.test_onprem_keycloak import _FakeStore

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def service():
    require_docker()
    with keycloak_harness() as harness:
        # A second native recovery run needs a stopped server, as Keycloak requires.
        harness.stop_server()
        harness.admin = harness.create_temporary_administrator()
        harness.start_server()
        yield harness


@pytest.fixture
def admin(service) -> KeycloakAdmin:
    return service.admin


def _bearer(service, duty: str, plan=None) -> str:
    plan = plan or service.plan
    response = client_credentials(
        service.transport, plan.realm, plan.clients[duty].client_id, service.client_secrets[duty]
    )
    assert response.status == 200
    return response.data["access_token"]


def test_runtime_login_serves_but_cannot_change_the_schema(service):
    login = service.logins["runtime"]
    assert service.sql("SELECT count(*) > 0 FROM realm;", login=login).stdout.strip() == "t"
    for statement in ("CREATE TABLE x(i int);", "ALTER TABLE realm ADD c int;", "SET ROLE shifter_keycloak_owner;"):
        refused = service.sql(statement, login=login)
        assert refused.returncode != 0
        assert "permission denied" in refused.stderr or "must be owner" in refused.stderr
    owners = service.sql("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname='public';").stdout.split()
    assert owners == ["shifter_keycloak_owner"]


def test_realm_identity_is_exact_and_creation_is_not_repeated(service, admin):
    plan = service.plan
    verify_discovery(service.transport, plan)
    # The second request models a lost creation response.
    assert admin.ensure_realm(plan, realm_document(plan, service.client_secrets, PASSWORDS)) is False
    admin.verify_realm(plan)
    with pytest.raises(DeploymentInputError, match="another installation"):
        admin.ensure_realm(replace(plan, realm_id=str(uuid.uuid4())), None)
    with pytest.raises(DeploymentInputError, match="issuer"):
        verify_discovery(service.transport, replace(plan, base_url="https://other.example.invalid"))
    absent = KeycloakAdmin(service.transport, "absent", *admin._client)
    with pytest.raises(DeploymentInputError, match="recovery is required"):
        absent.ensure_realm(plan, None)


def test_drift_is_refused(service, admin):
    plan = service.plan
    foreign = {"clientId": "foreign", "id": str(uuid.uuid4()), "enabled": True, "protocol": "openid-connect"}
    admin._call("POST", "/clients", payload=foreign, allowed=(201,))
    with pytest.raises(DeploymentInputError, match="foreign client"):
        admin.verify_realm(plan)
    admin.delete_client(ClientRecord("foreign", foreign["id"]))

    browser = admin.client(plan.clients[BROWSER_DUTY])
    path = f"/clients/{browser['id']}"
    admin._call("PUT", path, payload={**browser, "directAccessGrantsEnabled": True}, allowed=(204,))
    with pytest.raises(DeploymentInputError, match="live Keycloak client differs"):
        admin.verify_realm(plan)
    admin._call("PUT", path, payload={**browser, "directAccessGrantsEnabled": False}, allowed=(204,))

    execution = next(
        item
        for item in admin._list("/authentication/flows/bigrae-browser/executions")
        if item.get("providerId") == "auth-otp-form"
    )
    flow = "/authentication/flows/bigrae-browser/executions"
    admin._call("PUT", flow, payload={**execution, "requirement": "DISABLED"}, allowed=(202, 204))
    with pytest.raises(DeploymentInputError, match="both factors"):
        admin.verify_realm(plan)
    admin._call("PUT", flow, payload=execution, allowed=(202, 204))
    admin.verify_realm(plan)


def test_every_native_login_needs_password_and_otp(service, admin):
    first = service.browser()
    enrolled = claims(first.login()["id_token"])
    assert first.steps == ["password", "enroll", "replace-password"] or set(first.steps) == {
        "password",
        "enroll",
        "replace-password",
    }
    assert enrolled["sub"] == service.plan.application_administrator.uuid
    second = service.browser()
    proven = claims(second.login()["id_token"])
    assert second.steps == ["password", "otp"]
    assert proven["acr"] == "bigrae-mfa"
    assert proven["iss"] == service.plan.issuer
    assert proven["email_verified"] is True
    # Fresh authentication changes auth_time; an existing session does not.
    assert claims(second.login()["id_token"])["auth_time"] == proven["auth_time"]
    time.sleep(1)
    assert claims(second.login(prompt="login")["id_token"])["auth_time"] > proven["auth_time"]


def test_password_grants_are_refused(service):
    for client in ("admin-cli", service.plan.clients[BROWSER_DUTY].client_id):
        form = {
            "grant_type": "password",
            "client_id": client,
            "client_secret": service.client_secrets[BROWSER_DUTY],
            "username": "realm-admin",
            "password": PASSWORDS["realm_administrator"],
        }
        path = f"/realms/{service.plan.realm}/protocol/openid-connect/token"
        assert service.transport.request("POST", path, form=form).status in (400, 401)


def test_status_client_reads_users_only(service):
    token = _bearer(service, STATUS_DUTY)
    base = f"/admin/realms/{service.plan.realm}"
    user = f"{base}/users/{service.plan.application_administrator.uuid}"
    assert service.transport.request("GET", user, token=token).status == 200
    assert service.transport.request("GET", f"{user}/sessions", token=token).status == 200
    for method, path, payload in (
        ("PUT", user, {"enabled": False}),
        ("PUT", f"{user}/reset-password", {"type": "password", "value": "x" * 20}),
        ("POST", f"{base}/users", {"username": "added"}),
        ("GET", f"{base}/clients", None),
    ):
        assert service.transport.request(method, path, token=token, payload=payload).status == 403


def test_service_token_has_one_audience_and_no_administration(service):
    token = _bearer(service, "service-gateway")
    value = claims(token)
    assert value["aud"] == service.plan.service_audience
    assert "sid" not in value
    path = f"/admin/realms/{service.plan.realm}/users"
    assert service.transport.request("GET", path, token=token).status in (401, 403)


def test_interrupted_retirement_resumes_and_changed_credentials_are_refused(service, admin, tmp_path):
    """Run the installer operations, not only the client calls, against the real realm."""
    duty, plan, store, waits = "service-gateway", service.plan, _FakeStore(), []
    with foundation_state(tmp_path / "state", binding="a" * 64) as state:

        def build() -> IdentityRun:
            custody = IdentityCustody.load(
                state, issuer=plan.issuer, duties=set(plan.clients), system_identifier="7412345678901234567"
            )
            current = plan.with_client(duty, custody.records("active")[duty])
            lease = SimpleNamespace(renew=lambda: None)
            return IdentityRun(admin, current, custody, store.open, lease, overlap_seconds=600, sleep=waits.append)

        custody = IdentityCustody.load(
            state, issuer=plan.issuer, duties=set(plan.clients), system_identifier="7412345678901234567"
        )
        custody.value["realm_created"] = True
        for name, record in plan.clients.items():
            custody.value["clients"][name]["active"] |= {"client_id": record.client_id, "uuid": record.uuid}
        custody.save("identity-realm-created")
        run = build()
        run.verify()
        run.publish_active()
        run.rotate(duty)
        old, new = plan.clients[duty], run.custody.records("next")[duty]
        last_proof = claims(_bearer(service, duty))
        # Retirement waits for this native lifetime before it reports success.
        assert 0 < last_proof["exp"] - last_proof["iat"] <= plan.access_token_seconds
        with pytest.raises(DeploymentInputError, match="has not used"):
            run.retire(duty)
        time.sleep(0.01)
        secret = admin.client_secret(new)
        assert client_credentials(service.transport, plan.realm, new.client_id, secret).status == 200
        store.outage = "after"
        with pytest.raises(DeploymentInputError, match="outage"):
            run.retire(duty)
        assert admin.client(old)["enabled"] is False
        store.outage = ""

        resumed = build()
        resumed.verify()
        resumed.publish_active()
        resumed.retire(duty)
        resumed.verify()
        assert admin.client(old) is None
        assert sum(waits) > plan.access_token_seconds
        service.plan, service.client_secrets[duty] = plan.with_client(duty, new), secret

        store.versions[duty][1]["client_secret"] = "synthetic-changed"
        with pytest.raises(DeploymentInputError, match="differs from Keycloak"):
            build().publish_active()


@pytest.mark.parametrize("stop", [1, 2, 3])
def test_status_creation_resumes_after_each_interrupted_change(service, admin, tmp_path, monkeypatch, stop):
    """Stop after one native change of a status client, and complete it through the command."""
    plan, store, call, changes = service.plan, _FakeStore(), admin._call, []
    options = IdentityRunOptions(tmp_path, tmp_path, tmp_path, "", "", "", mode="rotate-client", client="status")
    monkeypatch.setattr(admin, "remove_temporary_clients", lambda **_: None)

    def interrupted(method, path, **arguments):
        result = call(method, path, **arguments)
        if method == "POST":
            changes.append(path)
            if len(changes) == stop:
                raise DeploymentInputError("synthetic interruption")
        return result

    with foundation_state(tmp_path / "state", binding="b" * 64) as state:

        def build() -> IdentityRun:
            custody = IdentityCustody.load(
                state, issuer=plan.issuer, duties=set(plan.clients), system_identifier="7412345678901234567"
            )
            if not custody.value["realm_created"]:
                custody.value["realm_created"] = True
                for name, record in plan.clients.items():
                    custody.value["clients"][name]["active"] |= {"client_id": record.client_id, "uuid": record.uuid}
                custody.save("identity-realm-created")
            lease = SimpleNamespace(renew=lambda: None)
            return IdentityRun(admin, plan, custody, store.open, lease, overlap_seconds=600)

        with monkeypatch.context() as patch:
            patch.setattr(admin, "_call", interrupted)
            with pytest.raises(DeploymentInputError, match="synthetic interruption"):
                _operate(build(), options, STATUS_DUTY, None)
        new = build().custody.records("next")[STATUS_DUTY]
        try:
            _operate(build(), options, STATUS_DUTY, None)
            assert build().custody.value["clients"][STATUS_DUTY]["next"]["published_at"] is not None
            # The resumed client does the two real operations of its consumer.
            user = f"/admin/realms/{plan.realm}/users/{plan.application_administrator.uuid}"

            def reads() -> list[int]:
                token = client_credentials(service.transport, plan.realm, new.client_id, admin.client_secret(new))
                bearer = token.data["access_token"]
                return [
                    service.transport.request("GET", user + path, token=bearer).status for path in ("", "/sessions")
                ]

            assert reads() == [200, 200]
            management = admin._list("/clients?clientId=realm-management")[0]["id"]
            role = admin._mapping(f"/clients/{management}/roles/view-users")
            scope = f"/clients/{new.uuid}/scope-mappings/clients/{management}"
            admin._call("DELETE", scope, payload=[role], allowed=(204,))
            assert reads() == [403, 403]
            retire = replace(options, mode="retire-client")
            with pytest.raises(DeploymentInputError, match="unexpected realm rights"):
                _operate(build(), retire, STATUS_DUTY, None)
            assert admin.client(plan.clients[STATUS_DUTY])["enabled"] is True
        finally:
            admin.delete_client(new)


@pytest.mark.parametrize("duty", [STATUS_DUTY, "service-gateway", BROWSER_DUTY])
def test_rotation_overlaps_and_then_refuses_the_old_client(service, admin, duty):
    old = service.plan.clients[duty]
    new = ClientRecord(f"{old.client_id}-next", str(uuid.uuid4()))
    plan = service.plan.with_client(duty, new)
    secret = "synthetic-" + uuid.uuid4().hex + uuid.uuid4().hex
    admin.create_client(plan, duty, secret)
    admin.create_client(plan, duty, secret)  # A resumed creation changes nothing.
    assert admin.client_secret(new) == secret
    assert credential_accepted(service.transport, plan, duty, new.client_id, secret)
    assert not credential_accepted(service.transport, plan, duty, new.client_id, "wrong")
    assert credential_accepted(service.transport, plan, duty, old.client_id, service.client_secrets[duty])
    admin.verify_realm(plan, retiring=[old])

    baseline = admin.latest_use(new, duty)
    previous_secret = service.client_secrets[duty]
    service.plan, service.client_secrets[duty] = plan, secret
    if duty == BROWSER_DUTY:
        assert baseline == 0
        service.browser().login()
    else:
        time.sleep(0.01)
        _bearer(service, duty)
    assert admin.latest_use(new, duty) > baseline

    admin.disable_client(old)
    assert not credential_accepted(service.transport, plan, duty, old.client_id, previous_secret)
    admin.delete_client(old)
    admin.verify_realm(plan)


def test_state_survives_restart_and_temporary_administrators_are_removed(service, admin):
    service.stop_server()
    replacement = service.create_temporary_administrator()
    service.start_server()
    replacement.verify_realm(service.plan)
    replacement.remove_temporary_clients(keep=None)
    for client in (admin, replacement):
        response = client_credentials(service.transport, "master", *client._client)
        assert response.status == 401
