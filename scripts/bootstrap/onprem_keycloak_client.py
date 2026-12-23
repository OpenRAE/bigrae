"""Closed Keycloak realm definition and bounded administration over pinned private HTTPS."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol
from urllib.parse import quote, urlencode

from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult
from onprem_types import JsonObject

ASSURANCE_LEVEL = "bigrae-mfa"
BROWSER_FLOW = "bigrae-browser"
BROWSER_DUTY = "browser"
STATUS_DUTY = "status"
SERVICE_DUTY_PREFIX = "service-"
TEMPORARY_CLIENT_PREFIX = "bigrae-install-"
# These built-in clients permit direct password grants or account self-service.
DISABLED_CLIENTS = ("account", "account-console", "admin-cli")
_BUILT_IN_CLIENTS = frozenset({*DISABLED_CLIENTS, "broker", "realm-management", "security-admin-console"})
_SESSION_SECONDS = 28800
_IDLE_SECONDS = 1800
# Rotation evidence must outlive the longest permitted overlap of 86400 seconds.
_EVENT_SECONDS = 2592000
_TOKEN_REUSE_SECONDS = 20.0

# Fixed literal HTTPS relay. The request, with its secrets, arrives on stdin only.
_HTTPS_RELAY = """
import http.client, json, socket, ssl, sys
from urllib.parse import urlsplit
req = json.loads(sys.stdin.read())
url = urlsplit(req["url"])
if url.scheme != "https" or not url.hostname:
    raise SystemExit(2)
