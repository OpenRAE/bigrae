# ADR-028: CTF participant solve history is semi-private (participant and organizer only)

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

The individual scoreboard (CTF-401) exposes aggregate ranking data -- rank,
display name, total score, solve count, and last-solve time -- publicly to all
participants. A participant's per-challenge solve history is semi-private: it is
visible only to that participant and to the event organizer, unless the
participant explicitly chooses to share it. This clarifies and supersedes the
literal reading of CTF-401's "Participants shall be able to click a row to see
that participant's solve history" clause, which would expose every participant's
per-challenge history to all participants. Rationale: aggregate standing is
inherently public on a scoreboard, but which specific challenges a participant
solved reveals skill areas and progress and enables targeting or collusion
inference -- it is nobody's business except the participant and the organizer.
Concretely, scoreboard rows link to the solve-history drill-down only for the
viewer's own row; the ctf:participant_solve_history view authorizes
own-participant-or-event-organizer. Solve-history projections are
correct-solves-only and exclude incorrect-attempt details and attempt source IP
addresses. Amendment for issue #3002: the unfiltered Account history response
may disclose only the viewer's own correct stored submission value with its
challenge identity. Issue #537 adds the separate event and personal challenge
attempt reviews defined by ADR-028-R4. This does not authorize authored flag
values, teammates' values, receipt credentials, or flag values in scoreboard or
organizer drill-down projections. Signed receipts retain their existing stored
redaction marker. Ranking and CTF-406 tie-breaking stay in ctf.services.scoring;
presentation never re-ranks. Governing requirement: CTF-1404 (Solve History
Visibility). Amendment (#3004): the published scoreboard also exposes a score
progression for its leading rows. Each point is a time and a cumulative score.
Score timing is public aggregate standing, even though a score step can imply a
challenge by its point value. The progression never names a challenge or an
award reason, and it follows the same publication, freeze, bracket, and
eligibility rules as the rankings.

## Rules

### ADR-028-R1

Participant per-challenge solve history must be gated to the participant
themselves or the event organizer. Scoreboard row drill-down links must render
only for the viewer's own row; other rows stay display-only. Do not widen
ctf:participant_solve_history to any-participant access to match CTF-401's
literal wording -- CTF-1404 governs the semi-private posture.

### ADR-028-R2

Solve-history projections must be correct-solves-only and exclude
incorrect-attempt details and attempt source IP addresses. Issue #3002 permits
the unfiltered Account history projection to disclose only the authenticated
viewer's own correct CTFSubmission.submitted_flag value with its challenge
identity, preserving signed-receipt redaction. Reuse
ctf.services.submission.get_participant_submissions with exact participant/event
scope and is_correct=True for that value projection; do not enumerate CTFFlag
answers or teammates' submissions. Scoreboard and organizer drill-down
projections remain free of submitted flag values. Existing attempt-history
metadata and its published envelope are a separate contract; do not silently
filter or replace them.

### ADR-028-R3

A published score progression must contain only times and cumulative scores for
at most `ctf.services.scoring.PROGRESSION_LIMIT` leading rows. It must not name a
challenge or an award reason. It must use the same publication gate, freeze
cutoff, bracket filter, and ranking eligibility as the rankings it accompanies.
Build it only through ctf.services.scoring.get_score_progression.

### ADR-028-R4

CTF-1305 permits an event-scoped attempt review for principals with
event.manage_submissions on that event. It may show correct and incorrect stored
submissions with participant and challenge identity and submission time. The
event's personal-history setting gates both Account history and challenge
attempt history. On participant surfaces, disclosure of incorrect stored values
is limited to the admitted participant's own attempts on the selected
non-deleted challenge. All attempt projections preserve signed-receipt redaction
and exclude authored answers, receipt evidence and source IP. Scoreboard, score
timeline and team attribution keep their existing disclosure rules.

## Enforcement

- agent-policy
- ci

## Evidence

- [CTF Scoreboard Contract Preflight (#521 / CTF-406)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-scoreboard-contract-preflight-521.md)
- `docs/design/ctf-correct-submissions-preflight-3002.md`
- `docs/design/ctf-submission-history-preflight-539.md`
- `docs/design/ctf-submission-history-537.md`
- `shifter/shifter_platform/ctf/api/participant_views.py`
- `shifter/shifter_platform/ctf/api/organizer/submissions.py`
- `shifter/shifter_platform/ctf/services/submission.py`
- `shifter/shifter_platform/frontend/src/features/ctf/ScoreboardPage.tsx`
- `shifter/shifter_platform/tests/ctf/test_participant_api.py`
- `shifter/shifter_platform/tests/ctf/test_submission_history_api.py`
- `shifter/shifter_platform/ctf/services/scoring/_progression.py`
- `shifter/shifter_platform/tests/ctf/test_score_progression.py`
