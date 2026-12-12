"""Provider secret-store adapter for participant OpenVPN material (#2030, #2480).

The tenant issuer (CA certificate, CA key and pool tls-crypt key) is created by
the deploy workflow directly in Secret Manager; only the provisioner may read
it. Each range generation stores one participant profile in the dynamic
participant secret location the portal reads at download time.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from uuid import UUID

from cloud.gcp.base import get_project_id
from cloud.gcp.secrets import GCPSecretsStore
from config import is_gce_range_cell_backend, resolve_cloud_provider
from gcp import (
    DynamicSecretClass,
    SecretLocations,
    canonical_secret_id,
    dynamic_secret_project_id,
    secret_locations,
)
from vpn.profiles import VpnSecretOps

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID


_ISSUER_LOCATOR_ENV = "RANGE_OPENVPN_ISSUER_SECRET_ID"


def _issuer_secret_name() -> str:
    """Return the configured tenant issuer secret resource name."""
    return os.environ.get(_ISSUER_LOCATOR_ENV, "").strip()


class GCPVpnSecretOps(VpnSecretOps):
    """GCP Secret Manager implementation for the GCE range-cell backend."""

    def __init__(
        self,
        store: GCPSecretsStore | None = None,
        *,
        project_id: str | None = None,
        issuer_secret: str | None = None,
        storage_project_id: str | None = None,
        storage_environment: str | None = None,
    ) -> None:
        self._store = store if store is not None else GCPSecretsStore()
        self._project_id = project_id or get_project_id()
        if not self._project_id:
            raise RuntimeError("GCP project ID is required for OpenVPN secrets")
        self._storage_project_id = dynamic_secret_project_id() if storage_project_id is None else storage_project_id
        self._storage_environment = storage_environment
        self._issuer_secret = issuer_secret if issuer_secret is not None else _issuer_secret_name()

    def _profile_locations(self, range_id: int, generation: UUID) -> SecretLocations:
        suffix = str(generation).replace("-", "")
        return secret_locations(
            platform_project_id=self._project_id,
            dynamic_project_id=self._storage_project_id,
            legacy_secret_id=f"shifter-range-{range_id}-vpn-{suffix}-profile",
            canonical_secret_id=canonical_secret_id(
                credential_class=DynamicSecretClass.VPN_PROFILE, scope=f"range-{range_id}-{suffix}"
            ),
        )

    def read_issuer(self) -> str:
        if not self._issuer_secret.startswith("projects/"):
            raise RuntimeError(f"{_ISSUER_LOCATOR_ENV} must name the tenant OpenVPN issuer secret")
        return self._store.read_secret(self._issuer_secret)

    def _individual_locations(self, profile_id: UUID) -> SecretLocations:
        secret_id = canonical_secret_id(
            credential_class=DynamicSecretClass.VPN_PROFILE,
            scope=f"access-{profile_id}",
            environment=self._storage_environment,
        )
        return secret_locations(
            platform_project_id=self._storage_project_id,
            dynamic_project_id=self._storage_project_id,
            legacy_secret_id=secret_id,
            canonical_secret_id=secret_id,
        )

    def get_or_create_individual_profile(self, profile_id: UUID, factory: Callable[[], str]) -> tuple[str, str]:
        return self._store.read_or_create(self._individual_locations(profile_id), factory)

    def delete_individual_profile(self, profile_id: UUID) -> None:
        self._store.delete_all(self._individual_locations(profile_id))

    def read_individual_profile(self, profile_id: UUID) -> tuple[str, str] | None:
        return self._store.read_existing(self._individual_locations(profile_id).read_refs)

    def put_profile(self, range_id: int, generation: UUID, payload: str) -> str:
        name, _value = self._store.read_or_create(self._profile_locations(range_id, generation), lambda: payload)
        return name

    def delete_profile(self, range_id: int, generation: UUID) -> None:
        self._store.delete_all(self._profile_locations(range_id, generation))

    def profile_present(self, range_id: int, generation: UUID) -> bool:
        """Return True iff this exact generation's participant profile still resolves."""
        return self._store.secret_present(self._profile_locations(range_id, generation).read_refs)


def get_vpn_secret_ops(
    *, storage_project_id: str | None = None, storage_environment: str | None = None, issuer_secret: str | None = None
) -> VpnSecretOps:
    """Return the selected provider's OpenVPN secret adapter."""
    if resolve_cloud_provider() == "gcp":
        return GCPVpnSecretOps(
            project_id=storage_project_id,
            storage_project_id=storage_project_id,
            storage_environment=storage_environment,
            issuer_secret=issuer_secret,
        )
    raise RuntimeError("The selected provider does not support the shared OpenVPN pool")


def _env(name: str, default: str = "") -> str:
    """Return a stripped environment value."""
    return os.environ.get(name, default).strip()


def openvpn_access_enabled() -> bool:
    """Return whether this installation has a deployed shared OpenVPN pool.

    The participant control is derived from a persisted binding, so leaving the
    pool unconfigured is fail-closed: no profile is published and the UI offers
    no download. The pool lives in the shared range VPC, so a range minted in its
    own VPC cannot reach it.
    """
    return bool(
        resolve_cloud_provider() == "gcp"
        and is_gce_range_cell_backend()
        and _env("GCP_RANGE_CELL_NETWORK_MODE", "shared-vpc").lower() == "shared-vpc"
        and _env("RANGE_OPENVPN_ENDPOINT")
        and _issuer_secret_name()
        and _env("RANGE_OPENVPN_POOL_CIDRS")
    )


__all__ = ["GCPVpnSecretOps", "get_vpn_secret_ops", "openvpn_access_enabled"]
