"""Administer API for operator-controlled portal secret rotation (#3032)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.response import Response
from rest_framework.views import APIView

from cms.services.secret_rotation import (
    SecretRotationAdminError,
    SecretRotationAuditContext,
    SecretRotationTargetStatus,
    get_secret_rotation_settings,
    reconcile_secret_rotation_baseline,
    reset_secret_rotation_interval,
    trigger_immediate_rotation,
    update_secret_rotation_interval,
)
from config.api_administer_leases import StrictIntegerField, StrictObjectSerializer
from shared.api.errors import api_error_response
from shared.api.permissions import IsAuthenticatedSessionOrApiToken
from shared.api.principals import authenticated_credential
from shared.api.strict_json import ClosedJSONParser
from shared.api_tokens.authentication import ApiTokenAuthentication
from shared.audit import get_client_ip, get_request_id, request_audit
from shared.contracts.secret_rotation import MAX_ROTATION_DAYS, NEVER, RotationInterval
from shared.credentials import CredentialContext

if TYPE_CHECKING:
    from rest_framework.request import Request

_ERROR_STATUS = {
    SecretRotationAdminError.Kind.FORBIDDEN: 403,
    SecretRotationAdminError.Kind.UNKNOWN_TARGET: 404,
    SecretRotationAdminError.Kind.INVALID_INTERVAL: 400,
    SecretRotationAdminError.Kind.REVISION_CONFLICT: 409,
    SecretRotationAdminError.Kind.ROTATION_PENDING: 409,
    SecretRotationAdminError.Kind.CONSUMER_ADOPTION_PENDING: 409,
    SecretRotationAdminError.Kind.UNSUPPORTED_BACKEND: 501,
    SecretRotationAdminError.Kind.PROVIDER_ERROR: 502,
}


@extend_schema_field(
    {
        "oneOf": [
            {"type": "integer", "minimum": 1, "maximum": MAX_ROTATION_DAYS},
            {"type": "string", "enum": [NEVER]},
        ]
    }
)
class RotationIntervalField(serializers.Field):
    """Accept a strict integer in 1..MAX_ROTATION_DAYS or the literal string 'never'."""

    def to_internal_value(self, data: object) -> RotationInterval:
        """Validate a rotation interval as integer days or 'never'."""
        if data == NEVER:
            return NEVER
        if isinstance(data, bool) or not isinstance(data, int):
            raise serializers.ValidationError("Supply a whole number of days (1-365) or 'never'.")
        if data < 1 or data > MAX_ROTATION_DAYS:
            raise serializers.ValidationError(f"Interval must be between 1 and {MAX_ROTATION_DAYS} days.")
        return data

    def to_representation(self, value: RotationInterval) -> int | str:
        """Return the raw integer days or 'never' literal."""
        return value


class SecretRotationTargetStatusSerializer(serializers.Serializer):
    """Serialize one portal secret target's rotation state."""

    target = serializers.CharField()
    baseline = RotationIntervalField()
    override = RotationIntervalField(allow_null=True)
    effective = RotationIntervalField()
    effective_source = serializers.ChoiceField(choices=["deployment", "runtime"])
    revision = serializers.IntegerField(min_value=0)
    pending_operation = serializers.CharField(allow_blank=True)
    pending_version_id = serializers.CharField(allow_blank=True)
    last_rotated_at = serializers.CharField(allow_null=True)
    last_rotation_status = serializers.ChoiceField(choices=["idle", "pending", "succeeded", "failed"])
    last_rotation_error_code = serializers.CharField(allow_blank=True)
    capability = serializers.ChoiceField(choices=["supported", "unsupported", "not_applicable"], default="supported")
    capability_reason = serializers.CharField(allow_blank=True, default="")


class SecretRotationSettingsSerializer(serializers.Serializer):
    """Serialize all portal secret rotation targets."""

    targets = SecretRotationTargetStatusSerializer(many=True)


class UpdateSecretRotationSerializer(StrictObjectSerializer):
    """Strict replacement of one target's rotation interval under revision CAS."""

    expected_revision = StrictIntegerField(min_value=0)
    interval = RotationIntervalField()


class ResetSecretRotationSerializer(StrictObjectSerializer):
    """Strict reset of one target's runtime override under revision CAS."""

    expected_revision = StrictIntegerField(min_value=0)


def _target_payload(item: SecretRotationTargetStatus) -> dict[str, object]:
    """Convert a target status dataclass into its serializer mapping."""
    return {
        "target": item.target,
        "baseline": item.baseline,
        "override": item.override,
        "effective": item.effective,
        "effective_source": item.effective_source,
        "revision": item.revision,
        "pending_operation": item.pending_operation,
        "pending_version_id": item.pending_version_id,
        "last_rotated_at": item.last_rotated_at,
        "last_rotation_status": item.last_rotation_status,
        "last_rotation_error_code": item.last_rotation_error_code,
        "capability": item.capability,
        "capability_reason": item.capability_reason,
    }


