"""Authentication and principal gates for workspace authorization APIs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework import permissions

from shared.api.permissions import IsAuthenticatedSessionOrApiToken
from shared.api.principals import authenticated_credential
from shared.principal_port import PrincipalResolutionError

if TYPE_CHECKING:
    from rest_framework.request import Request
    from rest_framework.views import APIView

PermissionClass = type[permissions.BasePermission]


class HasActiveAuthorizationPrincipal(permissions.BasePermission):
    """Admit a real human or service context without creator impersonation."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        try:
            return authenticated_credential(request).kind != "temporary"
        except (ValueError, PrincipalResolutionError):
            return False


# Action-specific credential ceilings are enforced by the authorization service;
# this gate admits only a valid active session/token principal.
AUTHORIZATION_PERMISSIONS: list[PermissionClass] = [
    IsAuthenticatedSessionOrApiToken,
    HasActiveAuthorizationPrincipal,
]
