"""Organizer event submission log serializers (CTF-1305, ADR-028-R4).

The search body is closed and bounded: unknown fields, an inverted time window,
and oversized pages or search text are rejected before the query runs. Rows
carry the stored submitted value but never the participant email, the source
IP address, or an authored flag.
"""

from __future__ import annotations

from datetime import datetime

from rest_framework import serializers

from shared.api.closed_serializer import ClosedSerializer

SUBMISSION_SEARCH_MAX_PAGE_SIZE = 200
SUBMISSION_SEARCH_DEFAULT_PAGE_SIZE = 50


class EventSubmissionSearchSerializer(ClosedSerializer):
    """Typed filters, literal search text, and the page for one event's submission log."""

    result = serializers.ChoiceField(choices=("correct", "incorrect"), required=False)
    participant = serializers.UUIDField(required=False)
    challenge = serializers.UUIDField(required=False)
    submitted_after = serializers.DateTimeField(required=False)
    submitted_before = serializers.DateTimeField(required=False)
    search = serializers.CharField(required=False, allow_blank=True, max_length=100, trim_whitespace=False)
    page = serializers.IntegerField(required=False, min_value=1, default=1)
    page_size = serializers.IntegerField(
        required=False,
        min_value=1,
        max_value=SUBMISSION_SEARCH_MAX_PAGE_SIZE,
        default=SUBMISSION_SEARCH_DEFAULT_PAGE_SIZE,
    )

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        """Reject an inverted time window before it reaches the query."""
        after = attrs.get("submitted_after")
        before = attrs.get("submitted_before")
        if isinstance(after, datetime) and isinstance(before, datetime) and after > before:
            raise serializers.ValidationError(
                {"submitted_after": "submitted_after must not be later than submitted_before."}
            )
        return attrs


class EventSubmissionRowSerializer(serializers.Serializer):
    """One submission in the organizer log."""

    id = serializers.CharField(read_only=True)
    participant_id = serializers.CharField(read_only=True)
    participant_name = serializers.CharField(read_only=True)
    challenge_id = serializers.CharField(read_only=True)
    challenge_name = serializers.CharField(read_only=True)
    is_correct = serializers.BooleanField(read_only=True)
    submitted_flag = serializers.CharField(
        read_only=True, help_text="The stored submitted value; a signed receipt keeps its redaction marker"
    )
    points_awarded = serializers.IntegerField(read_only=True)
    attempt_number = serializers.IntegerField(read_only=True)
    submitted_at = serializers.DateTimeField(read_only=True)


class EventSubmissionPageSerializer(serializers.Serializer):
    """One page of the organizer log with the filtered total and the next page number."""

    submissions = EventSubmissionRowSerializer(many=True, read_only=True)
    count = serializers.IntegerField(read_only=True)
    page = serializers.IntegerField(read_only=True)
    page_size = serializers.IntegerField(read_only=True)
    next_page = serializers.IntegerField(read_only=True, allow_null=True)
