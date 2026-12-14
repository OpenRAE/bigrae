"""Firebase Admin adapter for GCP Identity Platform tokens and user state.

The adapter verifies ID tokens with revocation checks and reads a user's
lifecycle state under the configured tenant. Session policy, claim checks, and
identity binding stay with the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import tenant_mgt


@dataclass(frozen=True)
class FirebaseUserState:
    """The provider lifecycle fields that keep a session admissible."""

    disabled: bool
    email_verified: bool
    tokens_valid_after_timestamp: int


def ensure_firebase_app(project_id: str) -> firebase_admin.App:
    """Return the singleton Firebase Admin app that uses ADC or Workload Identity."""
    try:
        return firebase_admin.get_app()
    except ValueError:
        return firebase_admin.initialize_app(options={"projectId": project_id} if project_id else None)


class _UserRecord(Protocol):
    """The Firebase user-record fields that this adapter reads."""

    @property
    def disabled(self) -> bool:
        """Return True when the account is disabled."""
        ...

    @property
    def email_verified(self) -> bool:
        """Return True when the provider verified the email address."""
        ...

    @property
    def tokens_valid_after_timestamp(self) -> int:
        """Return the revocation cutoff in milliseconds since the epoch."""
        ...


class _UserAuth(Protocol):
    """The project or tenant Firebase auth operations that this adapter calls."""

    def verify_id_token(self, id_token: str, check_revoked: bool = False) -> dict[str, Any]:
        """Return the claims of a valid ID token."""
        ...

    def get_user(self, uid: str) -> _UserRecord:
        """Return the user record of ``uid``."""
        ...


def _tenant_auth(tenant_id: str) -> _UserAuth:
    """Return the tenant-scoped auth client, or the project client without a tenant."""
    return tenant_mgt.auth_for_tenant(tenant_id) if tenant_id else firebase_auth


def verify_firebase_id_token(token: str, *, tenant_id: str) -> dict[str, Any]:
    """Return the claims of a valid, unrevoked ID token of ``tenant_id``."""
    return _tenant_auth(tenant_id).verify_id_token(token, check_revoked=True)


def firebase_user_state(subject: str, *, tenant_id: str) -> FirebaseUserState:
    """Read the lifecycle state of one user of ``tenant_id``."""
    record = _tenant_auth(tenant_id).get_user(subject)
    return FirebaseUserState(
        disabled=record.disabled,
        email_verified=record.email_verified,
        tokens_valid_after_timestamp=record.tokens_valid_after_timestamp,
    )
