"""Organizer event submission log (CTF-1305, ADR-028-R4).

A read-only POST carries the filters so that search text, which can hold a
complete flag, stays out of URLs, referrers, and access logs. The view never
logs the body.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response

from ctf.api._base import CTF_ORGANIZER_PERMISSIONS, NeverCachedAPIView, _CtfApiError
from ctf.api.organizer._base import _EVENT_READ, _resolve_owned_event
from ctf.api.serializers import EventSubmissionPageSerializer, EventSubmissionSearchSerializer
from ctf.enums import EventCapability
from ctf.services.submission import SubmissionFilters, filter_event_submissions
from shared.api.schema import ApiErrorSerializer
from shared.api.strict_json import ClosedJSONParser

if TYPE_CHECKING:
    from uuid import UUID

    from ctf.models import CTFSubmission

_RESULT_CORRECTNESS = {"correct": True, "incorrect": False}


def _filters(params: dict[str, Any]) -> SubmissionFilters:
    """Map the validated search body to the service filters."""
    return SubmissionFilters(
        is_correct=_RESULT_CORRECTNESS.get(params.get("result", "")),
        participant_id=params.get("participant"),
        challenge_id=params.get("challenge"),
        submitted_after=params.get("submitted_after"),
        submitted_before=params.get("submitted_before"),
        search=params.get("search", ""),
    )


def _row(submission: CTFSubmission) -> dict[str, object]:
    """Render one log row; the email, source IP, and authored flags stay out."""
    return {
        "id": str(submission.id),
        "participant_id": str(submission.participant_id),
        "participant_name": submission.participant.name,
        "challenge_id": str(submission.challenge_id),
        "challenge_name": submission.challenge.name,
        "is_correct": submission.is_correct,
        "submitted_flag": submission.submitted_flag,
        "points_awarded": submission.points_awarded,
        "attempt_number": submission.attempt_number,
        "submitted_at": submission.submitted_at,
    }


class EventSubmissionSearchView(NeverCachedAPIView):
    """Search one event's submissions (owner, co-organizer, or judge)."""

    parser_classes = [ClosedJSONParser]
    permission_classes = CTF_ORGANIZER_PERMISSIONS
    required_read_scopes = _EVENT_READ
    # A read-only POST: it needs the read scope, as the range-access POST does.
    required_write_scopes = _EVENT_READ

    @extend_schema(
        request=EventSubmissionSearchSerializer,
        responses={
            200: EventSubmissionPageSerializer,
            400: ApiErrorSerializer,
            404: ApiErrorSerializer,
            503: ApiErrorSerializer,
        },
    )
    def post(self, request: Request, event_id: UUID) -> Response:
        """Authorize the event, validate the filters, and return one page of rows."""
        try:
            event = _resolve_owned_event(request, event_id, capability=EventCapability.SUBMISSIONS)
        except _CtfApiError as exc:
            return exc.to_response(request)
        query = EventSubmissionSearchSerializer(data=request.data)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        submissions = filter_event_submissions(event.id, _filters(params))
        page, size = params["page"], params["page_size"]
        start = (page - 1) * size
        count = submissions.count()
        payload = {
            "submissions": [_row(item) for item in submissions[start : start + size]],
            "count": count,
            "page": page,
            "page_size": size,
            "next_page": page + 1 if start + size < count else None,
        }
        return Response(EventSubmissionPageSerializer(payload).data)
