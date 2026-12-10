"""Organization profile types, validation, and audit (ADR-048, PLAT-232).

The policy profile service in ``_policy_profiles`` authorizes the caller and
uses these helpers. Public surfaces address organizations by their immutable
``uuid`` only. The integer primary key stays inside this domain and the
integer-shaped audit store. An update writes only changed fields and emits one
strict audit event that records changed field *names*, never their values.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator, validate_email

from shared.audit import AuditAction, AuditEntityType, AuditEvent, audit_log
from workspaces.models import Organization

logger = logging.getLogger(__name__)


# The organization profile fields a caller may read or update. ``name`` is the
# canonical display name; the rest are optional and default to empty string
# ("unset"). Identity fields (``uuid``, timestamps) are never writable here.
_PROFILE_FIELDS: tuple[str, ...] = ("name", "description", "support_email", "support_url")

# Maximum lengths, matched to the model column bounds. The service owns these so
# the invariant holds for every caller of the facade, not only the HTTP boundary
# (ADR-046-R12, ADR-048-R6).
_MAX_LENGTHS: dict[str, int] = {"name": 200, "description": 2000, "support_email": 254, "support_url": 500}


class OrganizationAuthorizationError(Exception):
    """Raised when an actor may not read or update an organization profile."""


class OrganizationValidationError(Exception):
    """Raised when an organization profile update carries invalid field values."""


@dataclass(frozen=True, slots=True)
class OrganizationProfile:
    """Immutable public organization profile projection (scalars only)."""

    uuid: uuid.UUID
    name: str
    description: str
    support_email: str
    support_url: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class OrganizationAuditContext:
    """Trusted request attribution supplied by the HTTP boundary."""

    actor_type: str
    actor_id: int | None
    source_ip: str | None = None
    user_agent: str = ""
    request_id: str = ""
    actor_principal_uuid: uuid.UUID | None = None


def _profile_from(organization: Organization) -> OrganizationProfile:
    """Project an organization row onto the immutable public profile."""
    return OrganizationProfile(
        uuid=organization.uuid,
        name=organization.name,
        description=organization.description,
        support_email=organization.support_email,
        support_url=organization.support_url,
        created_at=organization.created_at,
        updated_at=organization.updated_at,
    )


def _validate_format(changes: Mapping[str, str]) -> None:
    """Validate optional email/URL formats, converting Django errors to the domain error."""
    try:
        if changes.get("support_email"):
            validate_email(changes["support_email"])
        if changes.get("support_url"):
            URLValidator()(changes["support_url"])
    except DjangoValidationError as exc:
        raise OrganizationValidationError("invalid organization profile field format") from exc


def _validate_changes(changes: Mapping[str, str]) -> None:
    """Enforce the organization profile invariants for every caller of the facade.

    Rejects unknown fields, non-string or over-length values, a blank ``name``,
    and malformed email/URL values. This is the single domain validation path
    that holds outside HTTP (ADR-046-R12); the DRF serializer is an additional
    HTTP-boundary shape check, not the only guard.
    """
    unknown = set(changes) - set(_PROFILE_FIELDS)
    if unknown:
        raise OrganizationValidationError(f"unknown organization profile fields: {sorted(unknown)}")
    for field, value in changes.items():
        if not isinstance(value, str):
            raise OrganizationValidationError(f"{field} must be a string")
        if len(value) > _MAX_LENGTHS[field]:
            raise OrganizationValidationError(f"{field} exceeds {_MAX_LENGTHS[field]} characters")
    if "name" in changes and not changes["name"].strip():
        raise OrganizationValidationError("name must not be blank")
    _validate_format(changes)


def _write_audit(
    organization: Organization,
    changed_fields: list[str],
    *,
    superuser_override: bool,
    audit: OrganizationAuditContext,
) -> None:
    """Write a strict organization-update audit event within the caller's transaction.

    Records the changed field *names* and the internal organization id only; the
    field values (descriptions, emails, URLs, names) are never copied into the
    durable audit store.
    """
    audit_log(
        AuditEvent(
            entity_type=AuditEntityType.ORGANIZATION,
            entity_id=organization.pk,
            action=AuditAction.UPDATE,
            actor_type=audit.actor_type,
            actor_id=audit.actor_id,
            actor_principal_uuid=audit.actor_principal_uuid,
            new_state={
                "changed_fields": sorted(changed_fields),
                "organization_id": organization.pk,
                "superuser_override": superuser_override,
            },
            context="organization_profile",
            source_ip=audit.source_ip,
            user_agent=audit.user_agent[:500],
            request_id=audit.request_id[:64],
        ),
        strict=True,
    )
