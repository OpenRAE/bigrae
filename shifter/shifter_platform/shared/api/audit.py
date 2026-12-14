"""Native policy audit reads for the administration API."""

from __future__ import annotations

import logging
from datetime import datetime

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import serializers, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.response import Response

from shared.api.permissions import IsAuthenticatedSessionOrApiToken
from shared.api.principals import authenticated_credential
from shared.api_tokens.authentication import ApiTokenAuthentication
from shared.audit import (
    AuditAction,
    AuditEntityType,
    AuditTarget,
    audit_log_from_request,
)
from shared.audit.query import authorized_audit_events
from shared.authorization import AuthorizationProviderBindingError, configured_authorization_provider
from shared.models import AuditLog

logger = logging.getLogger(__name__)

# Validated query parameter -> AuditLog queryset lookup. Exact scalar filters over
# indexed fields; the time bounds map to the timestamp range.
_AUDIT_FILTERS = {
    "entity_type": "entity_type",
    "entity_id": "entity_id",
    "action": "action",
    "actor_type": "actor_type",
    "actor_id": "actor_id",
    "actor_principal_uuid": "actor_principal_uuid",
    "request_id": "request_id",
    "from_date": "timestamp__gte",
    "to_date": "timestamp__lte",
}


class AuditLogSerializer(serializers.ModelSerializer):
    """Read-only audit-event representation."""

    # Historical rows can contain retired vocabulary, so these are strings
    # rather than a closed OpenAPI enum.
    entity_type = serializers.CharField(read_only=True)
    action = serializers.CharField(read_only=True)

    class Meta:
        """Bind the serializer to the immutable audit model."""

        model = AuditLog
        fields = [
            "id",
            "entity_type",
            "entity_id",
            "action",
            "actor_type",
            "actor_id",
            "actor_principal_uuid",
            "timestamp",
            "previous_state",
            "new_state",
            "context",
            "source_ip",
            "user_agent",
            "request_id",
        ]
        read_only_fields = fields


class AuditLogQuerySerializer(serializers.Serializer):
    """Typed, bounded filters for the audit read API.

    Backs OpenAPI generation and validates the request before it reaches the
    queryset. The exact-match string dimensions stay bounded ``CharField``s, not
    closed ``ChoiceField``s: audit vocabulary is append-only but historical rows
    can carry retired ``action``/``entity_type``/``actor_type`` strings, and a
    closed choice would make that older evidence unfilterable. Integer ids allow
    the historical sentinel ``0``. ``event type`` maps to ``action`` and the
    ``entity``/``actor`` dimensions to their type+id pairs; no overlapping
    ``event_type`` or activity-category taxonomy is introduced.
    """

    entity_type = serializers.CharField(required=False, allow_blank=True, max_length=20)
    entity_id = serializers.IntegerField(required=False, min_value=0)
    action = serializers.CharField(required=False, allow_blank=True, max_length=20)
    actor_type = serializers.CharField(required=False, allow_blank=True, max_length=10)
    actor_id = serializers.IntegerField(required=False, min_value=0)
    actor_principal_uuid = serializers.UUIDField(required=False)
    request_id = serializers.CharField(required=False, allow_blank=True, max_length=64)
    from_date = serializers.DateTimeField(required=False)
    to_date = serializers.DateTimeField(required=False)

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        """Reject an inverted time window before it reaches the queryset."""
        from_date = attrs.get("from_date")
        to_date = attrs.get("to_date")
        if isinstance(from_date, datetime) and isinstance(to_date, datetime) and from_date > to_date:
            raise serializers.ValidationError({"from_date": "from_date must not be later than to_date."})
        return attrs


_POLICY_AUDIT_SCHEMA_AUTH: list[dict[str, list[str]]] = [{"ApiTokenAuth": []}, {"cookieAuth": []}]


@extend_schema_view(
    list=extend_schema(parameters=[AuditLogQuerySerializer], auth=_POLICY_AUDIT_SCHEMA_AUTH),  # type: ignore[arg-type]
    retrieve=extend_schema(auth=_POLICY_AUDIT_SCHEMA_AUTH),  # type: ignore[arg-type]
)
class PolicyAuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """List and retrieve audit events under current native policy."""

    authentication_classes = [ApiTokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticatedSessionOrApiToken]
    serializer_class = AuditLogSerializer
    # Opt out of the global SearchFilter/OrderingFilter: this endpoint defines no
    # truthful search or ordering fields, so the generated contract must not
    # advertise inert ``search``/``ordering`` parameters. The structured
    # actor/entity/time/action filters below are the authoritative search surface.
    filter_backends: list[object] = []

    def handle_exception(self, exc: Exception) -> Response:
        """Record denied-read evidence before the shared error envelope."""
        if isinstance(exc, PermissionDenied):
            try:
                audit_log_from_request(
                    self.request,
                    AuditTarget(AuditEntityType.CONFIG, 0, type(self).__name__),
                    action=AuditAction.ACCESS_DENIED,
                    context="Permission denied: audit read",
                )
            except Exception:
                logger.exception("Failed to record denied audit-read request")
        return super().handle_exception(exc)

    def _base_queryset(self) -> QuerySet[AuditLog]:
        try:
            return authorized_audit_events(authenticated_credential(self.request), configured_authorization_provider())
        except AuthorizationProviderBindingError:
            raise _AuditUnavailable() from None
        # AuditReadDenied is a ValueError.
        except ValueError:
            raise PermissionDenied("Audit read denied") from None

    def get_queryset(self) -> QuerySet[AuditLog]:
        """Validate filters and apply them to the principal's authorized events."""
        query = AuditLogQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data

        queryset = self._base_queryset()
        for parameter, field in _AUDIT_FILTERS.items():
            if parameter not in data:
                continue
            value = data[parameter]
            # A blank exact-match string means "no filter", matching the prior
            # behavior; validated integer ids (including the sentinel 0) apply.
            if isinstance(value, str) and value == "":
                continue
            queryset = queryset.filter(**{field: value})
        # Deterministic ordering: newest first, tie-broken by id so pages are
        # stable when rows share a timestamp.
        return queryset.order_by("-timestamp", "-id")


class _AuditUnavailable(APIException):
    """Safe fail-closed response when the policy evaluator cannot be bound."""

    status_code = 503
    default_detail = "Audit read unavailable"
    default_code = "authorization_unavailable"
