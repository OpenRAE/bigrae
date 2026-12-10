"""Shared DRF permissions for platform API infrastructure endpoints."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework import permissions

from shared.api_tokens.models import ApiToken
from shared.credentials import CredentialContext

if TYPE_CHECKING:
    from rest_framework.request import Request
    from rest_framework.views import APIView


class IsAuthenticatedSessionOrApiToken(permissions.BasePermission):
    """Allow authenticated browser sessions or valid platform API tokens."""

    message = "Authentication credentials were not provided."

    def has_permission(self, request: Request, view: APIView) -> bool:
        if isinstance(getattr(request, "auth", None), (ApiToken, CredentialContext)):
            return True
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated)


class IsStaffSession(permissions.BasePermission):
    """Session-authenticated staff/superuser only; platform token principals rejected.

    A platform API token carries no Django user and no management scope, so
    endpoints authorized by this class are session-only (ADR-029). Used by the
    Administer user-administration surface (#1373).
    """

    message = "This action requires a staff session."

    def has_permission(self, request: Request, view: APIView) -> bool:
        if isinstance(getattr(request, "auth", None), ApiToken):
            return False
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


class IsAuthenticatedSession(permissions.BasePermission):
    """Session-authenticated active user only; platform token principals rejected.

    Generalizes :class:`IsStaffSession` without the staff clause: any active
    logged-in Django user is admitted, so an endpoint can carry its own
    non-staff domain authority (for example the ADR-048 organization-admin seam)
    while still refusing platform API tokens. A token is not session credentials
    and, being session-only, the endpoint needs no token scope; admitting one
    would silently broaden it.
    """

    message = "This action requires an authenticated session."

    def has_permission(self, request: Request, view: APIView) -> bool:
        if isinstance(getattr(request, "auth", None), ApiToken):
            return False
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and user.is_active)
