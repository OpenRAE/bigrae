"""Bounded TLS 1.2+ Proxmox VE API client with privilege-separation verification."""

from __future__ import annotations

import http.client
import json
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from gcp_inputs import DeploymentInputError

MAX_API_RESPONSE_BYTES = 2 * 1024 * 1024
DEFAULT_API_TIMEOUT_SECONDS = 30

# Minimal runtime privileges for P14 range lifecycle; never grants host shell, user admin, or SDN mutation.
RUNTIME_ROLE_PRIVILEGES: frozenset[str] = frozenset(
    {
        "VM.Allocate",
        "VM.Audit",
        "VM.Clone",
        "VM.Config.CPU",
        "VM.Config.Cloudinit",
        "VM.Config.Disk",
        "VM.Config.HWType",
        "VM.Config.Memory",
        "VM.Config.Network",
        "VM.Config.Options",
        "VM.PowerMgmt",
        "Datastore.AllocateSpace",
        "Datastore.Audit",
        "Pool.Audit",
        "SDN.Use",
    }
)
FORBIDDEN_RUNTIME_PRIVILEGES: frozenset[str] = frozenset(
    {
        "Sys.Console",
        "Sys.Modify",
        "Sys.PowerMgmt",
        "Sys.Audit",
        "Permissions.Modify",
        "Realm.Allocate",
        "Realm.AllocateUser",
        "User.Modify",
        "Group.Allocate",
        "SDN.Allocate",
        "Mapping.Modify",
    }
)


class ProxmoxTransport(Protocol):
    """Injectable transport seam for unit tests and live HTTPS requests."""

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None = None,
    ) -> tuple[int, bytes]:
        """Execute one bounded API request without following redirects."""


def _verified_ssl_context(ca_bundle_path: Path) -> ssl.SSLContext:
    """Build a strict TLS 1.2+ context pinned to the admitted CA bundle."""
    context = ssl.create_default_context(cafile=str(ca_bundle_path))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


@dataclass(frozen=True)
class HttpsProxmoxTransport:
    """Stdlib HTTPS transport bound to one admitted endpoint without redirects."""

    host: str
    port: int
    ca_bundle_path: Path
    timeout: int = DEFAULT_API_TIMEOUT_SECONDS

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None = None,
    ) -> tuple[int, bytes]:
        """Send one TLS-verified request and reject redirects or oversized responses."""
        if not path.startswith("/api2/json/"):
            raise DeploymentInputError("Proxmox API path must stay under /api2/json/")
        context = _verified_ssl_context(self.ca_bundle_path)
        connection = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout, context=context)
        try:
            connection.request(method, path, body=body, headers=dict(headers))
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise DeploymentInputError("Proxmox API redirects are forbidden")
            payload = response.read(MAX_API_RESPONSE_BYTES + 1)
            if len(payload) > MAX_API_RESPONSE_BYTES:
                raise DeploymentInputError("Proxmox API response exceeds its bound")
            return response.status, payload
        except DeploymentInputError:
            raise
        except (OSError, http.client.HTTPException, ssl.SSLError):
            raise DeploymentInputError("Proxmox API TLS request failed") from None
        finally:
            connection.close()


@dataclass(frozen=True)
class ProxmoxApiClient:
    """Scoped Proxmox API client carrying a token header (never argv, URL, or logs)."""

    transport: ProxmoxTransport
    token_header: str

    def _headers(self) -> dict[str, str]:
        """Return authorization header without embedding secrets in URLs."""
        return {
            "Authorization": f"PVEAPIToken={self.token_header}",
            "Accept": "application/json",
        }

    def get_json(self, path: str) -> tuple[int, dict[str, object] | None]:
        """Return HTTP status and decoded JSON object, or None when denied/absent."""
        status, payload = self.transport.request("GET", path, headers=self._headers())
        if status >= 400:
            return status, None
        try:
            decoded = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise DeploymentInputError("Proxmox API returned malformed JSON") from None
        if not isinstance(decoded, dict):
            raise DeploymentInputError("Proxmox API returned an unexpected payload shape")
        return status, decoded

    def post_json(self, path: str) -> tuple[int, dict[str, object] | None]:
        """Issue one bounded POST request and suppress raw error bodies."""
        status, payload = self.transport.request("POST", path, headers=self._headers())
        if status >= 400:
            return status, None
        try:
            decoded = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise DeploymentInputError("Proxmox API returned malformed JSON") from None
        return status, decoded if isinstance(decoded, dict) else None


def verify_runtime_role_privileges(privileges: frozenset[str]) -> None:
    """Reject any runtime role containing forbidden host-shell, user, or SDN privileges."""
    forbidden = privileges & FORBIDDEN_RUNTIME_PRIVILEGES
    if forbidden:
        raise DeploymentInputError("runtime Proxmox role grants forbidden host or administrative privileges")
    if not privileges or not privileges <= RUNTIME_ROLE_PRIVILEGES:
        raise DeploymentInputError("runtime Proxmox role privileges are empty or outside the reviewed allowlist")


def verify_runtime_token_confinement(
    client: ProxmoxApiClient,
    *,
    node: str,
    vm_pool_id: str,
    storage_id: str,
    zone_name: str,
    foreign_pool_id: str = "bigrae-denied-pool-probe",
    foreign_storage_id: str = "bigrae-denied-storage-probe",
) -> None:
    """Run positive and negative probes proving the privilege-separated token is confined."""
    # Positive controls: the token must reach its own pool and storage read endpoints.
    for path in (
        f"/api2/json/pools/{vm_pool_id}",
        f"/api2/json/nodes/{node}/storage/{storage_id}/status",
    ):
        status, _ = client.get_json(path)
        if status != 200:
            raise DeploymentInputError("runtime Proxmox token cannot read its assigned pool or storage")

    # Negative controls: foreign pool/storage, SDN admin, user creation, and host shell must be denied (403).
    denied_gets = (
        f"/api2/json/pools/{foreign_pool_id}",
        f"/api2/json/nodes/{node}/storage/{foreign_storage_id}/status",
        f"/api2/json/cluster/sdn/zones/{zone_name}",
    )
    for path in denied_gets:
        status, _ = client.get_json(path)
        if status != 403:
            raise DeploymentInputError("runtime Proxmox token was not denied restricted or foreign reads")

    for path in (
        "/api2/json/access/users",
        f"/api2/json/nodes/{node}/termproxy",
    ):
        status, _ = client.post_json(path)
        if status != 403:
            raise DeploymentInputError("runtime Proxmox token was not denied administrative or host shell access")
