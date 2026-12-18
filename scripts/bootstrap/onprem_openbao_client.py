"""Zero-argv HTTPS REST protocol and policy/auth/PKI/KV client for dedicated OpenBao."""

from __future__ import annotations

import base64
import http.client
import json
import secrets
import socket
import ssl
import string
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from installation.settings_onprem import OpenbaoPkiRole, OpenbaoPkiSettings, OpenbaoSettings

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_types import JsonObject

MAX_RESPONSE_BYTES = 1024 * 1024
FOUNDATION_ADMIN_POLICY = "bigrae-foundation-admin"
FOUNDATION_OPERATOR_ROLE = "foundation-operator"
FOUNDATION_OPERATOR_SUBJECT = "system:serviceaccount:bigrae-openbao:openbao-foundation-admin"
FOUNDATION_PROBE_POLICY = "bigrae-foundation-probe"
FOUNDATION_PROBE_ROLE = "foundation-auth-probe"
FOUNDATION_PROBE_SUBJECT = "system:serviceaccount:bigrae-openbao:openbao-auth-probe"

# Fixed literal HTTPS relay executed on a platform host over SSH stdin; zero secrets enter argv or files.
_SSH_HTTPS_RELAY = """
import http.client, json, socket, ssl, sys
from urllib.parse import urlsplit

req = json.loads(sys.stdin.read())
parsed = urlsplit(req["url"])
if parsed.scheme != "https" or not parsed.hostname:
    raise SystemExit(2)
port = parsed.port or 443
path_q = parsed.path + (f"?{parsed.query}" if parsed.query else "")
ctx = ssl.create_default_context(cadata=req["ca_pem"])
ctx.minimum_version = ssl.TLSVersion.TLSv1_2
ctx.check_hostname = True
ctx.verify_mode = ssl.CERT_REQUIRED
body = json.dumps(req["payload"]).encode("utf-8") if req.get("payload") is not None else None
headers = {"Accept": "application/json", "Connection": "close"}
if body is not None:
    headers["Content-Type"] = "application/json"
if req.get("token"):
    headers["X-Vault-Token"] = req["token"]

class _Conn(http.client.HTTPSConnection):
    def connect(self):
        target = req.get("connect_address") or self.host
        raw_sock = socket.create_connection((target, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)

conn = _Conn(parsed.hostname, port=port, context=ctx, timeout=30)
try:
    conn.request(req["method"], path_q, body=body, headers=headers)
    resp = conn.getresponse()
    raw = resp.read(1048577)
    status = resp.status
finally:
    conn.close()
if len(raw) > 1048576:
    raise SystemExit(2)
if not raw.strip():
    data = {}
else:
    text = raw.decode("utf-8")
    try:
        loaded = json.loads(text)
    except ValueError:
        data = {"text": text}
    else:
        if not isinstance(loaded, dict):
            raise SystemExit(2)
        data = loaded
print(json.dumps({"status": status, "data": data}))
""".strip()


@dataclass(frozen=True)
class OpenbaoEndpoint:
    """One verified HTTPS endpoint, pinned listener CA, and optional direct Pod IP target."""

    url: str
    ca_pem: str
    connect_address: str | None = None
    host_name: str | None = None


@dataclass(frozen=True)
class OpenbaoResponse:
    """Bounded HTTP status and parsed JSON object; raw bodies never leak into errors."""

    status: int
    data: JsonObject


class OpenbaoTransport(Protocol):
    """Transport seam shared by live local OpenBao servers and SSH-relayed cluster Pods."""

    def request(
        self,
        endpoint: OpenbaoEndpoint,
        method: str,
        path: str,
        *,
        token: str | None = None,
        payload: Mapping[str, object] | None = None,
    ) -> OpenbaoResponse:
        """Send one HTTPS JSON request without placing credentials in process argv."""


