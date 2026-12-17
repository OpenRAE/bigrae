"""Principal-aware range-to-workspace scope administration API (PLAT-237, #1944).

List the ranges scoped to a workspace and reassign a range's workspace scope.
The owning CMS service authorizes the source and destination scopes. Ranges and
workspaces are addressed by public UUIDs only. Every serializer is explicit, so
no internal id, range spec, or range detail crosses the boundary.
"""

from uuid import UUID

from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from cms import services
from cms.exceptions import RangeScopeAdminError
from cms.models import RangeInstance
from shared.api.closed_serializer import ClosedSerializer
from shared.api.errors import api_error_response
from shared.api.permissions import IsAuthenticatedSessionOrApiToken
from shared.api.principals import authenticated_credential
from shared.api.strict_json import ClosedJSONParser
from shared.api_tokens.authentication import ApiTokenAuthentication
from shared.audit import request_audit
from shared.authorization import configured_authorization_provider
from shared.range_workspace_aggregate import range_instance_ids_in_domain_aggregates

# Classified scope-error -> bounded HTTP status. Every non-not-found outcome is an
# opaque 409 so a caller cannot distinguish an authority, archive, membership,
# drift, or aggregate-lock failure from one another.
_SCOPE_ERROR_STATUS = {
    RangeScopeAdminError.Kind.NOT_FOUND: 404,
    RangeScopeAdminError.Kind.TARGET_DENIED: 409,
    RangeScopeAdminError.Kind.CONFLICT: 409,
    RangeScopeAdminError.Kind.PUBLICATION_PENDING: 409,
    RangeScopeAdminError.Kind.NOT_REASSIGNABLE: 409,
}

# Authored per-kind user-facing messages, selected by the classified kind. The
# response message is one of this fixed set of literals rather than ``str(exc)``,
# so exception text never flows into the response body (CodeQL py/stack-trace-exposure).
_SCOPE_ERROR_MESSAGES = {
    RangeScopeAdminError.Kind.NOT_FOUND: "Range not found",
    RangeScopeAdminError.Kind.TARGET_DENIED: "Target workspace is not eligible for this move",
    RangeScopeAdminError.Kind.CONFLICT: "The range's workspace scope changed; refresh and try again",
    RangeScopeAdminError.Kind.PUBLICATION_PENDING: "Authorization update pending; retry the same move",
    RangeScopeAdminError.Kind.NOT_REASSIGNABLE: "This range's workspace scope cannot be reassigned",
}


class RangeScopeBindingSerializer(serializers.Serializer):
    """Bounded, read-only projection of a range scoped to a workspace.

    Explicit fields only (never a ``ModelSerializer``): no internal workspace or
    range id, range spec, instance/IP/access detail, credential, or ORM object is
    exposed.
    """

    request_id = serializers.SerializerMethodField()
    owner_id = serializers.IntegerField(source="user_id", allow_null=True)
    range_source = serializers.CharField()
    status = serializers.CharField()
    scenario_id = serializers.CharField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField(allow_null=True)
    is_reassignable = serializers.SerializerMethodField()

    def get_request_id(self, obj: RangeInstance) -> str | None:
        """Return the durable request correlation UUID, or null for a legacy request-less row."""
        return str(obj.request.request_id) if obj.request else None

    def get_is_reassignable(self, obj: RangeInstance) -> bool:
        """Whether this range's scope may be reassigned here.

        This listing hint excludes known aggregate and runtime restrictions.
        The move command rechecks custody, scope and authorization.
        """
        if obj.request is None:
            return False
        bound: set[int] = self.context.get("aggregate_bound_ids", set())
        if obj.owner_principal_uuid is not None:
            eligible: set[UUID] = self.context["principal_move_candidates"]
            return obj.pk not in bound and obj.request.request_id in eligible
        return obj.pk not in bound and obj.pk in self.context["legacy_move_ids"]


class RangeWorkspaceRebindResultSerializer(serializers.Serializer):
    """Bounded result: whether the binding changed (``false`` = idempotent no-op)."""

    changed = serializers.BooleanField()


class PolicyRangeWorkspaceCommandSerializer(ClosedSerializer):
    """The target UUID is the only client-controlled scope datum."""

    target_workspace_uuid = serializers.UUIDField()


@extend_schema_view(
    get=extend_schema(
        responses=RangeScopeBindingSerializer(many=True),
        operation_id="api_v1_cms_workspace_range_scope_list",
    )
)
class PolicyWorkspaceRangeScopeListView(ListAPIView):
    """Replace admission and the query gate; keep pagination and aggregate hints."""

    authentication_classes = [ApiTokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticatedSessionOrApiToken]
    serializer_class = RangeScopeBindingSerializer

    def get_queryset(self) -> QuerySet[RangeInstance]:
        """Return range bindings for a workspace the caller can administer."""
        try:
            return services.policy_list_range_scope_bindings(
                authenticated_credential(self.request),
                configured_authorization_provider(),
                workspace_uuid=self.kwargs["workspace_uuid"],
            )
        except RangeScopeAdminError as exc:
            raise NotFound("Workspace unavailable") from exc

    def list(self, request: Request, *args: object, **kwargs: object) -> Response:
        """Paginate, resolve aggregate membership once for the page, then serialize.

        Computing the aggregate-bound id set for exactly the page's rows keeps the
        ``is_reassignable`` calculation out of an N+1 per-row query.
        """
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        rows = list(page if page is not None else queryset)
        bound = range_instance_ids_in_domain_aggregates(
            [(row.request.request_id, row.pk) for row in rows if row.request is not None]
        )
        candidates = services.principal_range_scope_move_candidates(
            [row.request.request_id for row in rows if row.request is not None and row.owner_principal_uuid is not None]
        )
        serializer = self.get_serializer(
            rows,
            many=True,
            context={
                **self.get_serializer_context(),
                "aggregate_bound_ids": bound,
                "principal_move_candidates": candidates,
                "legacy_move_ids": services.legacy_range_scope_move_ids(rows),
            },
        )
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)


class PolicyRangeWorkspaceRebindView(APIView):
    """Owning service authorizes source and destination, never a staff fallback."""

    authentication_classes = [ApiTokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticatedSessionOrApiToken]
    parser_classes = [ClosedJSONParser, FormParser, MultiPartParser]

    @extend_schema(
        request=PolicyRangeWorkspaceCommandSerializer,
        responses=RangeWorkspaceRebindResultSerializer,
        operation_id="api_v1_cms_range_workspace_rebind",
    )
    def post(self, request: Request, request_id: UUID) -> Response:
        command = PolicyRangeWorkspaceCommandSerializer(data=request.data)
        command.is_valid(raise_exception=True)
        actor = authenticated_credential(request)
        try:
            result = services.policy_rebind_range_workspace(
                actor,
                configured_authorization_provider(),
                request_id=request_id,
                target_workspace_uuid=command.validated_data["target_workspace_uuid"],
                audit=request_audit(request, credential=actor),
            )
        except RangeScopeAdminError as exc:
            return api_error_response(
                code=exc.kind.value,
                message=_SCOPE_ERROR_MESSAGES[exc.kind],
                status_code=_SCOPE_ERROR_STATUS[exc.kind],
                request=request,
            )
        return Response(RangeWorkspaceRebindResultSerializer(result).data)
