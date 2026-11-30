---
id: CTF-1305
title: "Submission History"
status: ACTIVE
type: FUNCTIONAL
priority: SHOULD
wave: 2
created_at: 2026-03-18T20:39:10.693422Z
updated_at: 2026-11-26T00:00:00Z
---

# CTF-1305: Submission History

## Statement

The system should record and display all flag submission attempts. Organizers shall be able to view, search, and filter all submissions across an event (correct, incorrect, by participant, by challenge, by time). Participants shall be able to view their own submission history per challenge if the event configuration permits. The system shall display submission type (correct/incorrect), the provided value, timestamp, and the submitting participant.

## Rationale

Submission history is essential for organizers to detect cheating, debug flag issues, and understand participant behavior. Participant self-viewing helps them track their own progress and avoid resubmitting the same incorrect answers. Organizers need filtering by type (correct/incorrect), participant, challenge, and full-text search for effective event management. (CTFd provides a full submissions admin interface with similar capabilities.)

## Traceability

- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/admin/` (CTFSubmissionAdmin - Staff maintenance view of all submissions)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/models/` (CTFSubmission model - Records all submission attempts with correctness, flag, timestamp, participant)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/models/event.py` (CTFEvent.submission_history_visible - Event setting for participant self-history)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/migrations/0094_ctfevent_submission_history_visible.py` (Migration adding submission_history_visible)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/services/submission.py` (Submission service - filter_event_submissions, get_participant_submissions, get_challenge_submissions, get_correct_submissions)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/api/organizer/submissions.py` (EventSubmissionSearchView - Organizer view, search, and filter of all event submissions)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/api/participant_views.py` (SubmissionListView and ChallengeSubmissionListView - Participant own history, gated by the event setting)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/ctf/api/projections.py` (participant_submissions and challenge_attempts projections)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/frontend/src/features/ctf/admin/SubmissionsTab.tsx` (Organizer submission log table and filters)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/frontend/src/features/ctf/admin/EventSubmissionsPage.tsx` (Submission log page for organizers and event staff)
- IMPLEMENTS → CODE_FILE `shifter/shifter_platform/frontend/src/features/ctf/ChallengeAttempts.tsx` (Participant attempts on each challenge page)
- IMPLEMENTS → GITHUB_ISSUE `537` (Issue #537 - organizer submission filtering and configurable participant self-view)
- IMPLEMENTS → GITHUB_ISSUE `539` (Issue #539 - automated coverage and Ground Control TESTS trace links for active CTF requirements)
- TESTS → TEST `shifter/shifter_platform/tests/ctf/test_submission_history_api.py` (Organizer log, participant attempts, and history setting API tests)
- TESTS → TEST `shifter/shifter_platform/tests/ctf/test_participant_api.py` (Participant submission history API tests)
- TESTS → TEST `shifter/shifter_platform/frontend/src/features/ctf/admin/SubmissionsTab.test.tsx` (Organizer Submissions tab tests)
- TESTS → TEST `shifter/shifter_platform/frontend/src/features/ctf/ChallengeAttempts.test.tsx` (Participant challenge attempts tests)