ctx = ssl.create_default_context(cadata=req["ca_pem"])
ctx.minimum_version = ssl.TLSVersion.TLSv1_2
class Conn(http.client.HTTPSConnection):
    def connect(self):
        raw = socket.create_connection((req["connect_address"], req["connect_port"]), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
conn = Conn(url.hostname, port=url.port or 443, context=ctx, timeout=30)
headers = {"Accept": "application/json", "Connection": "close"}
if req["body"] is not None:
    headers["Content-Type"] = req["content_type"]
if req["token"]:
    headers["Authorization"] = "Bearer " + req["token"]
path = url.path + ("?" + url.query if url.query else "")
conn.request(req["method"], path, body=req["body"], headers=headers)
resp = conn.getresponse()
raw = resp.read(4 * 1024 * 1024 + 1)
if len(raw) > 4 * 1024 * 1024:
    raise SystemExit(3)
try:
    data = json.loads(raw) if raw else None
except ValueError:
    data = None
json.dump({"status": resp.status, "data": data}, sys.stdout)
"""


class RelayRunner(Protocol):
    """Run fixed arguments with a private stdin document, locally or on a platform host."""

    def __call__(self, argv: list[str], *, input_text: str | None = None, check: bool = True) -> ProcessResult:
        """Return the completed process."""


@dataclass(frozen=True)
class KeycloakEndpoint:
    """Public issuer origin with the private Pod address that serves it."""

    base_url: str
    connect_address: str
    connect_port: int
    ca_pem: str


@dataclass(frozen=True)
class KeycloakResponse:
    """One bounded JSON response."""

    status: int
    data: object


class KeycloakTransport:
    """Relay requests without a redirect, a proxy, a remote file, or a secret argument."""

    def __init__(self, run: RelayRunner, endpoint: KeycloakEndpoint) -> None:
        self._run = run
        self.endpoint = endpoint

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        payload: object = None,
        form: Mapping[str, str] | None = None,
    ) -> KeycloakResponse:
        """Send one request to the verified server certificate name."""
        base = self.endpoint.base_url
        if not base.startswith("https://") or not path.startswith("/"):
            raise DeploymentInputError("Keycloak requests require the fixed HTTPS issuer origin")
        body = json.dumps(payload) if payload is not None else None
        if form is not None:
            body = urlencode(form)
        envelope = {
            "url": base + path,
            "connect_address": self.endpoint.connect_address,
            "connect_port": self.endpoint.connect_port,
            "ca_pem": self.endpoint.ca_pem,
            "method": method,
            "token": token,
            "body": body,
            "content_type": "application/x-www-form-urlencoded" if form is not None else "application/json",
        }
        result = self._run(["python3", "-c", _HTTPS_RELAY], input_text=json.dumps(envelope), check=False)
        try:
            if result.returncode != 0:
                raise ValueError
            parsed = json.loads(result.stdout)
            if type(parsed["status"]) is not int:
                raise ValueError
            return KeycloakResponse(parsed["status"], parsed["data"])
        except (KeyError, TypeError, ValueError):
            raise DeploymentInputError("Keycloak request failed or its TLS identity was not verified") from None


@dataclass(frozen=True)
class ClientRecord:
    """One client identity that custody records before its creation."""

    client_id: str
    uuid: str


@dataclass(frozen=True)
class NativeUser:
    """One native user whose identifier custody selects before its creation."""

    username: str
    email: str
    uuid: str


@dataclass(frozen=True)
class RealmPlan:
    """The complete closed realm intent for one installation."""

    realm: str
    realm_id: str
    base_url: str
    application_url: str
    access_token_seconds: int
    realm_administrator: NativeUser
    application_administrator: NativeUser
    clients: Mapping[str, ClientRecord] = field(default_factory=dict)

    @property
    def issuer(self) -> str:
        """Return the exact issuer, including the realm path."""
        return f"{self.base_url}/realms/{self.realm}"

    @property
    def service_audience(self) -> str:
        """Return the one audience that service proofs may carry."""
        return f"{self.application_url}/api"

    def with_client(self, duty: str, record: ClientRecord) -> RealmPlan:
        """Return this plan with one replaced client identity."""
        plan: RealmPlan = replace(self, clients={**self.clients, duty: record})
        return plan


def realm_plan(
    settings: OnpremSettings, domain: str, identifiers: Mapping[str, str], clients: Mapping[str, ClientRecord]
) -> RealmPlan:
    """Derive the realm from validated settings and retained identifiers only."""
    identity = settings.identity
    if identity is None:
        raise DeploymentInputError("identity installation requires explicit identity settings")
    first, second = identity.realm_administrator, identity.application_administrator
    return RealmPlan(
        realm=identity.realm,
        realm_id=identifiers["realm"],
        base_url=f"https://{identity.public_hostname}",
        application_url=f"https://{domain}",
        access_token_seconds=identity.access_token_seconds,
        realm_administrator=NativeUser(first.username, first.email, identifiers["realm_administrator"]),
        application_administrator=NativeUser(second.username, second.email, identifiers["application_administrator"]),
        clients=dict(clients),
    )


def _execution(
    priority: int, *, authenticator: str = "", flow: str = "", requirement: str = "REQUIRED", config: str = ""
) -> JsonObject:
    """Describe one authentication execution."""
    value: JsonObject = {
        "requirement": requirement,
        "priority": priority,
        "authenticatorFlow": bool(flow),
        "userSetupAllowed": False,
    }
    value |= {"flowAlias": flow} if flow else {"authenticator": authenticator}
    if config:
        value["authenticatorConfig"] = config
    return value


def _flow(alias: str, executions: list[JsonObject], *, top: bool = False) -> JsonObject:
    """Describe one authentication flow."""
    return {
        "alias": alias,
        "providerId": "basic-flow",
        "topLevel": top,
        "builtIn": False,
        "authenticationExecutions": executions,
    }


def _authentication_flows() -> list[JsonObject]:
    """Require password and OTP for every native login, or an existing session with that assurance."""
    return [
        _flow(
            BROWSER_FLOW,
            [
                _execution(10, authenticator="auth-cookie", requirement="ALTERNATIVE"),
                _execution(20, flow="bigrae-forms", requirement="ALTERNATIVE"),
            ],
            top=True,
        ),
        _flow("bigrae-forms", [_execution(10, flow="bigrae-factors", requirement="CONDITIONAL")]),
        _flow(
            "bigrae-factors",
            [
                _execution(10, authenticator="conditional-level-of-authentication", config="bigrae-level"),
                _execution(20, authenticator="auth-username-password-form"),
                _execution(30, authenticator="auth-otp-form"),
            ],
        ),
    ]


_EXPECTED_EXECUTIONS = (
    ("auth-cookie", "ALTERNATIVE", 0),
    (None, "ALTERNATIVE", 0),
    (None, "CONDITIONAL", 1),
    ("conditional-level-of-authentication", "REQUIRED", 2),
    ("auth-username-password-form", "REQUIRED", 2),
    ("auth-otp-form", "REQUIRED", 2),
)


def _realm_policy(plan: RealmPlan) -> JsonObject:
    """Return the realm fields that a readback must reproduce exactly."""
    return {
        "id": plan.realm_id,
        "realm": plan.realm,
        "enabled": True,
        "sslRequired": "all",
        "registrationAllowed": False,
        "resetPasswordAllowed": False,
        "editUsernameAllowed": False,
        "verifyEmail": False,
        "loginWithEmailAllowed": False,
        "rememberMe": False,
        "bruteForceProtected": True,
        "passwordPolicy": "length(14) and notUsername(undefined) and passwordHistory(5)",
        "defaultSignatureAlgorithm": "RS256",
        "accessTokenLifespan": plan.access_token_seconds,
        "ssoSessionIdleTimeout": _IDLE_SECONDS,
        "ssoSessionMaxLifespan": _SESSION_SECONDS,
        "eventsEnabled": True,
        "eventsExpiration": _EVENT_SECONDS,
        "adminEventsEnabled": True,
        "adminEventsDetailsEnabled": False,
        "browserFlow": BROWSER_FLOW,
    }


def client_document(plan: RealmPlan, duty: str, secret: str) -> JsonObject:
    """Describe one confidential client with only the protocol flow of its duty."""
    record = plan.clients[duty]
    browser = duty == BROWSER_DUTY
    value: JsonObject = {
        "id": record.uuid,
        "clientId": record.client_id,
        "secret": secret,
        "enabled": True,
        "protocol": "openid-connect",
        "publicClient": False,
        "standardFlowEnabled": browser,
        "implicitFlowEnabled": False,
        "directAccessGrantsEnabled": False,
        "serviceAccountsEnabled": not browser,
        "fullScopeAllowed": False,
        "redirectUris": [],
        "webOrigins": [],
        "defaultClientScopes": ["basic"],
        "optionalClientScopes": [],
        "attributes": {},
        "protocolMappers": [],
    }
    if browser:
        value["redirectUris"] = [f"{plan.application_url}/oidc/callback/", f"{plan.application_url}/oidc/bootstrap/"]
        value["defaultClientScopes"] = ["basic", "acr", "email"]
        value["attributes"] = {
            "pkce.code.challenge.method": "S256",
            "post.logout.redirect.uris": f"{plan.application_url}/",
            "default.acr.values": ASSURANCE_LEVEL,
            "minimum.acr.value": ASSURANCE_LEVEL,
        }
    elif duty == STATUS_DUTY:
        value["defaultClientScopes"] = ["basic", "kc-admin-api"]
    else:
        value["protocolMappers"] = [
            {
                "name": "application-audience",
                "protocol": "openid-connect",
                "protocolMapper": "oidc-audience-mapper",
                "config": {
                    "included.custom.audience": plan.service_audience,
                    "access.token.claim": "true",
                    "id.token.claim": "false",
                    "userinfo.token.claim": "false",
                },
            },
            {
                # The account name in the token ties the subject to its own client.
                "name": "service-account-name",
                "protocol": "openid-connect",
                "protocolMapper": "oidc-usermodel-attribute-mapper",
                "config": {
                    "user.attribute": "username",
                    "claim.name": "preferred_username",
                    "jsonType.label": "String",
                    "access.token.claim": "true",
                    "id.token.claim": "false",
                    "userinfo.token.claim": "false",
                },
            },
        ]
    return value


def _user_document(user: NativeUser, password: str) -> JsonObject:
    """Describe one native user who must replace the password and enroll OTP first."""
    return {
        "id": user.uuid,
        "username": user.username,
        "email": user.email,
        "emailVerified": True,
        "enabled": True,
        "requiredActions": ["UPDATE_PASSWORD", "CONFIGURE_TOTP"],
        "credentials": [{"type": "password", "value": password, "temporary": True}],
    }


def realm_document(plan: RealmPlan, secrets: Mapping[str, str], passwords: Mapping[str, str]) -> JsonObject:
    """Build the one atomic realm creation request with identifiers that custody already holds."""
    # Only an administrator can change a profile field, so a user cannot replace a verified address.
    permissions = {"view": ["admin", "user"], "edit": ["admin"]}
    profile = {
        "attributes": [
            {"name": name, "displayName": "${" + name + "}", "permissions": permissions, "multivalued": False}
            for name in ("username", "email", "firstName", "lastName")
        ]
    }
    status_id = plan.clients[STATUS_DUTY].client_id
    return {
        **_realm_policy(plan),
        "enabledEventTypes": [
            "LOGIN",
            "LOGIN_ERROR",
            "LOGOUT",
            "CODE_TO_TOKEN",
            "CODE_TO_TOKEN_ERROR",
            "CLIENT_LOGIN",
            "CLIENT_LOGIN_ERROR",
            "UPDATE_CREDENTIAL",
            "REMOVE_CREDENTIAL",
        ],
        "attributes": {"acr.loa.map": json.dumps({ASSURANCE_LEVEL: 1})},
        "authenticationFlows": _authentication_flows(),
        "authenticatorConfig": [
            {
                "alias": "bigrae-level",
                "config": {"loa-condition-level": "1", "loa-max-age": str(_SESSION_SECONDS)},
            }
        ],
        "components": {
            "org.keycloak.userprofile.UserProfileProvider": [
                {
                    "providerId": "declarative-user-profile",
                    "subComponents": {},
                    "config": {"kc.user.profile.config": [json.dumps(profile)]},
                }
            ]
        },
        "clients": [
            *(client_document(plan, duty, secrets[duty]) for duty in sorted(plan.clients)),
            *({"clientId": name, "enabled": False, "protocol": "openid-connect"} for name in DISABLED_CLIENTS),
        ],
        "clientScopeMappings": {"realm-management": [{"client": status_id, "roles": ["view-users"]}]},
        "users": [
            {
                **_user_document(plan.realm_administrator, passwords["realm_administrator"]),
                "clientRoles": {"realm-management": ["realm-admin"]},
            },
            _user_document(plan.application_administrator, passwords["application_administrator"]),
            {
                "username": f"service-account-{status_id}",
                "enabled": True,
                "serviceAccountClientId": status_id,
                "clientRoles": {"realm-management": ["view-users"]},
            },
        ],
    }


class KeycloakAdmin:
    """Administer one owned realm; each operation fails closed on an unexpected status."""

    def __init__(self, transport: KeycloakTransport, realm: str, client_id: str, client_secret: str) -> None:
        self.transport = transport
        self.realm = realm
        self._client = (client_id, client_secret)
        self._token = ("", 0.0)

    def _access_token(self) -> str:
        """Reuse one administration token for a short interval inside its native lifetime."""
        value, issued = self._token
        if not value or time.monotonic() - issued > _TOKEN_REUSE_SECONDS:
            response = client_credentials(self.transport, "master", *self._client)
            token = response.data.get("access_token") if isinstance(response.data, dict) else None
            if response.status != 200 or not isinstance(token, str) or not token:
                raise DeploymentInputError("temporary Keycloak administrator authentication failed")
            value = token
            self._token = (value, time.monotonic())
        return value

    def _send(self, method: str, path: str, payload: object = None) -> KeycloakResponse:
        return self.transport.request(method, path, token=self._access_token(), payload=payload)

    def _call(self, method: str, path: str, *, payload: object = None, allowed: Sequence[int] = (200,)) -> object:
        """Call one administration path below the owned realm."""
        response = self._send(method, f"/admin/realms/{self.realm}{path}", payload)
        if response.status not in allowed:
            raise DeploymentInputError("Keycloak administration returned an unexpected status")
        return response.data

    def _mapping(self, path: str) -> JsonObject:
        value = self._call("GET", path)
        if not isinstance(value, dict):
            raise DeploymentInputError("Keycloak administration returned a malformed object")
        return value

    def _list(self, path: str) -> list[JsonObject]:
        value = self._call("GET", path)
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise DeploymentInputError("Keycloak administration returned a malformed list")
        return value

    def realm_identifier(self) -> str | None:
        """Return the live realm identifier, or None when the realm does not exist."""
        response = self._send("GET", f"/admin/realms/{self.realm}")
        if response.status == 404:
            return None
        if response.status != 200 or not isinstance(response.data, dict):
            raise DeploymentInputError("Keycloak realm identity is unavailable")
        return str(response.data.get("id"))

    def ensure_realm(self, plan: RealmPlan, document: JsonObject | None) -> bool:
        """Create the realm once, and refuse a realm that has another identifier."""
        existing = self.realm_identifier()
        if existing is None:
            if document is None:
                raise DeploymentInputError("the retained Keycloak realm is missing; recovery is required")
            # A lost response is safe: the next readback compares the identifier that custody selected.
            self._send("POST", "/admin/realms", document)
            self._token = ("", 0.0)
            existing = self.realm_identifier()
            if existing is None:
                raise DeploymentInputError("Keycloak refused the realm definition")
            created = True
        else:
            created = False
        if existing != plan.realm_id:
            raise DeploymentInputError("the live Keycloak realm belongs to another installation")
        return created

    def client(self, record: ClientRecord) -> JsonObject | None:
        """Return one exact client, and refuse a client ID that another object holds."""
        matches = self._list(f"/clients?clientId={quote(record.client_id, safe='')}")
        if not matches:
            return None
        if len(matches) != 1 or matches[0].get("id") != record.uuid:
            raise DeploymentInputError("a Keycloak client ID belongs to a foreign object")
        return matches[0]

    def client_secret(self, record: ClientRecord) -> str:
        """Read one live client secret for its private OpenBao publication."""
        value = self._mapping(f"/clients/{record.uuid}/client-secret").get("value")
        if not isinstance(value, str) or len(value) < 32:
            raise DeploymentInputError("Keycloak returned no usable client secret")
        return value

    def service_subject(self, record: ClientRecord) -> str:
        """Return the immutable subject of one service account."""
        value = self._mapping(f"/clients/{record.uuid}/service-account-user").get("id")
        if not isinstance(value, str) or not value:
            raise DeploymentInputError("Keycloak returned no service account subject")
        return value

    def create_client(self, plan: RealmPlan, duty: str, secret: str) -> None:
        """Create or resume one additional client generation with its exact rights."""
        record = plan.clients[duty]
        if self.client(record) is None:
            self._call("POST", "/clients", payload=client_document(plan, duty, secret), allowed=(201,))
        if duty == STATUS_DUTY:
            management = self._list("/clients?clientId=realm-management")[0]["id"]
            role = self._mapping(f"/clients/{management}/roles/view-users")
            for path in (
                f"/users/{self.service_subject(record)}/role-mappings",
                f"/clients/{record.uuid}/scope-mappings",
            ):
                self._call("POST", f"{path}/clients/{management}", payload=[role], allowed=(204,))

    def disable_client(self, record: ClientRecord) -> None:
        """Stop new tokens for one retired client."""
        current = self.client(record)
        if current is not None and current.get("enabled") is not False:
            self._call("PUT", f"/clients/{record.uuid}", payload={**current, "enabled": False}, allowed=(204,))

    def delete_client(self, record: ClientRecord) -> None:
        """Remove one retired client and its service account."""
        if self.client(record) is not None:
            self._call("DELETE", f"/clients/{record.uuid}", allowed=(204,))

    def latest_use(self, record: ClientRecord, duty: str) -> int:
        """Return the server time of the last successful consumer operation, or zero."""
        kind = "CODE_TO_TOKEN" if duty == BROWSER_DUTY else "CLIENT_LOGIN"
        found = self._list(f"/events?type={kind}&client={quote(record.client_id, safe='')}&max=1")
        value = found[0].get("time") if found else 0
        if type(value) is not int:
            raise DeploymentInputError("Keycloak returned a malformed event time")
        return value

    def remove_temporary_clients(self, *, keep: str | None) -> None:
        """Remove each temporary administrator client, with this run's own client last."""
        response = self._send("GET", "/admin/realms/master/clients?max=1000")
        if response.status != 200 or not isinstance(response.data, list):
            raise DeploymentInputError("Keycloak administration clients are unavailable")
        found = [item for item in response.data if str(item.get("clientId", "")).startswith(TEMPORARY_CLIENT_PREFIX)]
        found = [item for item in found if item["clientId"] != keep]
        for item in sorted(found, key=lambda value: value["clientId"] == self._client[0]):
            if self._send("DELETE", f"/admin/realms/master/clients/{item['id']}").status != 204:
                raise DeploymentInputError("a temporary Keycloak administrator client was not removed")

    def verify_realm(self, plan: RealmPlan, retiring: Sequence[ClientRecord] = ()) -> None:
        """Compare the live realm with the complete intent and refuse any drift."""
        actual = self._mapping("")
        expected = _realm_policy(plan)
        drift = [name for name, value in expected.items() if actual.get(name) != value]
        attributes = actual.get("attributes")
        levels = attributes.get("acr.loa.map") if isinstance(attributes, dict) else None
        if drift or not isinstance(levels, str) or json.loads(levels) != {ASSURANCE_LEVEL: 1}:
            raise DeploymentInputError("the live Keycloak realm policy differs from the installation")
        executions = tuple(
            (item.get("providerId"), item.get("requirement"), item.get("level"))
            for item in self._list(f"/authentication/flows/{BROWSER_FLOW}/executions")
        )
        if executions != _EXPECTED_EXECUTIONS:
            raise DeploymentInputError("the live Keycloak login flow does not require both factors")
        if self._list("/identity-provider/instances") or self._list(
            "/components?type=org.keycloak.storage.UserStorageProvider"
        ):
            raise DeploymentInputError("the Keycloak realm must not use an external identity source")
        self._verify_clients(plan, retiring)
        self._verify_users(plan)

    def _verify_clients(self, plan: RealmPlan, retiring: Sequence[ClientRecord]) -> None:
        """Require the exact client set, flows, scopes, mappers, redirects, and service rights."""
        live = {str(item.get("clientId")): item for item in self._list("/clients?max=1000")}
        owned = {record.client_id: record.uuid for record in (*plan.clients.values(), *retiring)}
        if set(live) != _BUILT_IN_CLIENTS | set(owned) or any(live[name].get("id") != owned[name] for name in owned):
            raise DeploymentInputError("the Keycloak realm contains a missing or foreign client")
        if any(live[name].get("enabled") is not False for name in DISABLED_CLIENTS):
            raise DeploymentInputError("an unused built-in Keycloak client is enabled")
        for duty, record in plan.clients.items():
            expected = client_document(plan, duty, "")
            actual = live[record.client_id]
            if not _client_matches(expected, actual):
                raise DeploymentInputError("a live Keycloak client differs from the installation")
            # The account grant and the token scope must both hold the declared rights and no other.
            rights = {"realm-management": {"view-users"}} if duty == STATUS_DUTY else {}
            holders = [f"/clients/{record.uuid}/scope-mappings"]
            if duty != BROWSER_DUTY:
                holders.append(f"/users/{self.service_subject(record)}/role-mappings")
            if any(self._client_roles(path) != rights for path in holders):
                raise DeploymentInputError("a Keycloak client has unexpected realm rights")

    def _client_roles(self, path: str) -> dict[str, set[str]]:
        """Return the direct client roles of one user or one client scope."""
        mapped = self._mapping(path).get("clientMappings", {})
        return {name: {role["name"] for role in value["mappings"]} for name, value in mapped.items()}

    def _verify_users(self, plan: RealmPlan) -> None:
        """Require both retained administrators by identifier, never by name or email."""
        for user, rights in (
            (plan.realm_administrator, {"realm-management": {"realm-admin"}}),
            (plan.application_administrator, {}),
        ):
            actual = self._mapping(f"/users/{user.uuid}")
            if (
                actual.get("id") != user.uuid
                or actual.get("username") != user.username
                or str(actual.get("email", "")).casefold() != user.email.casefold()
                or actual.get("emailVerified") is not True
                or actual.get("enabled") is not True
                or self._client_roles(f"/users/{user.uuid}/role-mappings") != rights
            ):
                raise DeploymentInputError("a retained native administrator differs from the installation")


def _client_matches(expected: JsonObject, actual: JsonObject) -> bool:
    """Compare every declared client field and refuse additional scopes, mappers, or redirects."""
    simple = {
        name: value
        for name, value in expected.items()
        if name not in ("secret", "attributes", "protocolMappers", "defaultClientScopes", "redirectUris")
    }
    # Keycloak adds this scope itself to each client that has a service account.
    native = {"service_account"} if expected["serviceAccountsEnabled"] else set()
    scopes = set(actual.get("defaultClientScopes", []))
    wanted = set(expected["defaultClientScopes"])
    attributes = actual.get("attributes", {})
    mappers = [(item["name"], item["protocolMapper"], item["config"]) for item in expected["protocolMappers"]]
    live_mappers = [
        (item.get("name"), item.get("protocolMapper"), item.get("config")) for item in actual.get("protocolMappers", [])
    ]
    return (
        all(actual.get(name) == value for name, value in simple.items())
        and wanted <= scopes <= wanted | native
        and sorted(actual.get("redirectUris", [])) == sorted(expected["redirectUris"])
        and all(attributes.get(name) == value for name, value in expected["attributes"].items())
        and sorted(live_mappers, key=str) == sorted(mappers, key=str)
    )


def client_credentials(transport: KeycloakTransport, realm: str, client_id: str, secret: str) -> KeycloakResponse:
    """Request one service token."""
    form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret}
    return transport.request("POST", f"/realms/{realm}/protocol/openid-connect/token", form=form)


