"""CTF services package.

This package contains service modules for CTF business logic:
- event: Event lifecycle management
- challenge: Challenge CRUD and flag operations
- participant: Participant management
- submission: Flag submission and scoring
- scoring: Score calculation and leaderboards
- award: Organizer-granted awards
- attachment: Challenge file attachments
- range: Range provisioning integration
- notification: Email notifications
"""

from ctf.models.flag import normalize_static_flag
from ctf.policy_admin import policy_admin_registrations
from ctf.services.attachment import (
    add_challenge_file,
    get_challenge_files,
    get_download_url,
    remove_challenge_file,
)
from ctf.services.authorization_inventory import list_authorization_event_uuids
from ctf.services.award import (
    get_event_awards,
    get_participant_awards,
    grant_award,
    revoke_award,
)
from ctf.services.bracket import (
    assign_participant_bracket,
    create_bracket,
    delete_bracket,
    get_bracket,
    list_brackets,
    remove_participant_bracket,
    update_bracket,
)
from ctf.services.challenge._challenge_read import get_available_challenges, get_challenge, list_challenges_for_event
from ctf.services.challenge._challenge_write import create_challenge, delete_challenge, update_challenge
from ctf.services.challenge._flag_crud import add_flag, remove_flag, update_flag
from ctf.services.challenge._flag_verify import verify_flag, verify_single_flag
from ctf.services.challenge._prerequisites import (
    add_prerequisite,
    check_prerequisites_met,
    get_dependents,
    get_prerequisites,
    remove_prerequisite,
)
from ctf.services.content_hydration import (
    assert_event_content_hydration_ready,
    hydrate_event_ctf_content,
)
from ctf.services.content_refresh import ContentRefreshResult, refresh_event_ctf_content
from ctf.services.content_resolution import resolve_scenario_ctf_content
from ctf.services.dashboard import active_event_summary
from ctf.services.event._crud import create_event, create_event_for_credential, event_pk_if_exists
from ctf.services.event._deletion import delete_event, force_delete_event
from ctf.services.event._lifecycle import (
    activate_event,
    archive_event,
    cancel_event,
    complete_event,
    end_event,
    open_registration,
    pause_event,
    resume_event,
    schedule_event,
    start_event,
)
from ctf.services.event._lookup import get_event
from ctf.services.event._queries import get_event_stats, get_organizer_events
from ctf.services.event._update import update_event
from ctf.services.hint import (
    add_hint,
    get_hints,
    get_total_hint_penalty,
    get_unlocked_hints,
    remove_hint,
    update_hint,
    use_hint,
)
from ctf.services.identity_cutover import (
    apply_identity_cutover_resources as apply_identity_cutover_resources,
)
from ctf.services.identity_cutover import (
    confirm_identity_cutover_publication as confirm_identity_cutover_publication,
)
from ctf.services.identity_cutover import (
    identity_cutover_disposition as identity_cutover_disposition,
)
from ctf.services.identity_cutover import (
    identity_cutover_relationships as identity_cutover_relationships,
)
from ctf.services.identity_cutover import (
    pending_identity_cutover_work as pending_identity_cutover_work,
)
from ctf.services.participant.auth import authenticate_ctf_participant
from ctf.services.participant.bulk_import import bulk_import_participants
from ctf.services.participant.credentials import ParticipantPasswordIssuance, reset_participant_password
from ctf.services.participant.lifecycle import add_participant, delete_participant, resend_login_info
from ctf.services.participant.moderation import (
    ban_participant,
    disqualify_participant,
    requalify_participant,
    set_participant_hidden,
    set_participant_role,
    unban_participant,
)
from ctf.services.participant.queries import get_participant, get_participant_by_user, list_participants_for_event
from ctf.services.principal_participation import admit_service_participant, participant_for_credential
from ctf.services.public_registration import (
    approve_public_registration_request,
    list_pending_public_registration_requests,
    purge_expired_public_registration_requests,
    reject_public_registration_request,
    resolve_public_event,
    submit_public_registration_request,
)
from ctf.services.range.lifecycle import cleanup_event_ranges, destroy_participant_range
from ctf.services.range.provision import provision_participant_range
from ctf.services.range.status import get_range_status, update_participant_range_status
from ctf.services.range.tasks import get_provision_progress, request_event_provisioning
from ctf.services.scoring._read import calculate_score, get_participant_rank, get_scoreboard, get_team_scoreboard
from ctf.services.scoring._stats import get_challenge_statistics, get_event_statistics, get_score_timeline
from ctf.services.submission import (
    get_challenge_submissions,
    get_correct_submissions,
    get_participant_submissions,
    submit_flag,
)

__all__ = [
    "ContentRefreshResult",
    "ParticipantPasswordIssuance",
    "activate_event",
    "active_event_summary",
    "add_challenge_file",
    "add_flag",
    "add_hint",
    "add_participant",
    "add_prerequisite",
    "admit_service_participant",
    "approve_public_registration_request",
    "archive_event",
    "assert_event_content_hydration_ready",
    "assign_participant_bracket",
    "authenticate_ctf_participant",
    "ban_participant",
    "bulk_import_participants",
    "calculate_score",
    "cancel_event",
    "check_prerequisites_met",
    "cleanup_event_ranges",
    "complete_event",
    "create_bracket",
    "create_challenge",
    "create_event",
    "create_event_for_credential",
    "delete_bracket",
    "delete_challenge",
    "delete_event",
    "delete_participant",
    "destroy_participant_range",
    "disqualify_participant",
    "end_event",
    "event_pk_if_exists",
    "force_delete_event",
    "get_available_challenges",
    "get_bracket",
    "get_challenge",
    "get_challenge_files",
    "get_challenge_statistics",
    "get_challenge_submissions",
    "get_correct_submissions",
    "get_dependents",
    "get_download_url",
    "get_event",
    "get_event_awards",
    "get_event_statistics",
    "get_event_stats",
    "get_hints",
    "get_organizer_events",
    "get_participant",
    "get_participant_awards",
    "get_participant_by_user",
    "get_participant_rank",
    "get_participant_submissions",
    "get_prerequisites",
    "get_provision_progress",
    "get_range_status",
    "get_score_timeline",
    "get_scoreboard",
    "get_team_scoreboard",
    "get_total_hint_penalty",
    "get_unlocked_hints",
    "grant_award",
    "hydrate_event_ctf_content",
    "list_authorization_event_uuids",
    "list_brackets",
    "list_challenges_for_event",
    "list_participants_for_event",
    "list_pending_public_registration_requests",
    "normalize_static_flag",
    "open_registration",
    "participant_for_credential",
    "pause_event",
    "policy_admin_registrations",
    "provision_participant_range",
    "purge_expired_public_registration_requests",
    "refresh_event_ctf_content",
    "reject_public_registration_request",
    "remove_challenge_file",
    "remove_flag",
    "remove_hint",
    "remove_participant_bracket",
    "remove_prerequisite",
    "requalify_participant",
    "request_event_provisioning",
    "resend_login_info",
    "reset_participant_password",
    "resolve_public_event",
    "resolve_scenario_ctf_content",
    "resume_event",
    "revoke_award",
    "schedule_event",
    "set_participant_hidden",
    "set_participant_role",
    "start_event",
    "submit_flag",
    "submit_public_registration_request",
    "unban_participant",
    "update_bracket",
    "update_challenge",
    "update_event",
    "update_flag",
    "update_hint",
    "update_participant_range_status",
    "use_hint",
    "verify_flag",
    "verify_single_flag",
]
