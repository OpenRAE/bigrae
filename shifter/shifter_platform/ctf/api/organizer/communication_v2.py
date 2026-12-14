"""API v2 communication target discovery with bounded scan windows (#3076).

The v1 routes page a capped candidate set by offset. These v2 routes admit one
bounded candidate window for each request and continue with an opaque cursor.
"""

from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response

from ctf.api.organizer.communication import CommunicationView, request_actor, validate_query
from ctf.api.serializers.communication_console import (
    CommunicationTargetOptionsScanQuerySerializer,
    CommunicationTargetOptionsScanSerializer,
    CommunicationTargetScanQuerySerializer,
    CommunicationTargetScanSerializer,
)
from ctf.services.communication import targets


class CommunicationTargetScanView(CommunicationView):
    """List one scan window of workspace events where the actor may author a communication."""

    @extend_schema(
        operation_id="ctf_communications_targets_scan",
        parameters=[CommunicationTargetScanQuerySerializer],
        responses=CommunicationTargetScanSerializer,
    )
    def get(self, request: Request) -> Response:
        """Project authorized workspace targets from one bounded scan window."""
        query = validate_query(request, CommunicationTargetScanQuerySerializer)
        data = targets.scan_targets(
            request_actor(request),
            workspace_uuid=query.get("workspace_id"),
            limit=query["limit"],
            cursor=query.get("cursor"),
        )
        return Response(CommunicationTargetScanSerializer(data).data)


class CommunicationTargetOptionsScanView(CommunicationView):
    """Discover native direct campaign parents from one bounded scan window."""

    @extend_schema(
        operation_id="ctf_communications_target_options_scan",
        parameters=[CommunicationTargetOptionsScanQuerySerializer],
        responses=CommunicationTargetOptionsScanSerializer,
    )
    def get(self, request: Request) -> Response:
        """List admitted events and their parents from one bounded scan window."""
        query = validate_query(request, CommunicationTargetOptionsScanQuerySerializer)
        parent_type = next((name for name in ("account", "organization", "workspace") if name in query), None)
        data = targets.scan_target_options(
            request_actor(request),
            parent_type=parent_type,
            parent_uuid=query[parent_type] if parent_type is not None else None,
            limit=query["limit"],
            cursor=query.get("cursor"),
        )
        return Response(CommunicationTargetOptionsScanSerializer(data).data)
