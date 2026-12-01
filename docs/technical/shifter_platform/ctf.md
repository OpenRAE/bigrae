# BigRAE CTF

Reference for native CTF interfaces, models, and service responsibilities.

Capture-the-flag is a Django app (`ctf`) layered on the platform's range system. It owns event, challenge, and scoring data. It calls existing CMS range services for each participant's dedicated range, without a second provisioning path.

## ADR-066 authorization

`ctf.api.operation_policy` defines the registered action and SQL-owned scope locator for each `/api/v1/ctf/` operation. It also classifies browser routes, management commands, scheduled tasks, and external service effects. The operation catalog and generated schema supply the current inventory.
Historical issue counts do not define supported coverage.

The browser routes serve an SPA shell; privileged data and effects belong to
the API and service boundaries. Public registration and scoreboard projection
retain their explicit publication checks. Scenario discovery retains the CMS
model-access boundary.

`ctf.services.unified_authorization` composes an active human or service
principal, the credential's exact action ceiling, CTF-owned event scope, and
the shared OpenFGA provider. Event creation checks the selected existing
account, organization, or workspace parent. Individual accounts have no
invented organization or workspace; team and enterprise accounts use an
organization or workspace parent.

OpenFGA must show exactly one matching
event parent. The same exact-parent rule covers event-derived ranges. The
SQL authorization inventory includes account- and organization-placed events
in scoped delegation proofs and checks exact event ancestry on direct policy
mutations.

Service participant admission and current-event reads already use the shared check;
the participant row and lifecycle predicates remain separate requirements.
Provider failures deny with a bounded unavailable response.

S8 binds those decisions to the production service and API paths. Legacy user
flags, ownership and staff rows no longer substitute for policy decisions.
The Django admin shows read-only event, challenge, bracket, team, and
scheduled-task records to installation operators. It has no write path.
This describes source behavior, not a live deployment.

Staff assignment, removal and ownership transfer retain a versioned effect
plan in `CTFEventAuthorityTransition`. The plan fixes the event, subjects,
scope, provider binding and semantic effect keys before publication. Workspaces
owns the existing mutation journal and readback. An evaluator outage remains
retryable; an explicit denial remains denied. A current authorized administrator
can settle an exact retained plan after a recipient becomes inactive. New
inactive grants and inactive callers remain denied.

`GET /api/v1/ctf/events/{event_id}/staff-members/` exposes an authorized nullable
`pending_transition` receipt with its UUID, kind, recipient, requested role,
creation time and completed/total effect counts. The browser resumes that
command through the existing staff endpoints. It does not expose raw policy
tuples or credentials. See [identity and lifecycle contracts](identity-lifecycle-contracts.md)
for the DFDs, recovery state and lock order.

## Responsibility

- Model CTF events, challenges, flags, teams, brackets, submissions, hints, and
  notifications.
- Validate flag submissions and compute scores and leaderboards.
- Provision and clean up one range per participant from the event's scenario.
- Serve participant, organizer/admin, and JSON API surfaces.

## URL Surface

`ctf.urls` (`app_name = "ctf"`) mounts browser groups under `/ctf/`.
The separate `ctf.api.urls` module mounts JSON operations under `/api/v1/ctf/`:

| Group | Prefix | Audience |
|-------|--------|----------|
| Public registration | `/ctf/public/events/<event-uuid>/` | Unauthenticated, explicitly published event projection and CSRF-protected request intake |
| Participant | `/ctf/` | Competitors: dedicated login, password change, dashboard, challenges, range, scoreboard, team |
| Organizer/Admin | `/ctf/admin/` | Organizers: events, challenges, participants, teams, brackets, ranges, notifications, analytics, submissions |
| API | `/api/v1/ctf/` | Typed JSON endpoints for CTF operations |

Participant access uses isolated temporary username/password accounts; organizer data and actions require current native event policy. The portal sidebar distinguishes participant-only users so the two
surfaces stay structurally separate (see ADR-013).

## Models

