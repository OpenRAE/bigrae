"""Exact, plan-bound grants for the one-time preactivation administrator ceremony."""

import sys
from collections.abc import Mapping
from uuid import UUID

from django.conf import settings
from django.core.management.base import CommandError

from config import keycloak
from config.keycloak_verification import ASSURANCE_LEVEL, keycloak_selected
from management.services import principal_provider_subject
from shared.authorization import (
    AdministrativeRoleChange,
    AuthorizationProvider,
    AuthorizationRelationshipChange,
    PolicyEffect,
    PolicyRelationshipChange,
    RelationshipSubject,
    TargetRef,
)

PERSONAL_CREDENTIAL_ACTION = "installation.use_personal_tokens"
_BOOTSTRAP_UNRESOLVED = "bootstrap administrator grant is unresolved"


def _read_callback(url: str) -> str:
    """Show the login address and read the callback address, which never enters the arguments."""
    sys.stderr.write(f"Open this address, sign in, and paste the complete final address:\n{url}\n")
    sys.stderr.flush()
    return sys.stdin.readline(4096)


def require_administrator_assurance(principal_uuid: UUID) -> dict[str, object]:
    """Require a live multifactor login on the dedicated backend, and return its audit facts.

    The cloud backends keep their existing bootstrap evidence and return no facts.
    """
    if not keycloak_selected():
        return {}
    issuer = str(settings.KEYCLOAK_ISSUER)
    subject = principal_provider_subject(principal_uuid, issuer)
    try:
        if subject is None:
            raise ValueError("No exact native binding")
        keycloak.require_bootstrap_assurance(issuer, subject, read=_read_callback)
    except ValueError:
        raise CommandError("the first administrator did not complete a current multifactor login") from None
    return {"assurance": ASSURANCE_LEVEL}


def bootstrap_grants(principal_uuid: UUID, plan: Mapping[str, object]) -> tuple[AuthorizationRelationshipChange, ...]:
    """Select only the initial role and the plan's explicit token-eligibility choice."""
    eligible = plan.get("bootstrap_personal_token_eligibility", False)
    if not isinstance(eligible, bool):
        raise CommandError("bootstrap eligibility plan is invalid")
    subject = RelationshipSubject("principal", principal_uuid)
    target = TargetRef("installation")
    administrator = AdministrativeRoleChange(subject, "application_administrator", target, PolicyEffect.GRANT)
    grants: list[AuthorizationRelationshipChange] = [administrator]
    if eligible:
        grants.append(PolicyRelationshipChange(subject, PERSONAL_CREDENTIAL_ACTION, target, PolicyEffect.GRANT))
    return tuple(grants)


def ensure_bootstrap_grant(provider: AuthorizationProvider, change: AuthorizationRelationshipChange) -> None:
    """Read before writing, preserve explicit denials, and recover a lost write acknowledgement."""
    try:
        before = provider.read_relationships(change)
    except Exception as exc:
        raise CommandError(_BOOTSTRAP_UNRESOLVED) from exc
    if before.deny_present:
        raise CommandError(_BOOTSTRAP_UNRESOLVED)
    write_error: Exception | None = None
    if not before.grant_present:
        try:
            provider.write_relationships(change)
        except Exception as exc:  # noqa: BLE001  # recover uncertain writes by reading the exact grant
            write_error = exc
    try:
        after = provider.read_relationships(change)
    except Exception as exc:
        raise CommandError(_BOOTSTRAP_UNRESOLVED) from exc
    if not after.grant_present or after.deny_present:
        raise CommandError(_BOOTSTRAP_UNRESOLVED) from write_error


def verify_bootstrap_grants(provider: AuthorizationProvider, principal_uuid: UUID, plan: Mapping[str, object]) -> None:
    """Require current provider evidence for every plan-bound grant before activation."""
    for change in bootstrap_grants(principal_uuid, plan):
        try:
            state = provider.read_relationships(change)
        except Exception as exc:
            raise CommandError(_BOOTSTRAP_UNRESOLVED) from exc
        if not state.grant_present or state.deny_present:
            raise CommandError(_BOOTSTRAP_UNRESOLVED)
