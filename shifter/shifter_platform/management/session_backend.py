"""Django's database session backend with a stable non-secret credential UUID.

SESSION_ENGINE names this module, so Django reads ``SessionStore`` from it.
``management.models`` defines the store with its ``PrincipalSession`` model.
"""

from __future__ import annotations

from uuid import UUID

from django.contrib.sessions.backends.db import SessionStore as DatabaseSessionStore
from django.utils import timezone

from management.models import _UNAVAILABLE, PrincipalSession, SessionStore
from shared.credentials import CredentialRevoked


def session_for_credential(credential_uuid: UUID) -> SessionStore:
    """Resolve the current framework session through its owner; no new proof."""
    row = PrincipalSession.objects.filter(
        credential_uuid=credential_uuid, expire_date__gt=timezone.now(), principal_uuid__isnull=False
    ).first()
    if row is None:
        raise CredentialRevoked(_UNAVAILABLE)
    return SessionStore(session_key=row.session_key)


def save_session_assurance(session: DatabaseSessionStore) -> None:
    """Persist provider recheck metadata without renewing or recreating a session."""
    if not isinstance(session, DatabaseSessionStore) or not session.session_key:
        raise ValueError(_UNAVAILABLE)
    instance = session.create_model_instance(dict(session))
    updated = session.model.objects.filter(session_key=session.session_key, expire_date__gt=timezone.now()).update(
        session_data=instance.session_data
    )
    if updated != 1:
        raise ValueError(_UNAVAILABLE)
    session.modified = False
