"""Administer API for per-user usage totals over a selected period (#325).

Engine owns the usage ledger and the authorization decision. This adapter
validates the query, maps service errors to the shared envelope, and pages the
per-user rows.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from django.http import QueryDict
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from engine.services import UsagePeriodError, UsageReadDenied, usage_report
from shared.api.closed_serializer import ClosedSerializer
from shared.api.errors import api_error_response
from shared.api.permissions import IsAuthenticatedSessionOrApiToken
from shared.api.principals import authenticated_credential
from shared.api_tokens.authentication import ApiTokenAuthentication
from shared.audit import AuditAction, AuditEntityType, AuditTarget, audit_log_from_request
from shared.authorization import AuthorizationProviderBindingError, configured_authorization_provider

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from rest_framework.request import Request

logger = logging.getLogger(__name__)

_PERIOD_MESSAGE = "The period must start before it ends and must not be longer than 366 days."


class AwareDateTimeField(serializers.DateTimeField):
    """Refuse a time without a time zone instead of guessing one."""

    def enforce_timezone(self, value: datetime) -> datetime:
        """Reject a naive time; keep an aware time in the active zone."""
        if timezone.is_naive(value):
            self.fail("invalid", format="ISO 8601 with a time zone")
        return super().enforce_timezone(value)


class UsageQuerySerializer(ClosedSerializer):
    """Closed, single-valued period query and page number."""

    start = AwareDateTimeField()
    end = AwareDateTimeField()
    page = serializers.IntegerField(min_value=1, required=False)

    def to_internal_value(self, data: Mapping[str, object]) -> dict[str, Any]:
        """Reject a repeated query parameter before the closed-field check."""
        if isinstance(data, QueryDict) and any(len(data.getlist(name)) > 1 for name in data):
            raise serializers.ValidationError({"non_field_errors": ["Repeated field."]})
        return super().to_internal_value(data)


class UsageTotalsSerializer(serializers.Serializer):
    """One user's usage in quantity-seconds."""

    owner_principal_uuid = serializers.UUIDField(allow_null=True)
    user_id = serializers.IntegerField(allow_null=True)
    compute_instance_seconds = serializers.IntegerField(min_value=0)
    compute_unknown_seconds = serializers.IntegerField(min_value=0)
    storage_gb_seconds = serializers.IntegerField(min_value=0)
    storage_unknown_seconds = serializers.IntegerField(min_value=0)
    ngfw_seconds = serializers.IntegerField(min_value=0)


class UsageReportSerializer(serializers.Serializer):
    """The period, its evidence limits, and one page of per-user totals."""

    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    cutoff = serializers.DateTimeField()
    metering_started_at = serializers.DateTimeField(allow_null=True)
    count = serializers.IntegerField(min_value=0)
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = UsageTotalsSerializer(many=True)


class _UsageUnavailable(APIException):
    """Fail closed when the authorization provider cannot be bound."""

    status_code = 503
    default_detail = "Usage read unavailable"
    default_code = "authorization_unavailable"


class UsageReportView(APIView):
    """Total each user's usage for one period under ``installation.read_usage``."""

    authentication_classes = [ApiTokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticatedSessionOrApiToken]
    pagination_class = PageNumberPagination

    def handle_exception(self, exc: Exception) -> Response:
        """Record denied-read evidence before the shared error envelope."""
        if isinstance(exc, PermissionDenied):
            try:
                audit_log_from_request(
                    self.request,
                    AuditTarget(AuditEntityType.CONFIG, 0, type(self).__name__),
                    action=AuditAction.ACCESS_DENIED,
                    context="Permission denied: usage read",
                )
            except Exception:
                logger.exception("Failed to record denied usage-read request")
        return super().handle_exception(exc)

    @extend_schema(
        parameters=[UsageQuerySerializer],
        responses=UsageReportSerializer,
        operation_id="api_v1_administer_usage_retrieve",
    )
    def get(self, request: Request) -> Response:
        """Return one page of per-user totals for the requested period."""
        query = UsageQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            provider = configured_authorization_provider()
        except AuthorizationProviderBindingError:
            raise _UsageUnavailable() from None
        try:
            report = usage_report(
                authenticated_credential(request),
                provider,
                start=query.validated_data["start"],
                end=query.validated_data["end"],
            )
        except UsageReadDenied:
            raise PermissionDenied("Usage read denied") from None
        except UsagePeriodError:
            return api_error_response(code="invalid_period", message=_PERIOD_MESSAGE, status_code=400, request=request)
        paginator = self.pagination_class()
        page = paginator.paginate_queryset([asdict(row) for row in report.rows], request, view=self)
        payload = {
            "start": report.start,
            "end": report.end,
            "cutoff": report.cutoff,
            "metering_started_at": report.metering_started_at,
            "count": paginator.page.paginator.count,
            "next": paginator.get_next_link(),
            "previous": paginator.get_previous_link(),
            "results": page,
        }
        return Response(UsageReportSerializer(payload).data)