def _audit_context(request: Request, actor: CredentialContext) -> SecretRotationAuditContext:
    """Build strict audit attribution from the authenticated request."""
    attribution = request_audit(request, credential=actor)
    return SecretRotationAuditContext(
        actor_type=attribution.actor_type,
        actor_id=attribution.actor_id,
        actor_principal_uuid=actor.principal.uuid,
        request_id=get_request_id(request),
        source_ip=get_client_ip(request),
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:500],
    )


def _error_response(request: Request, exc: SecretRotationAdminError) -> Response:
    """Map a classified rotation error onto the bounded API error envelope."""
    return api_error_response(
        code=exc.kind.value,
        message=exc.message,
        status_code=_ERROR_STATUS[exc.kind],
        request=request,
    )


class _SecretRotationAdminView(APIView):
    """Shared authentication, parser, and audit-context base for rotation endpoints."""

    authentication_classes = [ApiTokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticatedSessionOrApiToken]
    parser_classes = [ClosedJSONParser]
    policy_administration = True

    def _actor(self, request: Request) -> CredentialContext:
        return authenticated_credential(request)

    def _audit(self, request: Request) -> SecretRotationAuditContext:
        return _audit_context(request, authenticated_credential(request))


class SecretRotationSettingsView(_SecretRotationAdminView):
    """List rotation schedules and last rotation status for all portal secrets."""

    @extend_schema(
        responses=SecretRotationSettingsSerializer,
        operation_id="api_v1_administer_secret_rotation_retrieve",
    )
    def get(self, request: Request) -> Response:
        """Return all portal secret rotation targets and their effective state."""
        try:
            targets = get_secret_rotation_settings(self._actor(request))
        except SecretRotationAdminError as exc:
            return _error_response(request, exc)
        return Response(SecretRotationSettingsSerializer({"targets": [_target_payload(t) for t in targets]}).data)


class SecretRotationTargetUpdateView(_SecretRotationAdminView):
    """Update one secret target's rotation interval (1..365 or 'never')."""

    serializer_class = UpdateSecretRotationSerializer

    @extend_schema(
        request=UpdateSecretRotationSerializer,
        responses=SecretRotationTargetStatusSerializer,
        operation_id="api_v1_administer_secret_rotation_update",
    )
    def put(self, request: Request, target: str) -> Response:
        """Replace one target's rotation interval under revision CAS."""
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            item = update_secret_rotation_interval(
                self._actor(request),
                target,
                data["interval"],
                expected_revision=data["expected_revision"],
                audit=self._audit(request),
            )
        except SecretRotationAdminError as exc:
            return _error_response(request, exc)
        return Response(SecretRotationTargetStatusSerializer(_target_payload(item)).data)


class SecretRotationTargetResetView(_SecretRotationAdminView):
    """Reset one secret target to its deployment baseline interval."""

    serializer_class = ResetSecretRotationSerializer

    @extend_schema(
        request=ResetSecretRotationSerializer,
        responses=SecretRotationTargetStatusSerializer,
        operation_id="api_v1_administer_secret_rotation_reset",
    )
    def post(self, request: Request, target: str) -> Response:
        """Remove one target's runtime override so the deployment baseline applies."""
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            item = reset_secret_rotation_interval(
                self._actor(request),
                target,
                expected_revision=serializer.validated_data["expected_revision"],
                audit=self._audit(request),
            )
        except SecretRotationAdminError as exc:
            return _error_response(request, exc)
        return Response(SecretRotationTargetStatusSerializer(_target_payload(item)).data)


class SecretRotationTargetRotateView(_SecretRotationAdminView):
    """Trigger an immediate rotation for one secret target."""

    @extend_schema(
        request=None,
        responses=SecretRotationTargetStatusSerializer,
        operation_id="api_v1_administer_secret_rotation_rotate",
    )
    def post(self, request: Request, target: str) -> Response:
        """Start an immediate rotation for the requested secret target."""
        try:
            item = trigger_immediate_rotation(
                self._actor(request),
                target,
                audit=self._audit(request),
            )
        except SecretRotationAdminError as exc:
            return _error_response(request, exc)
        return Response(SecretRotationTargetStatusSerializer(_target_payload(item)).data)


class SecretRotationTargetReconcileView(_SecretRotationAdminView):
    """Reconcile one secret target's provider schedule with the deployment baseline."""

    @extend_schema(
        request=None,
        responses=SecretRotationTargetStatusSerializer,
        operation_id="api_v1_administer_secret_rotation_reconcile",
    )
    def post(self, request: Request, target: str) -> Response:
        """Apply the deployment baseline or pending 'never' restoration for one target."""
        try:
            item = reconcile_secret_rotation_baseline(
                self._actor(request),
                target,
                audit=self._audit(request),
            )
        except SecretRotationAdminError as exc:
            return _error_response(request, exc)
        return Response(SecretRotationTargetStatusSerializer(_target_payload(item)).data)