def credential_accepted(transport: KeycloakTransport, plan: RealmPlan, duty: str, client_id: str, secret: str) -> bool:
    """Prove acceptance or explicit rejection through the client's own protocol flow, and refuse any other answer."""
    if duty != BROWSER_DUTY:
        response = client_credentials(transport, plan.realm, client_id, secret)
        token = response.data.get("access_token") if isinstance(response.data, dict) else None
        return _accepted(response, response.status == 200 and isinstance(token, str) and bool(token))
    # An accepted client with an invalid code receives invalid_grant.
    response = transport.request(
        "POST",
        f"/realms/{plan.realm}/protocol/openid-connect/token",
        form={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": secret,
            "code": "invalid",
            "code_verifier": "invalid-code-verifier-for-client-authentication",
            "redirect_uri": f"{plan.application_url}/oidc/callback/",
        },
    )
    return _accepted(response, response.status == 400 and _token_error(response) == "invalid_grant")


def _token_error(response: KeycloakResponse) -> object:
    """Return the protocol error name of one token response, if it has one."""
    return response.data.get("error") if isinstance(response.data, dict) else None


def _accepted(response: KeycloakResponse, accepted: bool) -> bool:
    """Require an explicit client rejection when a credential is not accepted; an outage proves nothing."""
    rejected = response.status in (400, 401) and _token_error(response) in ("invalid_client", "unauthorized_client")
    if not accepted and not rejected:
        raise DeploymentInputError("Keycloak gave no clear answer about a client credential")
    return accepted


def verify_discovery(transport: KeycloakTransport, plan: RealmPlan) -> None:
    """Require the exact public issuer, endpoints, and a usable signing key set."""
    response = transport.request("GET", f"/realms/{plan.realm}/.well-known/openid-configuration")
    data = response.data if isinstance(response.data, dict) else {}
    protocol = f"{plan.issuer}/protocol/openid-connect"
    expected = {
        "issuer": plan.issuer,
        "authorization_endpoint": f"{protocol}/auth",
        "token_endpoint": f"{protocol}/token",
        "jwks_uri": f"{protocol}/certs",
        "userinfo_endpoint": f"{protocol}/userinfo",
        "end_session_endpoint": f"{protocol}/logout",
    }
    if response.status != 200 or any(data.get(name) != value for name, value in expected.items()):
        raise DeploymentInputError("Keycloak discovery does not name the exact installation issuer")
    keys = transport.request("GET", f"/realms/{plan.realm}/protocol/openid-connect/certs").data
    entries = keys.get("keys", []) if isinstance(keys, dict) else []
    if not any(key.get("use") == "sig" and key.get("alg") == "RS256" for key in entries):
        raise DeploymentInputError("Keycloak publishes no approved signing key")
