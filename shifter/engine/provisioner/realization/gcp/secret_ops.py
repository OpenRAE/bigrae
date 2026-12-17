"""Provisioner-managed secret operation bindings for the RAES GCE backend.

A leaf module so both the apply and destroy sides (``realization.gcp.apply``, ``realization.gcp.destroy``) can
import the shared SSH-secret contract without either module depending on the
other -- mirrors ``gcp.range_cell.credentials`` for the cyberscript backend,
which the same apply/destroy pair there both import from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gcp import (
    delete_raes_account_secret,
    delete_raes_domain_account_secret,
    delete_raes_domain_authority_secret,
    delete_raes_domain_dsrm_secret,
    delete_raes_ssh_secret,
    ensure_raes_account_password_secret,
    ensure_raes_account_public_key_secret,
    ensure_raes_domain_account_password_secret,
    ensure_raes_domain_authority_secret,
    ensure_raes_domain_dsrm_secret,
    ensure_raes_ssh_secret,
)
from realization.guest import RaesAccountCredentialOps, RaesDirectorySecretOps

__all__ = [
    "RaesGceSecretOps",
    "_default_secret_ops",
    "default_account_credential_ops",
    "default_directory_secret_ops",
]


@dataclass(frozen=True)
class RaesGceSecretOps:
    """Provisioner-managed SSH secret operations for the RAES range-cell backend.

    Keyed on ``(range_id, instance_key)`` -- the RAES instance key (node address +
    count index), never a cyberscript ``ScenarioInstance``. Injectable so tests
    exercise the orchestration without touching Secret Manager.
    """

    ensure_ssh: Callable[[int, str], tuple[str, str]]
    delete_ssh: Callable[[int, str], None]


def _default_secret_ops() -> RaesGceSecretOps:
    """Return the production RAES SSH-secret operation bindings."""
    return RaesGceSecretOps(ensure_ssh=ensure_raes_ssh_secret, delete_ssh=delete_raes_ssh_secret)


def default_account_credential_ops() -> RaesAccountCredentialOps:
    """Return the GCE authored-account Secret Manager bindings."""
    return RaesAccountCredentialOps(
        ensure_password=ensure_raes_account_password_secret,
        ensure_public_key=ensure_raes_account_public_key_secret,
        delete=delete_raes_account_secret,
    )


def default_directory_secret_ops() -> RaesDirectorySecretOps:
    """Return the GCE directory Secret Manager and guest-execution bindings."""
    return RaesDirectorySecretOps(
        ensure_dsrm=ensure_raes_domain_dsrm_secret,
        ensure_authority=ensure_raes_domain_authority_secret,
        ensure_account=ensure_raes_domain_account_password_secret,
        delete_dsrm=delete_raes_domain_dsrm_secret,
        delete_authority=delete_raes_domain_authority_secret,
        delete_account=delete_raes_domain_account_secret,
    )
