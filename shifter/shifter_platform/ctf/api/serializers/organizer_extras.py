"""Moderation, staff, transfer, webhook, and page serializers (python:S104 split).

Split from ``organizer_ops``; import through ``ctf.api.serializers`` as
before.
"""

from __future__ import annotations

from rest_framework import serializers

from ctf.models.event import MAX_EVENT_PAGE_BODY_CHARS


class ParticipantModerationRequestSerializer(serializers.Serializer):
    """Optional reason accompanying a ban or disqualification."""

    reason = serializers.CharField(required=False, allow_blank=True, max_length=2000)


class ParticipantRoleRequestSerializer(serializers.Serializer):
    """Target participation role for the role endpoint (CTF-604)."""

    role = serializers.CharField(max_length=16)


class ParticipantHiddenRequestSerializer(serializers.Serializer):
    """Target scoreboard visibility for the hidden endpoint (CTF-606)."""

    hidden = serializers.BooleanField()


class ParticipantUsernameRequestSerializer(serializers.Serializer):
    """New login handle for the username-rename endpoints (#1206/#1593)."""

    username = serializers.CharField(max_length=49)


class EventStaffMemberSerializer(serializers.Serializer):
    """One delegated staff assignment on an event (CTF-607)."""

    principal_uuid = serializers.UUIDField(read_only=True)
    role = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True, allow_null=True)


class EventAuthorityPendingSerializer(serializers.Serializer):
    """Observational receipt for an exact pending domain authority command."""

    id = serializers.UUIDField(read_only=True)
    kind = serializers.ChoiceField(choices=("assign", "revoke", "transfer"), read_only=True)
    target_principal_uuid = serializers.UUIDField(read_only=True)
    requested_role = serializers.CharField(read_only=True, allow_blank=True)
    created_at = serializers.DateTimeField(read_only=True)
    total_effects = serializers.IntegerField(read_only=True)
    completed_effects = serializers.IntegerField(read_only=True)


class EventStaffListResponseSerializer(serializers.Serializer):
    """Envelope for the event staff listing."""

    staff = EventStaffMemberSerializer(many=True, read_only=True)
    pending_transition = EventAuthorityPendingSerializer(read_only=True, allow_null=True)


class EventStaffAssignRequestSerializer(serializers.Serializer):
    """Assign one exact active human or service principal to an event role."""

    principal_uuid = serializers.UUIDField()
    role = serializers.CharField(max_length=16)


class EventOwnershipTransferRequestSerializer(serializers.Serializer):
    """Ownership-transfer request for an existing co-organizer principal."""

    principal_uuid = serializers.UUIDField()


class ChallengeImportRequestSerializer(serializers.Serializer):
    """Challenge import request: the export document itself (CTF-1101/1104)."""

    payload = serializers.DictField()


class ChallengeImportErrorSerializer(serializers.Serializer):
    """One skipped import entry with its reason."""

    index = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True, required=False)
    error = serializers.CharField(read_only=True)


class ChallengeImportResultSerializer(serializers.Serializer):
    """Partial-success import outcome."""

    created = serializers.ListField(child=serializers.CharField(), read_only=True)
    errors = ChallengeImportErrorSerializer(many=True, read_only=True)


class WebhookSerializer(serializers.Serializer):
    """One registered webhook endpoint (CTF-1203); secrets never round-trip."""

    id = serializers.CharField(read_only=True)
    url = serializers.CharField(read_only=True)
    subscribed_events = serializers.ListField(child=serializers.CharField(), read_only=True)
    active = serializers.BooleanField(read_only=True)
    has_secret = serializers.BooleanField(read_only=True)
    last_status = serializers.CharField(read_only=True, allow_blank=True)
    last_delivery_at = serializers.DateTimeField(read_only=True, allow_null=True)


class WebhookListResponseSerializer(serializers.Serializer):
    """Envelope for the event webhook listing."""

    webhooks = WebhookSerializer(many=True, read_only=True)


class WebhookWriteSerializer(serializers.Serializer):
    """Webhook registration request."""

    url = serializers.URLField(max_length=500)
    secret = serializers.CharField(required=False, allow_blank=True, max_length=128)
    subscribed_events = serializers.ListField(child=serializers.CharField(), required=False, max_length=10)


class EventPageSerializer(serializers.Serializer):
    """One organizer-authored event page (CTF-1303)."""

    id = serializers.CharField(read_only=True)
    title = serializers.CharField(read_only=True)
    slug = serializers.CharField(read_only=True)
    body = serializers.CharField(read_only=True)
    order = serializers.IntegerField(read_only=True)


class EventPagesResponseSerializer(serializers.Serializer):
    """Envelope for the event page listing."""

    pages = EventPageSerializer(many=True, read_only=True)


class EventPageWriteSerializer(serializers.Serializer):
    """Create/update body for a custom page."""

    title = serializers.CharField(max_length=120)
    slug = serializers.SlugField(required=False, allow_blank=True, max_length=140)
    # Bound the organizer-authored source: it is untrusted input rendered to
    # other participants, so a hostile or fat-fingered payload cannot balloon
    # the request, row, response, or render work (#1854).
    body = serializers.CharField(max_length=MAX_EVENT_PAGE_BODY_CHARS)
    order = serializers.IntegerField(required=False, min_value=0)


class ChallengeExportQuerySerializer(serializers.Serializer):
    """Optional export format for the challenge export read."""

    fmt = serializers.ChoiceField(choices=["bigrae", "shifter", "ctfd"], required=False, default="shifter")


class AnalyticsScoreBucketSerializer(serializers.Serializer):
    """One fixed-width score histogram bucket."""

    to = serializers.IntegerField()
    count = serializers.IntegerField()

    def get_fields(self) -> dict[str, serializers.Field]:
        """Declare the ``from`` bound; ``from`` is a Python keyword."""
        fields = super().get_fields()
        fields["from"] = serializers.IntegerField()
        return fields


class AnalyticsSolvePointSerializer(serializers.Serializer):
    """Correct solves in one hour of the event."""

    hour = serializers.DateTimeField(allow_null=True)
    solves = serializers.IntegerField()


class AnalyticsChallengeSerializer(serializers.Serializer):
    """Solve rate against point value for one challenge."""

    name = serializers.CharField()
    points = serializers.IntegerField()
    solves = serializers.IntegerField()
    attempts = serializers.IntegerField()
    solve_rate = serializers.FloatField()


class AnalyticsEngagementSerializer(serializers.Serializer):
    """Cohort activity, attempt breadth, and hint use."""

    registered = serializers.IntegerField()
    active = serializers.IntegerField()
    with_submissions = serializers.IntegerField()
    avg_challenges_attempted = serializers.FloatField()
    hints_used = serializers.IntegerField()


class EventAnalyticsSerializer(serializers.Serializer):
    """Organizer analytics response for one event (CTF-1302)."""

    event_id = serializers.UUIDField()
    score_distribution = AnalyticsScoreBucketSerializer(many=True)
    solve_timeline = AnalyticsSolvePointSerializer(many=True)
    challenges = AnalyticsChallengeSerializer(many=True)
    engagement = AnalyticsEngagementSerializer()