class _TargetHttpsConnection(http.client.HTTPSConnection):
    """Connect TCP to an explicit Pod or local IP while verifying TLS SNI against the endpoint hostname."""

    def __init__(
        self,
        tls_host: str,
        port: int,
        *,
        connect_address: str | None,
        context: ssl.SSLContext,
        timeout: float,
    ) -> None:
        super().__init__(tls_host, port=port, context=context, timeout=timeout)
        self._connect_address = connect_address or tls_host

    def connect(self) -> None:
        raw_sock = socket.create_connection((self._connect_address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)


def _decode_openbao_body(status: int, raw: bytes) -> OpenbaoResponse:
    """Decode bounded OpenBao JSON or UTF-8 PEM response bodies consistently across transports."""
    if len(raw) > MAX_RESPONSE_BYTES:
        raise DeploymentInputError("OpenBao response exceeded its size bound")
    if not raw.strip():
        return OpenbaoResponse(status=status, data={})
    try:
        text_body = raw.decode("utf-8")
    except UnicodeError:
        raise DeploymentInputError("OpenBao response was not valid UTF-8") from None
    try:
        parsed = json.loads(text_body)
    except ValueError:
        return OpenbaoResponse(status=status, data={"text": text_body})
    if not isinstance(parsed, dict):
        raise DeploymentInputError("OpenBao response was not a JSON object")
    return OpenbaoResponse(status=status, data=parsed)


class DirectHttpsTransport:
    """Direct TLS client with pinned CA verification for local or live-process tests."""

    def __init__(self, *, timeout: float = 30.0) -> None:
        self.timeout = timeout

    def request(
        self,
        endpoint: OpenbaoEndpoint,
        method: str,
        path: str,
        *,
        token: str | None = None,
        payload: Mapping[str, object] | None = None,
    ) -> OpenbaoResponse:
        """Send one TLS-verified HTTPS request to an OpenBao `/v1/` endpoint."""
        parsed = urlsplit(endpoint.url)
        if parsed.scheme != "https" or not parsed.hostname or not path.startswith("/v1/"):
            raise DeploymentInputError("OpenBao requests require an HTTPS endpoint and a /v1/ API path")
        context = ssl.create_default_context(cadata=endpoint.ca_pem)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        body = json.dumps(dict(payload)).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Vault-Token"] = token
        conn = _TargetHttpsConnection(
            parsed.hostname,
            parsed.port or 443,
            connect_address=endpoint.connect_address,
            context=context,
            timeout=self.timeout,
        )
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            status = resp.status
        except (OSError, http.client.HTTPException, ValueError):
            raise DeploymentInputError("OpenBao HTTPS transport connection or TLS verification failed") from None
        finally:
            conn.close()
        return _decode_openbao_body(status, raw)


class SshPodHttpsTransport:
    """Relay HTTPS requests from a platform host over SSH stdin without remote temp files or argv secrets."""

    def __init__(
        self,
        access: HostAccess,
        *,
        host_access: Mapping[str, HostAccess] | None = None,
    ) -> None:
        self.access = access
        self.host_access = dict(host_access) if host_access is not None else {}

    def request(
        self,
        endpoint: OpenbaoEndpoint,
        method: str,
        path: str,
        *,
        token: str | None = None,
        payload: Mapping[str, object] | None = None,
    ) -> OpenbaoResponse:
        """Relay one HTTPS request over authenticated SSH stdin to an OpenBao Pod."""
        if not endpoint.url.startswith("https://") or not path.startswith("/v1/"):
            raise DeploymentInputError("OpenBao requests require an HTTPS endpoint and a /v1/ API path")
        envelope = {
            "url": endpoint.url.rstrip("/") + path,
            "connect_address": endpoint.connect_address,
            "method": method,
            "ca_pem": endpoint.ca_pem,
            "token": token,
            "payload": dict(payload) if payload is not None else None,
        }
        target_access = self.host_access.get(endpoint.host_name or "", self.access)
        result = target_access.run(["python3", "-c", _SSH_HTTPS_RELAY], input_text=json.dumps(envelope), check=False)
        if result.returncode != 0:
            raise DeploymentInputError("OpenBao cluster relay command or TLS verification failed")
        try:
            parsed = json.loads(result.stdout)
            status = parsed["status"]
            data = parsed["data"]
            if type(status) is not int or not isinstance(data, dict):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise DeploymentInputError("OpenBao cluster relay returned a malformed envelope") from None
        return OpenbaoResponse(status=status, data=data)


def _foundation_admin_policy_json(deployment_name: str) -> str:
    """Closed operator policy: Day-2 PKI and KV rotation without JWT/policy/audit/root escalation."""
    paths: dict[str, object] = {
        "pki_int/intermediate/generate/internal": {"capabilities": ["create", "update"]},
        "pki_int/intermediate/set-signed": {"capabilities": ["create", "update"]},
        "pki_int/config/urls": {"capabilities": ["create", "read", "update"]},
        "pki_int/config/issuers": {"capabilities": ["create", "read", "update"]},
        "pki_int/issuers": {"capabilities": ["list"]},
        "pki_int/issuer/*": {"capabilities": ["read", "update"]},
        "pki_int/issuer/*/crl/pem": {"capabilities": ["read"]},
        "pki_int/roles/*": {"capabilities": ["create", "read", "update", "delete", "list"]},
        "pki_int/issue/*": {"capabilities": ["create", "update"]},
        "pki_int/revoke": {"capabilities": ["create", "update"]},
        "pki_int/crl/rotate": {"capabilities": ["read"]},
        "pki_int/crl/pem": {"capabilities": ["read"]},
        f"secret/data/{deployment_name}/*": {"capabilities": ["create", "read", "update"]},
        f"secret/metadata/{deployment_name}/*": {"capabilities": ["read", "list", "delete"]},
        f"secret/destroy/{deployment_name}/*": {"capabilities": ["create", "update"]},
        "sys/storage/raft/configuration": {"capabilities": ["read"]},
        "auth/token/lookup-self": {"capabilities": ["read"]},
        "auth/token/renew-self": {"capabilities": ["update"]},
        "auth/token/revoke-self": {"capabilities": ["update"]},
    }
    return json.dumps({"path": paths}, sort_keys=True)


def _workload_policy_json(
    deployment_name: str,
    kv_read_duties: Sequence[str],
    pki_roles: Sequence[OpenbaoPkiRole],
) -> str:
    """Duty-scoped workload ACL policy with server-enforced PKI SAN parameter restrictions."""
    paths: dict[str, object] = {
        "auth/token/lookup-self": {"capabilities": ["read"]},
        "auth/token/renew-self": {"capabilities": ["update"]},
        "auth/token/revoke-self": {"capabilities": ["update"]},
    }
    for duty in sorted(kv_read_duties):
        paths[f"secret/data/{deployment_name}/{duty}/*"] = {"capabilities": ["read"]}
        paths[f"secret/data/{deployment_name}/{duty}"] = {"capabilities": ["read"]}
    for role in sorted(pki_roles, key=lambda item: item.name):
        allowed_params: dict[str, list[str]] = {
            "common_name": list(role.allowed_dns_names),
            "alt_names": [],
            "ttl": [],
            "format": ["pem", "pem_bundle"],
        }
        if role.allowed_ip_sans:
            allowed_params["ip_sans"] = [str(ip) for ip in role.allowed_ip_sans]
        paths[f"pki_int/issue/{role.name}"] = {
            "capabilities": ["create", "update"],
            "allowed_parameters": allowed_params,
        }
    return json.dumps({"path": paths}, sort_keys=True)


_GENERATE_ROOT_ATTEMPT_PATH = "/v1/sys/generate-root/attempt"


def _select_imported_issuer_ref(imported_data: object) -> str:
    """Choose the keyed intermediate issuer UUID from OpenBao `set-signed` response data."""
    if not isinstance(imported_data, dict):
        return "default"
    mapping = imported_data.get("mapping")
    keyed_issuers = (
        [str(issuer_id) for issuer_id, key_id in mapping.items() if issuer_id and key_id]
        if isinstance(mapping, dict)
        else []
    )
    imported_issuers = keyed_issuers or imported_data.get("imported_issuers") or []
    return str(imported_issuers[0]) if isinstance(imported_issuers, list) and imported_issuers else "default"


def _decode_otp_root_token(encoded_token: str, otp: str) -> str:
    """Decode an OTP-XORed base64 root token returned by OpenBao `generate-root/update`."""
    padded = encoded_token + "=" * (-len(encoded_token) % 4)
    try:
        xored = base64.b64decode(padded.encode("ascii"))
        otp_bytes = otp.encode("ascii")
        if len(xored) != len(otp_bytes):
            raise ValueError
        token_bytes = bytes(left ^ right for left, right in zip(xored, otp_bytes, strict=True))
        return token_bytes.decode("ascii")
    except ValueError:
        raise DeploymentInputError("OpenBao encoded recovery root token could not be decoded") from None


def _nonempty_str_fields(data: Mapping[str, object], names: Sequence[str]) -> bool:
    """Return True when every key in `names` maps to a non-empty string."""
    return all(isinstance(data.get(name), str) and bool(data.get(name)) for name in names)


def _parse_issued_leaf_bundle(data: object) -> dict[str, str]:
    """Validate and normalize the certificate, key, CA chain, and serial returned by `pki_int/issue`."""
    if not isinstance(data, dict) or not _nonempty_str_fields(
        data, ("certificate", "private_key", "issuing_ca", "serial_number")
    ):
        raise DeploymentInputError("OpenBao PKI issuance returned an incomplete certificate bundle")
    issuing_ca = str(data["issuing_ca"])
    chain = data.get("ca_chain") or [issuing_ca]
    if not isinstance(chain, list) or not all(isinstance(item, str) for item in chain):
        raise DeploymentInputError("OpenBao PKI issuance returned an incomplete certificate bundle")
    return {
        "certificate": str(data["certificate"]).strip() + "\n",
        "private_key": str(data["private_key"]).strip() + "\n",
        "issuing_ca": issuing_ca.strip() + "\n",
        "ca_chain": "\n".join(item.strip() for item in chain) + "\n",
        "serial_number": str(data["serial_number"]).lower(),
    }


class OpenbaoClient:
    """High-integrity OpenBao REST client enforcing value-free errors and closed policies."""

    def __init__(self, transport: OpenbaoTransport | None = None) -> None:
        self.transport = transport or DirectHttpsTransport()

    def _expect(
        self,
        endpoint: OpenbaoEndpoint,
        method: str,
        path: str,
        *,
        token: str | None = None,
        payload: Mapping[str, object] | None = None,
        allowed_statuses: Sequence[int] = (200, 204),
        error: DeploymentInputError,
    ) -> OpenbaoResponse:
        response = self.transport.request(endpoint, method, path, token=token, payload=payload)
        if response.status not in allowed_statuses:
            raise error
        return response

    def health(self, endpoint: OpenbaoEndpoint) -> JsonObject:
        """Query /v1/sys/health without trusting HTTP 200 alone; inspect initialized and sealed states."""
        response = self._expect(
            endpoint,
            "GET",
            "/v1/sys/health",
            allowed_statuses=(200, 429, 472, 473, 501, 503),
            error=DeploymentInputError("OpenBao health check failed"),
        )
        if not isinstance(response.data.get("initialized"), bool) or not isinstance(response.data.get("sealed"), bool):
            raise DeploymentInputError("OpenBao health payload lacked initialized or sealed flags")
        return response.data

    def initialize(
        self,
        endpoint: OpenbaoEndpoint,
        *,
        secret_shares: int = 3,
        secret_threshold: int = 2,
    ) -> tuple[list[str], str]:
        """Initialize a fresh cluster with 3 Shamir shares and threshold 2; never call on an initialized node."""
        response = self._expect(
            endpoint,
            "PUT",
            "/v1/sys/init",
            payload={"secret_shares": secret_shares, "secret_threshold": secret_threshold},
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao Shamir initialization failed"),
        )
        shares = response.data.get("keys_base64") or response.data.get("keys")
        root_token = response.data.get("root_token")
        if (
            not isinstance(shares, list)
            or len(shares) != secret_shares
            or not all(isinstance(item, str) and item for item in shares)
            or not isinstance(root_token, str)
            or not root_token
        ):
            raise DeploymentInputError("OpenBao initialization returned incomplete key material")
        return list(shares), root_token

    def unseal_member(self, endpoint: OpenbaoEndpoint, shares: Sequence[str]) -> JsonObject:
        """Feed threshold Shamir shares to one sealed member and verify it transitions to unsealed."""
        if len(shares) < 2:
            raise DeploymentInputError("OpenBao unseal requires at least the two-share threshold")
        state = self.health(endpoint)
        if not state["initialized"]:
            raise DeploymentInputError("cannot unseal an uninitialized OpenBao member")
        if not state["sealed"]:
            return state
        # Reset partial unseal progress first so stale partial shares cannot corrupt the threshold attempt.
        self._expect(
            endpoint,
            "PUT",
            "/v1/sys/unseal",
            payload={"reset": True},
            error=DeploymentInputError("OpenBao unseal reset failed"),
        )
        for share in shares:
            resp = self._expect(
                endpoint,
                "PUT",
                "/v1/sys/unseal",
                payload={"key": share},
                allowed_statuses=(200,),
                error=DeploymentInputError("OpenBao unseal share submission failed"),
            )
            if resp.data.get("sealed") is False:
                return self.health(endpoint)
        # During an initial Shamir Raft follower join, OpenBao caches the threshold shares
        # and unseals asynchronously once the 2s retry_join challenge and Raft replication finish.
        for _ in range(60):
            settled = self.health(endpoint)
            if settled["initialized"] and not settled["sealed"]:
                return settled
            time.sleep(0.25)
        raise DeploymentInputError("OpenBao member remained sealed after submitting threshold shares")

    def join_raft(self, endpoint: OpenbaoEndpoint, *, leader_api_addr: str, leader_ca_pem: str) -> None:
        """Join an uninitialized Raft follower to the active leader over verified TLS."""
        self._expect(
            endpoint,
            "POST",
            "/v1/sys/storage/raft/join",
            payload={
                "leader_api_addr": leader_api_addr,
                "leader_ca_cert": leader_ca_pem,
                "retry": True,
            },
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao Raft follower join failed"),
        )

    def raft_voters(self, endpoint: OpenbaoEndpoint, token: str) -> list[str]:
        """Read the committed Raft cluster configuration and return voter node IDs."""
        resp = self._expect(
            endpoint,
            "GET",
            "/v1/sys/storage/raft/configuration",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao Raft configuration readback failed"),
        )
        servers = resp.data.get("data", {}).get("config", {}).get("servers", [])
        if not isinstance(servers, list):
            raise DeploymentInputError("OpenBao Raft configuration lacked server list")
        return sorted(
            str(item["node_id"])
            for item in servers
            if isinstance(item, dict) and item.get("voter") is True and item.get("node_id")
        )

    def verify_file_audit_active(self, endpoint: OpenbaoEndpoint, token: str) -> None:
        """Require the declarative hashed file audit device to be active before auth or secret use."""
        current = self._expect(
            endpoint,
            "GET",
            "/v1/sys/audit",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao audit inventory query failed"),
        )
        devices = current.data.get("data", current.data)
        if not isinstance(devices, dict) or "file/" not in devices:
            raise DeploymentInputError("OpenBao declarative file audit device is not active")

    def ensure_mounts_and_kv_config(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        kv_max_versions: int,
        intermediate_ttl_hours: int,
    ) -> None:
        """Idempotently enable JWT auth, CAS-enforced KV v2, and the internal PKI intermediate mount."""
        auths = self._expect(
            endpoint,
            "GET",
            "/v1/sys/auth",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao auth inventory read failed"),
        )
        auth_map = auths.data.get("data", auths.data)
        if not isinstance(auth_map, dict) or "jwt/" not in auth_map:
            self._expect(
                endpoint,
                "POST",
                "/v1/sys/auth/jwt",
                token=token,
                payload={"type": "jwt"},
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao JWT auth mount activation failed"),
            )

        mounts = self._expect(
            endpoint,
            "GET",
            "/v1/sys/mounts",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao secrets mount inventory read failed"),
        )
        mount_map = mounts.data.get("data", mounts.data)
        if not isinstance(mount_map, dict) or "secret/" not in mount_map:
            self._expect(
                endpoint,
                "POST",
                "/v1/sys/mounts/secret",
                token=token,
                payload={"type": "kv", "options": {"version": "2"}},
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao KV v2 mount activation failed"),
            )
        # KV v2 runs a brief asynchronous storage upgrade immediately after mount creation,
        # during which /v1/secret/config transiently returns HTTP 400.
        kv_cfg_payload = {"max_versions": kv_max_versions, "cas_required": True}
        for _ in range(20):
            kv_resp = self.transport.request(
                endpoint,
                "POST",
                "/v1/secret/config",
                token=token,
                payload=kv_cfg_payload,
            )
            if kv_resp.status in (200, 204):
                break
            time.sleep(0.25)
        else:
            raise DeploymentInputError("OpenBao KV v2 CAS and version-cap configuration failed")

        max_lease = f"{intermediate_ttl_hours}h"
        if not isinstance(mount_map, dict) or "pki_int/" not in mount_map:
            self._expect(
                endpoint,
                "POST",
                "/v1/sys/mounts/pki_int",
                token=token,
                payload={"type": "pki", "config": {"max_lease_ttl": max_lease}},
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao PKI intermediate mount activation failed"),
            )
        else:
            self._expect(
                endpoint,
                "POST",
                "/v1/sys/mounts/pki_int/tune",
                token=token,
                payload={"max_lease_ttl": max_lease},
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao PKI intermediate mount tuning failed"),
            )

    def install_acl_policies(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        deployment_name: str,
        settings: OpenbaoSettings,
    ) -> None:
        """Install closed ACL policies for foundation operator and declared workload JWT roles (root step)."""
        pki_by_name = {role.name: role for role in settings.pki.roles}
        self._expect(
            endpoint,
            "PUT",
            f"/v1/sys/policies/acl/{FOUNDATION_ADMIN_POLICY}",
            token=token,
            payload={"policy": _foundation_admin_policy_json(deployment_name)},
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao foundation operator ACL installation failed"),
        )
        self._expect(
            endpoint,
            "PUT",
            f"/v1/sys/policies/acl/{FOUNDATION_PROBE_POLICY}",
            token=token,
            payload={"policy": _workload_policy_json(deployment_name, (), ())},
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao foundation auth-probe ACL installation failed"),
        )
        for jwt_role in settings.jwt_roles:
            policy_name = f"bigrae-workload-{jwt_role.name}"
            referenced_pki = [pki_by_name[name] for name in jwt_role.pki_issue_roles]
            self._expect(
                endpoint,
                "PUT",
                f"/v1/sys/policies/acl/{policy_name}",
                token=token,
                payload={
                    "policy": _workload_policy_json(
                        deployment_name,
                        jwt_role.kv_read_duties,
                        referenced_pki,
                    )
                },
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao workload ACL policy installation failed"),
            )

    def configure_jwt_auth_and_roles(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        settings: OpenbaoSettings,
        issuer: str,
        pem_pubkeys: Sequence[str],
        supported_algs: Sequence[str],
    ) -> None:
        """Configure local JWKS verification keys and exact subject/audience JWT role bindings."""
        if not issuer or not pem_pubkeys or not supported_algs:
            raise DeploymentInputError("OpenBao JWT configuration requires issuer, public keys, and algorithms")
        self._expect(
            endpoint,
            "POST",
            "/v1/auth/jwt/config",
            token=token,
            payload={
                "jwt_validation_pubkeys": list(pem_pubkeys),
                "bound_issuer": issuer,
                "jwt_supported_algs": list(supported_algs),
            },
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao JWT verification key configuration failed"),
        )
        self._expect(
            endpoint,
            "POST",
            f"/v1/auth/jwt/role/{FOUNDATION_OPERATOR_ROLE}",
            token=token,
            payload={
                "role_type": "jwt",
                "user_claim": "sub",
                "bound_audiences": [settings.jwt_audience],
                "bound_subject": FOUNDATION_OPERATOR_SUBJECT,
                "token_policies": [FOUNDATION_ADMIN_POLICY],
                # OpenBao JWT role policy and TTL settings, not credential values.
                "token_no_default_policy": True,  # nosec B105
                "token_ttl": 600,  # nosec B105
                "token_max_ttl": 900,  # nosec B105
                "clock_skew_leeway": 15,
                "expiration_leeway": 0,
                "not_before_leeway": 15,
            },
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao foundation-operator JWT role configuration failed"),
        )
        self._expect(
            endpoint,
            "POST",
            f"/v1/auth/jwt/role/{FOUNDATION_PROBE_ROLE}",
            token=token,
            payload={
                "role_type": "jwt",
                "user_claim": "sub",
                "bound_audiences": [settings.jwt_audience],
                "bound_subject": FOUNDATION_PROBE_SUBJECT,
                "token_policies": [FOUNDATION_PROBE_POLICY],
                # OpenBao JWT role policy flag, not a credential value.
                "token_no_default_policy": True,  # nosec B105
                "token_ttl": settings.token_ttl_seconds,
                "token_max_ttl": settings.token_max_ttl_seconds,
                "clock_skew_leeway": 15,
                "expiration_leeway": 0,
                "not_before_leeway": 15,
            },
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao foundation auth-probe JWT role configuration failed"),
        )
        for jwt_role in settings.jwt_roles:
            self._expect(
                endpoint,
                "POST",
                f"/v1/auth/jwt/role/{jwt_role.name}",
                token=token,
                payload={
                    "role_type": "jwt",
                    "user_claim": "sub",
                    "bound_audiences": [settings.jwt_audience],
                    "bound_subject": f"system:serviceaccount:{jwt_role.namespace}:{jwt_role.service_account}",
                    "token_policies": [f"bigrae-workload-{jwt_role.name}"],
                    # OpenBao JWT role policy flag, not a credential value.
                    "token_no_default_policy": True,  # nosec B105
                    "token_ttl": settings.token_ttl_seconds,
                    "token_max_ttl": settings.token_max_ttl_seconds,
                    "clock_skew_leeway": 15,
                    "expiration_leeway": 0,
                    "not_before_leeway": 15,
                },
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao workload JWT role configuration failed"),
            )

    def login_jwt(self, endpoint: OpenbaoEndpoint, *, role: str, jwt: str) -> tuple[str, int, bool]:
        """Authenticate a workload or operator JWT; returned token is independent of the bootstrap root."""
        resp = self._expect(
            endpoint,
            "POST",
            "/v1/auth/jwt/login",
            payload={"role": role, "jwt": jwt},
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao JWT authentication denied"),
        )
        auth = resp.data.get("auth")
        if (
            not isinstance(auth, dict)
            or not isinstance(auth.get("client_token"), str)
            or not auth["client_token"]
            or type(auth.get("lease_duration")) is not int
            or type(auth.get("renewable")) is not bool
        ):
            raise DeploymentInputError("OpenBao JWT login returned an invalid auth block")
        return auth["client_token"], auth["lease_duration"], auth["renewable"]

    def renew_self(self, endpoint: OpenbaoEndpoint, token: str, *, increment_seconds: int | None = None) -> int:
        """Renew a renewable token within its maximum TTL; returns the new lease duration."""
        payload = {"increment": f"{increment_seconds}s"} if increment_seconds is not None else {}
        resp = self._expect(
            endpoint,
            "POST",
            "/v1/auth/token/renew-self",
            token=token,
            payload=payload,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao token renewal failed or exceeded maximum TTL"),
        )
        duration = resp.data.get("auth", {}).get("lease_duration")
        if type(duration) is not int:
            raise DeploymentInputError("OpenBao token renewal returned no lease duration")
        return duration

    def lookup_self(self, endpoint: OpenbaoEndpoint, token: str) -> JsonObject:
        """Verify whether a token remains valid."""
        resp = self._expect(
            endpoint,
            "GET",
            "/v1/auth/token/lookup-self",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao token lookup denied"),
        )
        data = resp.data.get("data")
        if not isinstance(data, dict):
            raise DeploymentInputError("OpenBao token lookup returned no token metadata")
        return data

    def revoke_self(self, endpoint: OpenbaoEndpoint, token: str) -> None:
        """Permanently revoke the caller's own token (used for bootstrap and emergency root cleanup)."""
        self._expect(
            endpoint,
            "POST",
            "/v1/auth/token/revoke-self",
            token=token,
            payload={},
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao self-token revocation failed"),
        )

    def _list_token_accessors(self, endpoint: OpenbaoEndpoint, root_token: str) -> list[object]:
        """List all active OpenBao token accessors via GET list or LIST fallback."""
        listed = self.transport.request(endpoint, "GET", "/v1/auth/token/accessors?list=true", token=root_token)
        if listed.status != 200:
            listed = self.transport.request(endpoint, "LIST", "/v1/auth/token/accessors", token=root_token)
        if listed.status != 200:
            raise DeploymentInputError("OpenBao token accessor inventory query failed")
        accessors = listed.data.get("data", {}).get("keys")
        if not isinstance(accessors, list):
            raise DeploymentInputError("OpenBao token accessor inventory lacked keys")
        return accessors

    def _revoke_accessor_if_root(self, endpoint: OpenbaoEndpoint, root_token: str, accessor: str) -> None:
        """Inspect one token accessor and revoke it if it carries the `root` policy."""
        looked_up = self.transport.request(
            endpoint,
            "POST",
            "/v1/auth/token/lookup-accessor",
            token=root_token,
            payload={"accessor": accessor},
        )
        if looked_up.status in (400, 404):
            return
        if looked_up.status != 200:
            raise DeploymentInputError("OpenBao token accessor inspection failed")
        policies = looked_up.data.get("data", {}).get("policies")
        if isinstance(policies, list) and "root" in policies:
            self._expect(
                endpoint,
                "POST",
                "/v1/auth/token/revoke-accessor",
                token=root_token,
                payload={"accessor": accessor},
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao orphaned root token revocation failed"),
            )

    def revoke_all_root_tokens(self, endpoint: OpenbaoEndpoint, root_token: str) -> None:
        """Sweep and revoke every surviving root-policy token accessor before revoking the caller root token."""
        self_meta = self.lookup_self(endpoint, root_token)
        self_accessor = str(self_meta.get("accessor") or "")
        for item in self._list_token_accessors(endpoint, root_token):
            accessor = str(item)
            if accessor and accessor != self_accessor:
                self._revoke_accessor_if_root(endpoint, root_token, accessor)
        self.revoke_self(endpoint, root_token)
        revoked_check = self.transport.request(endpoint, "GET", "/v1/auth/token/lookup-self", token=root_token)
        if revoked_check.status != 403:
            raise DeploymentInputError("bootstrap root token remained valid after revoke-self")

    def _submit_root_recovery_shares(
        self,
        endpoint: OpenbaoEndpoint,
        shares: Sequence[str],
        nonce: str,
    ) -> str:
        """Submit Shamir unseal shares until the root-generation ceremony returns an encoded token."""
        encoded_token: object = None
        for share in shares:
            updated = self._expect(
                endpoint,
                "PUT",
                "/v1/sys/generate-root/update",
                payload={"key": share, "nonce": nonce},
                allowed_statuses=(200,),
                error=DeploymentInputError("OpenBao root generation share submission failed"),
            )
            if updated.data.get("complete") is True:
                encoded_token = updated.data.get("encoded_token") or updated.data.get("encoded_root_token")
                break
        if not isinstance(encoded_token, str) or not encoded_token:
            raise DeploymentInputError("OpenBao root generation did not complete with supplied shares")
        return encoded_token

    def generate_emergency_root_token(self, endpoint: OpenbaoEndpoint, shares: Sequence[str]) -> str:
        """Run an in-memory OTP root-generation ceremony for interrupted-bootstrap recovery only."""
        if len(shares) < 2:
            raise DeploymentInputError("emergency root recovery requires threshold unseal shares")
        self.transport.request(endpoint, "DELETE", _GENERATE_ROOT_ATTEMPT_PATH)
        status_resp = self._expect(
            endpoint,
            "GET",
            _GENERATE_ROOT_ATTEMPT_PATH,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao root generation status query failed"),
        )
        raw_len = status_resp.data.get("otp_length", 28)
        otp_length = raw_len if type(raw_len) is int and 16 <= raw_len <= 64 else 28
        otp = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(otp_length))
        started = self._expect(
            endpoint,
            "PUT",
            _GENERATE_ROOT_ATTEMPT_PATH,
            payload={"otp": otp},
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao root generation attempt start failed"),
        )
        nonce = started.data.get("nonce")
        if not isinstance(nonce, str) or not nonce:
            raise DeploymentInputError("OpenBao root generation returned no ceremony nonce")
        encoded_token = self._submit_root_recovery_shares(endpoint, shares, nonce)
        return _decode_otp_root_token(encoded_token, otp)

    def generate_intermediate_csr(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        common_name: str,
        ttl_hours: int,
    ) -> str:
        """Generate an internal EC P-256 intermediate private key inside OpenBao and return only its CSR."""
        resp = self._expect(
            endpoint,
            "POST",
            "/v1/pki_int/intermediate/generate/internal",
            token=token,
            payload={
                "common_name": common_name,
                "key_type": "ec",
                "key_bits": 256,
                "ttl": f"{ttl_hours}h",
                "exclude_cn_from_sans": True,
            },
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao internal intermediate CSR generation failed"),
        )
        csr = resp.data.get("data", {}).get("csr")
        if not isinstance(csr, str) or "BEGIN CERTIFICATE REQUEST" not in csr:
            raise DeploymentInputError("OpenBao did not return a valid PKCS#10 intermediate CSR")
        return csr.strip() + "\n"

    def install_signed_intermediate_and_roles(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        signed_chain_pem: str,
        service_url: str,
        pki: OpenbaoPkiSettings,
    ) -> str:
        """Import the offline-root-signed intermediate certificate, set issuer/CRL URLs, and reconcile PKI roles."""
        imported = self._expect(
            endpoint,
            "POST",
            "/v1/pki_int/intermediate/set-signed",
            token=token,
            payload={"certificate": signed_chain_pem},
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao signed intermediate import failed"),
        )
        issuer_ref = _select_imported_issuer_ref(imported.data.get("data"))
        if issuer_ref != "default":
            self._expect(
                endpoint,
                "POST",
                "/v1/pki_int/config/issuers",
                token=token,
                payload={"default": issuer_ref, "default_follows_latest_issuer": True},
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao default PKI issuer selection failed"),
            )
        base = service_url.rstrip("/")
        self._expect(
            endpoint,
            "POST",
            "/v1/pki_int/config/urls",
            token=token,
            payload={
                "issuing_certificates": [f"{base}/v1/pki_int/ca"],
                "crl_distribution_points": [f"{base}/v1/pki_int/crl"],
            },
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao PKI issuer and CRL URL configuration failed"),
        )
        for role in pki.roles:
            self._expect(
                endpoint,
                "POST",
                f"/v1/pki_int/roles/{role.name}",
                token=token,
                payload={
                    "issuer_ref": "default",
                    "allowed_domains": list(role.allowed_dns_names),
                    "allow_bare_domains": True,
                    "allow_subdomains": False,
                    "allow_glob_domains": False,
                    "allow_any_name": False,
                    "allow_localhost": False,
                    "enforce_hostnames": True,
                    "allow_ip_sans": bool(role.allowed_ip_sans),
                    "server_flag": role.server_flag,
                    "client_flag": role.client_flag,
                    "key_type": "ec",
                    "key_bits": 256,
                    "ttl": f"{pki.leaf_ttl_hours}h",
                    "max_ttl": f"{pki.leaf_max_ttl_hours}h",
                    "no_store": False,
                    "generate_lease": False,
                },
                allowed_statuses=(200, 204),
                error=DeploymentInputError("OpenBao PKI role configuration failed"),
            )
        return issuer_ref

    def issue_leaf_certificate(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        role: OpenbaoPkiRole,
        common_name: str,
        alt_names: Sequence[str] = (),
        ip_sans: Sequence[str] = (),
        ttl_hours: int | None = None,
    ) -> dict[str, str]:
        """Issue a SAN-validated leaf certificate from the active intermediate issuer."""
        admitted_dns = set(role.allowed_dns_names)
        admitted_ips = {str(ip) for ip in role.allowed_ip_sans}
        if common_name not in admitted_dns or any(name not in admitted_dns for name in alt_names):
            raise DeploymentInputError("requested PKI certificate DNS name is outside the role allowlist")
        if any(ip not in admitted_ips for ip in ip_sans):
            raise DeploymentInputError("requested PKI certificate IP SAN is outside the role allowlist")
        payload: dict[str, object] = {"common_name": common_name, "format": "pem"}
        if alt_names:
            payload["alt_names"] = ",".join(alt_names)
        if ip_sans:
            payload["ip_sans"] = ",".join(ip_sans)
        if ttl_hours is not None:
            payload["ttl"] = f"{ttl_hours}h"
        resp = self._expect(
            endpoint,
            "POST",
            f"/v1/pki_int/issue/{role.name}",
            token=token,
            payload=payload,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao PKI leaf certificate issuance failed"),
        )
        return _parse_issued_leaf_bundle(resp.data.get("data"))

    def default_pki_issuer_ref(self, endpoint: OpenbaoEndpoint, token: str) -> str:
        """Read the active default PKI issuer UUID from /v1/pki_int/config/issuers."""
        resp = self._expect(
            endpoint,
            "GET",
            "/v1/pki_int/config/issuers",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao default PKI issuer query failed"),
        )
        default_ref = resp.data.get("data", {}).get("default")
        if not isinstance(default_ref, str) or not default_ref:
            raise DeploymentInputError("OpenBao PKI mount has no configured default issuer")
        return default_ref

    def revoke_certificate_and_read_crl(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        serial_number: str,
        issuer_ref: str = "default",
    ) -> str:
        """Revoke a retired leaf certificate serial, rebuild CRLs, and return the issuing CA's PEM CRL."""
        self._expect(
            endpoint,
            "POST",
            "/v1/pki_int/revoke",
            token=token,
            payload={"serial_number": serial_number},
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao PKI certificate revocation failed"),
        )
        self._expect(
            endpoint,
            "GET",
            "/v1/pki_int/crl/rotate",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao PKI CRL rotation failed"),
        )
        crl_path = "/v1/pki_int/crl/pem" if issuer_ref == "default" else f"/v1/pki_int/issuer/{issuer_ref}/crl/pem"
        crl_resp = self._expect(
            endpoint,
            "GET",
            crl_path,
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao PKI CRL PEM readback failed"),
        )
        crl_pem = crl_resp.data.get("text")
        if not isinstance(crl_pem, str) or "BEGIN X509 CRL" not in crl_pem:
            raise DeploymentInputError("OpenBao PKI CRL endpoint did not return a PEM CRL")
        return crl_pem

    def write_kv_cas(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        deployment_name: str,
        duty: str,
        name: str,
        secret_data: Mapping[str, str],
        cas: int,
    ) -> int:
        """Write one KV v2 secret version with mandatory Check-And-Set protection."""
        resp = self._expect(
            endpoint,
            "POST",
            f"/v1/secret/data/{deployment_name}/{duty}/{name}",
            token=token,
            payload={"options": {"cas": cas}, "data": dict(secret_data)},
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao KV v2 CAS write failed"),
        )
        version = resp.data.get("data", {}).get("version")
        if type(version) is not int or version < 1:
            raise DeploymentInputError("OpenBao KV v2 write returned no version number")
        return version

    def read_kv(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        deployment_name: str,
        duty: str,
        name: str,
        version: int | None = None,
    ) -> tuple[dict[str, str], int]:
        """Read one KV v2 secret (or exact version) and return ``(data, version)``."""
        suffix = f"?version={version}" if version is not None else ""
        resp = self._expect(
            endpoint,
            "GET",
            f"/v1/secret/data/{deployment_name}/{duty}/{name}{suffix}",
            token=token,
            allowed_statuses=(200,),
            error=DeploymentInputError("OpenBao KV v2 read denied or version destroyed"),
        )
        wrapper = resp.data.get("data", {})
        payload = wrapper.get("data")
        ver = wrapper.get("metadata", {}).get("version")
        if not isinstance(payload, dict) or type(ver) is not int:
            raise DeploymentInputError("OpenBao KV v2 read returned destroyed or malformed secret data")
        return {str(k): str(v) for k, v in payload.items()}, ver

    def current_kv_version(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        deployment_name: str,
        duty: str,
        name: str,
    ) -> int:
        """Return the current KV v2 version, or 0 if the secret does not yet exist."""
        resp = self.transport.request(
            endpoint,
            "GET",
            f"/v1/secret/metadata/{deployment_name}/{duty}/{name}",
            token=token,
        )
        if resp.status == 404:
            return 0
        if resp.status != 200:
            raise DeploymentInputError("OpenBao KV v2 metadata check failed")
        current = resp.data.get("data", {}).get("current_version")
        if type(current) is not int or current < 0:
            raise DeploymentInputError("OpenBao KV v2 metadata lacked current_version")
        return current

    def destroy_kv_versions(
        self,
        endpoint: OpenbaoEndpoint,
        token: str,
        *,
        deployment_name: str,
        duty: str,
        name: str,
        versions: Sequence[int],
    ) -> None:
        """Permanently destroy retired KV v2 secret versions after verified consumer adoption."""
        if not versions:
            return
        self._expect(
            endpoint,
            "POST",
            f"/v1/secret/destroy/{deployment_name}/{duty}/{name}",
            token=token,
            payload={"versions": [int(v) for v in versions]},
            allowed_statuses=(200, 204),
            error=DeploymentInputError("OpenBao KV v2 retired-version destruction failed"),
        )