Models live in the `ctf.models` package (split from a single module in PR #856);
`__init__` re-exports every public symbol so `from ctf.models import X` is stable. All
inherit `CTFBaseModel` with a `SoftDeleteManager` (soft delete by default).

| Model | Purpose |
|-------|---------|
| `CTFEvent` | Competition: window, scenario, capacity, team mode, throttles, scoreboard policy, cleanup policy |
| `CTFPublicRegistrationRequest` | Minimal event-scoped name/email intake with pending, approved, or rejected disposition; never participant authority |
| `CTFChallenge` | Scored task: category, points, difficulty, release time, prerequisite, target instance/port, tags/topics |
| `CTFFlag` | Flag truth: one or more flags per challenge. Storage uses normalized plaintext for static flags, patterns for regex, or validator configuration for programmable/HTTP flags. Each retains type, case sensitivity, and validator configuration. |
| `CTFTopic`, `CTFChallengeTag`, `CTFChallengeFile`, `CTFChallengePrerequisite` | Challenge taxonomy, attachments, and unlock graph |
| `CTFBracket`, `CTFTeam`, `CTFParticipant` | Cohorts, teams, and per-user participation |
| `CTFSubmission`, `CTFReceiptConsumption`, `CTFAward` | Flag attempts, durable issuer-scoped signed-receipt replay evidence, and manual point awards |
| `CTFChallengeRating` | Participant difficulty ratings |
| `CTFHint`, `CTFHintUsage` | Optional, point-reducing hints and usage tracking |
| `CTFNotification`, `CTFScheduledTask` | Announcements and scheduled work (legacy aggregate evidence; see Scoped communications) |
| `CTFContentHydrationReceipt` | Digest, object-identity fingerprints, bounded counts, and pristine/drifted state for scenario-managed event content |
| `CommunicationCampaign`, `CommunicationTargetEvent`, `MessageRevision`, `CommunicationIntent`, `RecipientSnapshot`, `DeliveryAttempt`, `RecipientReceipt` | Scoped communications (ADR-051). Campaigns have one explicit parent. Immutable content, normalized releases, server-resolved recipients, transport commands, and read/acknowledgement state. |

`CTFEvent` retains immutable scalar scope ancestry. Native event creation selects an authorized account, organization, or workspace parent. Individual-account events require no artificial workspace. Domain boundaries use scalar identities rather than cross-layer foreign keys. This is the scope a communication campaign is confined to.

Flag material is persisted in `CTFFlag` rows, not on the challenge.
Static values are stored as normalized plaintext.
Regex flags store patterns, and programmable/HTTP flags store validator configuration.
Submission checking uses those records.
Protect flag-reading access and exports as sensitive authoring material. A single plaintext `flag` on challenge create/update
is normalized into one static `CTFFlag`; a challenge with no flag rows is
unverifiable (every submission is rejected).

Receipt-capable validators use an immutable server-derived CTF → CMS → Engine
binding and an installation-owned authenticated verifier profile. Verification
runs outside locks; the exact registration and objective mapping are rechecked
inside the scoring transaction, where a durable issuer-scoped consumption row
enforces one-shot use. The generic platform never interprets scenario proof
claims or receives symmetric signing bytes. Receipt attempts persist only a
fixed redaction marker in submission history; legacy flag types preserve their
existing history behavior. See the
[operator and extension contract](../../dev/ctf-signed-receipt-validators.md).

## Services

Flag submission requires a live team in the participant's event when `team_mode` is enabled.
The service checks membership before flag verification and again against the locked participant before recording the submission.
Rejection creates no submission or score change.
The optional `require_team` check preserves team creation, joining, and other actions.

Every CTF import is at module level, and CTF has no runtime import cycle (ADR-001-R6).
The `ctf.services`, `ctf.models`, and `ctf.validators` facades serve callers outside those packages.
A module inside a package imports the module that defines a name.
The `ctf.services.<package>` sub-packages re-export nothing, so an import of one module does not load its whole package.
`config.apps.PortalConfig.ready()` calls `ctf.services.startup.register_ctf_runtime()`.
That function connects the CTF signal receivers and binds the CTF ports after Django loads the models.

Business logic lives under `ctf.services` (views stay thin):

- `event`, `challenge`, `flag`, `bracket`, `hint`, `award`, `attachment`,
  `notification`: entity operations.
- `participant/`: `lifecycle`, `bulk_import`, `queries`.
- `scoring/`: materialized-leaderboard hot path with an authoritative recompute
  fallback (`get_scoreboard`, `calculate_score`, ranks, stats, timeline, and the
  `recompute_*` maintenance helpers).
- `authorization`, `audit`: access checks and audit trail.
- `public_registration`: closed public projection, event-locked pending intake,
  participant-capability review/disposition, and bounded PII retention.
- `communication/`: the scoped-communications domain (see below): `audience`,
  `campaigns`, `release`, `lifecycle`, `retention`.

### Scenario content hydration

`ctf.services.content_resolution` resolves a deployment-owned scenario
reference through the provider-neutral `shared.cloud.ObjectStorage` protocol.
It performs a bounded head/download with an ETag, generation, or version
precondition, verifies the declared SHA-256 digest before parsing, and removes
temporary bytes in `finally`. Provider errors, object coordinates, validator
configuration, and bundle bodies do not cross the public error boundary.

`ctf.content_bundle` is a closed, data-only
`shifter-ctf-content/v1` contract. It validates resource bounds, challenge
identities and orders, native flag policy, prerequisite references, and the
complete DAG before a database transaction begins. It supports native static,
regex, and HTTPS HTTP validators; it does not execute package code or enable
programmable validators.

Event creation composes the resolver with
`ctf.services.hydrate_event_ctf_content`. The service locks the event and checks ownership and state. Native challenge/hint/prerequisite services write the graph. One receipt and strict audit commit with those writes in one atomic transaction. An exact pristine replay is a no-op. Foreign rows, changed source
evidence, shape mismatch, or a drifted receipt fail closed.

All native organizer mutation paths mark an existing receipt drifted inside
their transaction. Both manual and scheduled activation require a pristine
receipt whose scenario and digest match current deployment configuration.
Scenarios without a configured content reference retain existing behavior.

The deployment reference catalog is the separate closed contract
`shifter-ctf-content-references/v1`, parsed at startup from private deployment
configuration. This feature does not reuse the RAES package catalog or persist
bundle bodies in scenario/event JSON. See the
[operator runbook](../../dev/ctf-scenario-content.md) for publication, provider
IAM, runtime settings, rotation, and failure recovery.

### Range Provisioning

`ctf.services.range` provisions a range per participant from `event.scenario_id` via
CMS range services, the same path Mission Control uses to launch a range.

- `provision.py`: `provision_participant_range(participant_id, *, actor)` checks
  the current credential, then locks the event and participant to reserve one
  immutable launch. Provider work follows that commit. Retry resumes the same
  request rather than creating another generation.
- `batch.py`: throttled event-wide provisioning, pacing participant spin-ups.
- `lifecycle.py`, `status.py`, `tasks.py`: teardown, status reads, and task wiring.
- `vpn.py`: resolves the current participant's generation-bound OpenVPN profile
  through the CTF → CMS → Engine service boundary. The participant API exposes it through `POST /api/v1/ctf/range/vpn-profile/`. Delivery requires current event participation and the exact assigned range. Sessions require CSRF; delivery also applies rate limits, no-store headers, and audit.
- `recovery.py`: `recover_participant_range(participant_id, *, strategy,
  operator, spare_range_instance_id=None)` recovers a destroyed participant range
  (organizer-only). `rebuild` provisions a fresh range through CMS. `reassign_spare` consumes an available `CTFSpareRange` from the participant's event pool. It transfers ownership to the participant principal through CMS and Engine services. A `CTFRangeRecovery` row retains intent keyed on participant, old range, and strategy. Recovery resumes from the recorded replacement ID and live old-range status. Retries do not duplicate the replacement or audit row. The old range is always destroyed; there
  is no disposition/forensics-retention choice. Recovery writes one shared audit
  row.
- `spares.py`: `provision_event_spares(event_id, target_count, *, operator=None)` tops up
  an event's prewarmed spare-range pool (`CTFEvent.spare_range_count`), each spare owned by
  the event owner's principal in the event's account scope until consumed.
  `get_event_spare_summary(event_id)` reports pool counts for the admin surface;
  `cleanup_event_spares(event_id)` tears down unconsumed spares and their managed users at
  event teardown. A spare's status reaches `ready`/`failed` via the existing
  `cms.services.range_status_changed` projection (`ctf.signals.sync_ctf_spare_range_status`).

Long waits are broken into heartbeat-touching chunks so the scheduler's liveness file
does not go stale and provisioning stays responsive to shutdown.

### Participant OpenVPN access

The CTF bridge derives a closed OpenVPN capability from the event cleanup deadline and the single participant-access Kali member. Legacy inputs without access declarations use the unique hydrated Kali member. Engine persists it beside the
range; Mission Control ranges and topology without that capability do not create
a VPN edge.

Provisioning admits the deployment's shared OpenVPN pool (#2480) to that member only when the capability is present. The participant profile stays in the provider secret store. The pool asks the portal before it admits
a client and then allows only the member's address and declared ports.

Django persists only a closed, non-secret binding containing the generation, owner,
target, endpoint, profile version, and secret reference. Profile bytes are resolved
and validated in memory only after CTF provenance, participant ownership, range
status, request generation, and target membership checks pass.

For VPN access, the participant range-status projection exposes only
`vpn_profile_available`; it does not expose provider, endpoint, target, or secret
metadata. The projection also exposes `scenario_name`, the catalog name of the
range's scenario. Access to the range authorizes the name and grants no other access. Paused and non-ready ranges cannot deliver a profile. Destroy removes the
provider material.

Ownership transfer is rejected while a participant VPN binding exists. Clearing a database reference cannot revoke a downloaded credential. Recovery must destroy that generation and provision a new one for the replacement owner before readiness.

Certificates remain valid through the trusted teardown deadline, subject to a
397-day maximum capability window that fails before cloud mutation. Each participant holds one live session per range. A newer connection replaces the old one.

Destroy, pause, or the deadline disconnects it within one pool heartbeat. On GCE only the provisioner reads the CA, the pool identity reads only
its server identity, and the shared range-host identity cannot read VPN secrets.
See [the provider-neutral range substrate](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/provider-neutral-range-substrate.md)
for the ADR-039 contract and [the issue 1695 architecture preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/_deprecated/architecture/ctf-openvpn-participant-access-preflight-1695.md)
for the threat model and containment decisions.

### Scoped communications (ADR-051)

`ctf.services.communication` owns the durable domain for scoped communications,
detailed in the [communications preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/_deprecated/architecture/ctf-communications-raes-inject-preflight-2047.md).
The [communication reference](ctf-communications.md) describes delivered HTTP, worker, email, inbox, and browser behavior.
A planned feature is supported only when its owning service and contract admit it.

- A campaign retains one explicit parent scope and may target multiple events with matching scope. Current author policy must permit each event. Native account and organization placement no longer requires an artificial workspace. `create_campaign` is the confinement gate:
  it checks native `event.manage_communications` policy for every target and exact parent placement.
  SQL membership and legacy staff facts cannot grant campaign authority.
  A missing or unauthorized target returns one opaque denial.
- Message content is validated at authoring time against the versioned
  `ctf-communication-markdown/v1` profile in `ctf.communication_contracts`
  (bounded subject and body, no raw HTML, no executable URL schemes, and an
  `https` link-host allowlist). Editing content creates a new immutable
  `MessageRevision`; a persisted revision is frozen.
- `resolve_recipients` is the single closed audience resolver over the
  `AudienceKind` selector (one participant, a set, teams, one event, or an
  explicit multi-event union). It reaches event-scoped `CTFParticipant` rows
  through the shared `viewing_participant_q` predicate and stores public UUIDs
  only, never an email address or ORM predicate.
- `release_campaign` resolves the audience and, in one transaction, writes the
  immutable `CommunicationIntent`, deterministic per-recipient `RecipientSnapshot`
  rows and `RecipientReceipt` state, the initial per-transport `DeliveryAttempt`
  commands, and a strict `shared.audit` `COMMUNICATION` event. Release is
  idempotent on the intent identity, and per-recipient uniqueness means a retry
  can never grow the audience. A recipient's delivery coordinate is stored with
  `shared.field_encryption`, never as authority.
- Lifecycle transitions (`cancel_campaign`, `on_participant_removed`, `on_event_cancelled`, `on_range_replaced`) stop unclaimed delivery commands and fence scheduled work. Accepted sends cannot be recalled. Immutable snapshot identity remains as bounded evidence after its coordinate is erased. `purge_expired_communications` (management command
  `prune_ctf_communications`) physically deletes content and coordinates after
  `CTF_COMMUNICATION_RETENTION_DAYS`, rather than leaving a restorable soft-deleted
  row.

ADR-065 retires legacy notification writes. Historical `CTFNotification` reads
remain available; retired write routes return bounded 410 responses. The scoped
communication ledger owns new participant notices. The shared
`WebSocketNotification` transport and topic projection are separate from the
retired email writer. Legacy organizer email is retired.
The native organizer-alert ledger is described in the [communication reference](ctf-communications.md#organizer-recipients).

### Notification and restricted scoreboard authority

Notification recipient lists contain candidate human users derived from current
owner and staff principals. Membership and role facts do not authorize delivery.
The notification socket binds the current credential and retains its ceiling
through topic subscription, replay and each delivery. The owning CTF topic
checks current event-read policy or eligible participation; temporary credentials
remain confined to their exact event and lifecycle. Service principals do not
map to a responsible user's browser notifications.

The participants-only scoreboard uses current native event-read authority or
eligible participant read access. Registered viewing participants may retain
read access after disqualification where the existing viewing rules permit it;
banned, deleted and unregistered rows do not qualify. Ordinary participant
credentials also require current participation policy. Public publication and
hidden scoreboards keep their separate publication rules.

### Individual and team scoreboards

The public scoreboard read accepts an optional `kind` selector: `individual` or `team`.
Without `kind`, a team event returns team rows and a solo event returns individual rows.
`kind=team` on a solo event returns 400 `scoreboard_kind_unavailable`.
An unknown or repeated value returns 400 `invalid_scoreboard_kind`.
Publication, freeze, and bracket rules apply to both boards.

A team event shows the **Individual scoreboard** and **Team scoreboard** sidebar entries.
See the [design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-dual-scoreboards-2968.md).

### Participant challenge list

The SPA participant challenge list filters, sorts, and groups the rows from `GET /api/v1/ctf/me/challenges/` in the browser.
The URL query parameters `view`, `sort`, `layout`, `tag`, and `topic` hold the list state.
The `layout` parameter shows each group as cards, a list, or a table; it does not change the rows or their order.
Unknown `view`, `sort`, and `layout` values give the defaults; unknown labels are ignored.
The list API keeps its release, visibility, and prerequisite rules.

In team mode, the list and detail responses give `team_solved_by`: the display name of the current team member with the earliest correct submission.
The field is optional, and its value is `null` when the team has not solved the challenge.
Team membership and profile changes refresh the list and each challenge page, because they can change `team_solved` and `team_solved_by`.

The challenge page **Previous** and **Next** buttons use the same rows and query parameters.
They open the adjacent challenge in the shown list order and keep the query parameters.
When the current challenge is not in the list response, both buttons are disabled.
See the
[list design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-challenge-list-views-2998.md),
the
[layout design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-challenge-list-layout-3012.md),
and the
[navigation design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-challenge-navigation-2999.md).

### Challenge statistics visibility

The event field `participant_challenge_stats_visible` controls whether participants see per-challenge statistics (CTF-407).
The default is off, so existing behavior is unchanged.
The organizer challenge detail always includes the statistics; the participant challenge detail includes them only when the event enables them, and returns `statistics: null` otherwise.
Both detail responses share one `ChallengeStatisticsSerializer` and one scoring read, `get_challenge_statistics`.

The scoring read excludes disqualified solvers from the solve count and the first-blood holder (CTF-609) and keeps the full event roster as the solve-rate denominator.
The participant challenge page polls on the 15-second interval, so an open page reflects a setting change and new solves within the 30-second bound.
See the [design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-challenge-statistics-522.md).

### Participant scoreboard controls

The SPA participant scoreboards filter by name and sort the rows from the scoreboard API in the browser.
The filter and the sort apply to the rows of the selected bracket. The API does not change.
The rank column shows the server rank. A row without a rank shows a dash.

The control state is component state.
It stays during the refresh and resets for a new event or board kind.
See the
[design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-leaderboard-controls-3001.md).

### Participant correct flags

`GET /api/v1/ctf/submissions/` returns the participant's own submission history.
`submitted_flag` holds the stored submitted value of a correct row on a live challenge, and `null` for other rows.
The view admits the participant with `viewing_participant_for_credential` and sends no-cache headers.
A signed receipt keeps its stored redaction marker.

The SPA **Account** page shows each row that has a value, with a link to its challenge.
The page query fetches again when the tab gets focus.
The page shows no values until that read completes, also when the browser is offline.
See the
[design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-correct-flags-3002.md).

### Submission history

`CTFEvent.submission_history_visible` controls participant history. It is `true` by default.
When it is `false`, `GET /api/v1/ctf/submissions/` and the challenge attempts read return no rows and a zero total.
The organizer log does not change.

`GET /api/v1/ctf/challenges/<challenge_id>/submissions/` returns the participant's own attempts on one challenge.
Each row carries the stored submitted value, correct or not.
The `page` query parameter selects a page of 100 rows, newest first; `next_page` gives the next page.
`history_visible` is the setting of the challenge's event, which can differ from the active event.
The view admits the participant for the challenge event with `viewing_participant_for_credential`.
It applies `assert_challenge_readable_for_participant` and sends no-cache headers.

`POST /api/v1/ctf/events/<event_id>/submissions/search/` is the organizer submission log.
It is a read-only POST, so search text stays out of URLs and access logs.
The view requires `EventCapability.SUBMISSIONS`: the owner, a co-organizer, or a judge.
The body filters by `result`, `participant`, `challenge`, `submitted_after`, and `submitted_before`.
`search` matches the participant name, the challenge name, or the submitted value.

`page_size` is 200 or less.
`ctf.services.submission.filter_event_submissions` limits every row to the event before it filters.
Rows carry the stored value but not the participant email, the source IP address, or an authored flag.

The SPA Monitoring page has a **Submissions** tab.
`/ctf/admin/events/<event_id>/submissions/` shows the same log to any signed-in user, and the API decides access.
Thus a judge without the organizer role can use it.
The challenge page has a **Your attempts** section.

`CTFEvent.submission_history_visible` is optional in the v1 event responses; an omitted value means on.
The CTF scope permission publishes each view's token scope in OpenAPI as `x-required-scopes`.
A view that admits either of two scopes publishes them as `x-accepted-scopes`.
See the
[design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-submission-history-537.md).

### Scoreboard refresh

The SPA participant and organizer scoreboard hooks poll their API read every
15 seconds (`SCOREBOARD_POLL_MS` in `frontend/src/api/ctf.ts`). They also
refetch on window focus and on network reconnect. Thus a scoring event shows
within 30 seconds (CTF-401). A frozen participant board withholds later solves
by design. The ADR-072 `position_changed` hint is optional and only accelerates
the refresh. See the
[design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-scoreboard-refresh-576.md).

### Scoreboard graphs

The public and organizer scoreboard responses include `progression`.
It holds a score-over-time series for the first `PROGRESSION_LIMIT` (8) rows of the returned board.
`get_score_progression` in `ctf/services/scoring/_progression.py` builds it.
It uses the board's freeze cutoff, bracket filter, ranking eligibility, and team challenge deduplication.

Each point holds only a time and a cumulative score (ADR-028-R3).
A hidden public board returns `null`.
The SPA draws the series as an SVG step graph above each scoreboard table.
See the
[design note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-leaderboard-graphs-3004.md).

## Scheduled Work

Two management commands operate the event runtime:

- `run_ctf_scheduler`: long-running scheduler that drives batch range provisioning,
  cleanup, reminders, scheduled tasks, participant-account anonymization, and bounded
  public-registration-request deletion, writing a liveness heartbeat.
- `ctf_recompute_leaderboard`: recomputes materialized leaderboard columns
  authoritatively when reconciliation is needed.

## Boundaries

- Public registration is a server-rendered, exact route ahead of the authenticated
  SPA catch-all. Visibility requires an explicit per-event flag, a live workspace
  scope, and `registration` status. The service allowlists event metadata and uses
  `effective_registration_deadline`; the page does not project arbitrary event pages
  or organizer/participant state.
- Anonymous POSTs use Django form validation, CSRF, body/field bounds, and shared source/event/fleet rate budgets. They apply generic duplicate success, fixed public errors, no-store/no-referrer/noindex controls, and an event-row lock. Intake has
  no account, invitation, seat, range, webhook, or mail side effect.
- Organizer listing and disposition use the existing `participants` event
  capability and exact event API scopes. Approval delegates to
  `ctf.services.participant.lifecycle.add_participant`; it does not duplicate
  capacity, account, or provisioning policy. Publication and disposition audits
  contain identifiers and closed state only, never submitted PII.
- CTF reaches the range system through CMS/engine **service calls**, consistent with
  ADR-001 (cross-layer access goes through service boundaries). `ctf` is one of the
  recognized layers in the import policy.
- Per-function complexity stays under the Ruff C901 gate (ADR-012); existing
  high-complexity CTF functions carry tracked exemptions.

## See Also

- [CTF](../../features/ctf.md): participant guide.
- [CTF Organizer Guide](../../features/ctf-organizer-guide.md): running an event.
- [Native CTF scenario content](../../dev/ctf-scenario-content.md): private
  publication and deployment binding.
