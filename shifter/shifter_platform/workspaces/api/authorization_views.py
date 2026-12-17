"""Shared base view and catalog views for scoped OpenFGA authorization administration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from shared.api.errors import api_error_response
from shared.api.strict_json import ClosedJSONParser
from shared.authorization import (
    ACTION_CATALOG,
    PREDEFINED_POLICIES,
    AuthorizationContractError,
    AuthorizationProviderError,
)
from workspaces import services
from workspaces.api.permissions import AUTHORIZATION_PERMISSIONS
from workspaces.api.serializers import (
    AuthorizationActionSerializer,
    PredefinedAuthorizationPolicySerializer,
)

if TYPE_CHECKING:
    from rest_framework.request import Request


class AuthorizationAPIError(RuntimeError):
    """Bounded API error carrying only a safe code and HTTP status."""

    def __init__(self, code: str, status_code: int) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class _AuthorizationAPIView(APIView):
    """Shared authentication, closed JSON parsing, and sanitized error handling."""

    permission_classes = AUTHORIZATION_PERMISSIONS
    parser_classes = [ClosedJSONParser]

    def handle_exception(self, exc: Exception) -> Response:
        """Translate known authorization failures without exposing internal exception data."""
        if isinstance(exc, AuthorizationAPIError):
            return api_error_response(
                code=exc.code,
                message="Authorization request could not be completed",
                status_code=exc.status_code,
                request=self.request,
            )
        error_contracts = (
            (AuthorizationProviderError, "authorization_unavailable", "Authorization service is unavailable", 503),
            (
                services.AuthorizationMutationConflict,
                "authorization_conflict",
                "Authorization request conflicts with current state",
                409,
            ),
            (services.AuthorizationAdminValidationError, "invalid_request", "Authorization request is invalid", 400),
            (
                services.AuthorizationAdminConflict,
                "authorization_conflict",
                "Authorization metadata already exists",
                409,
            ),
            (services.AuthorizationAdminError, "authorization_denied", "Authorization request denied", 403),
            (AuthorizationContractError, "invalid_request", "Authorization request is invalid", 400),
        )
        for error_type, code, message, status_code in error_contracts:
            if isinstance(exc, error_type):
                return api_error_response(code=code, message=message, status_code=status_code, request=self.request)
        return super().handle_exception(exc)


class AuthorizationCatalogView(_AuthorizationAPIView):
    """Expose the closed action vocabulary to authenticated callers."""

    @extend_schema(responses={200: AuthorizationActionSerializer(many=True)})
    def get(self, request: Request) -> Response:
        payload = [
            {
                "code": item.code,
                "target_type": item.target_type,
                "administrative": item.administrative,
                "delegable": item.delegable,
                "principal_kinds": sorted(item.principal_kinds),
            }
            for item in ACTION_CATALOG
        ]
        return Response(AuthorizationActionSerializer(payload, many=True).data)


class PredefinedAuthorizationCatalogView(_AuthorizationAPIView):
    """Expose immutable predefined policy definitions to authenticated callers."""

    @extend_schema(responses={200: PredefinedAuthorizationPolicySerializer(many=True)})
    def get(self, request: Request) -> Response:
        payload = [
            {
                "code": item.code,
                "name": item.name,
                "assignment_group_name": item.assignment_group_name,
                "target_type": item.target_type,
                "actions": sorted(item.actions),
            }
            for item in PREDEFINED_POLICIES
        ]
        return Response(PredefinedAuthorizationPolicySerializer(payload, many=True).data)
