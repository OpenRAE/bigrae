# Communication API and receipt boundaries

Reference for supported communication APIs, channel limits, and receipt behavior.

The `/api/v1/ctf/communications/` controllers translate closed DRF inputs into
`CampaignDraft` and the existing communication services. PostgreSQL remains the
workflow authority; no second outbox, scheduler, or transport layer is added.
See the [API and cutover preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-communication-api-cutover-preflight-2100.md)
and [operator guide](../../features/ctf-communications.md).

The [console design (#2052)](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-communications-console-design-2052.md)
records the preview, reporting, timeline, and console architecture. The #2052
[API](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-api-integration-preflight-2052.md),
[console](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-communications-console-boundaries-2052.md), and
[scheduling](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-multi-event-communications-preflight-2052.md)
preflights record the boundaries.

The [email delivery design (#1525)](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/email-delivery-design-1525.md),
its [preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-email-durable-delivery-preflight-1525.md),
ADR-051-R14, and ADR-071 define the email channel on this same ledger and
worker.

The [participant milestone preflight (CTF-801 / #664)](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-participant-email-preflight-664.md)
records registration admission, durable handoff and the cancellation/readiness
gaps that existing email transport alone does not resolve. It changes no runtime
behavior; cancellation's required fence specialization belongs to #662.

ADR-065-R4 adds organizer recipients to this ledger. The
[organizer-alert design (#528)](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-organizer-alerts-design-528.md)
and its [preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-organizer-alerts-preflight-528.md)
record the architecture and the boundaries.

## Organizer recipients

`ctf.services.notification._organizer` declares four system alerts:
`event_started`, `event_start_refused`, `ranges_not_ready` and `event_ended`.
Each declaration is a system campaign with the internal `event_organizers`
audience and an absolute due time. `schedule_declaration` commits the scheduled
intent and its `RELEASE_COMMUNICATION` task in the caller's transaction.

The
lifecycle service declares start and end alerts under the event lock, in the
transaction that changes the state. The campaign UUID derives from the event,
the alert kind and the schedule occurrence, so a replay returns the first intent.
Organizer alerts skip the shared system authoring rate budget at creation.

Release-time admission backpressure still applies. When a declaration is
refused, `declare_or_retain_lifecycle_alert` records the alert in the claimed
task's `pending_alerts` metadata in the same transaction. The handler calls
`redeclare_pending_alerts` and raises `AlertDeclarationPending` while an alert
remains, so the task retries with its existing backoff.

| Boundary | Organizer behavior |
| --- | --- |
| Audience | `{"kind": "event_organizers", "event_ids": [<one event>], "action": "event.read" \| "event.manage_ranges"}`. Only `create_system_event_campaign` and the `system_milestone` origin accept it. `AudienceKind` and the public serializer do not include it. |
| Candidates | `event_notification_organizers`: the owner principal and live co-organizer principals with an active human account. Candidates are not grants. |
| Release | `prepare_organizer_recipients` checks the pinned action for each candidate with `principals_holding_event_action` before locks. Under the event lock, release keeps only prechecked principals that are still candidates. A policy outage reschedules the release within the grace window. |
| Email | The campaign `notice_kind` is `organizer_alert`. The email adapter renders `ctf/email/notice/organizer_alert` and links to the event's organizer Alerts tab (`ctf:admin_event_alerts`). |
| Snapshot | `recipient_kind="organizer"`, `principal_uuid`, `user_id` and the encrypted email coordinate. No participant identity. Database constraints enforce the shape and one row for each intent, event and principal. |
| Worker | Before the claim lock, `recipient_fence.organizer_policy_stop` rechecks the pinned action with `principals_holding_event_action`. A denial suppresses with `organizer_policy_denied`. An evaluator outage settles the command as retriable with `authority_unavailable`, without I/O. Under the lock, pre-flight suppresses an ineligible principal with `organizer_ineligible`. |
| Removal | Staff revocation, and a change from co-organizer to another role, call `on_organizer_removed`. It cancels unclaimed commands and erases the coordinate. |
| Console | The campaign list excludes organizer campaigns. `authorized_campaign` returns not found for them. |
| Participant inbox | Selects participant rows only. |

The organizer inbox is session-only:
`/api/v1/ctf/events/<event_id>/organizer-alerts/`. It supports list, detail,
`read/` and `dismiss/`. `organizer_inbox` requires a current candidate and
checks each closed alert action with `assert_event_action` on the session
credential. Rows whose pinned action is denied are absent. Organizer alerts
have no acknowledgement. Responses are private and the browser does not store
them.

The scheduler start handler calls `run_automatic_start` in
`ctf.services.event.automation`. It runs `start_event_automatically` and then
`alert_if_ranges_not_ready`. The readiness check uses `get_provision_progress`:
the eligible registered cohort, where `ready` needs a current range assignment.

A refused start raises, so the executor retries with backoff. After the end
time, the automatic start returns `expired` and never activates the event. A spin-up yields
when a different non-spin-up task is due.

The requeued run is a continuation:
it uses the time left before start as its window and skips the repeated
capacity admission. Capacity and provisioning-failure organizer callbacks stay
unavailable.

## Email channel

`adapters/email.py` registers `EmailAdapter` in the closed adapter mapping.
`registered_channels()` returns `email` only when `EMAIL_DELIVERY_AVAILABLE` is
true. That setting is false for console, file, and dummy backends outside
development and test runtimes. Release, preview, cutover, and lifecycle notices
read the same value in the web and worker processes.

The adapter reads only the coordinate of its own snapshot. The campaign
`notice_kind` selects one trusted pair under `ctf/email/notice/`. The kinds are
`announcement`, `reminder`, `cleanup`, `results`, `range_ready`,
`range_failure`, `registration`, `organizer_alert`, and `cancellation`.
Organizer campaigns are always `announcement`. Only lifecycle notices set
another kind.

The pair renders the pinned subject and Markdown source with escaped scalar
values. These values are the participant name and the event name, dates, and
portal URL of the snapshot event. The reminder pair shows the event start in the
participant time zone (`CTFParticipant.time_zone`).

When that value is blank or
not valid, it uses the event time zone, then UTC. The email shows the zone name
and the UTC offset (#582). The URL comes from `SITE_URL`; an unsafe
value is retriable as `site_url_unavailable`.

Organizers cannot override the
templates (#580). The adapter calls `shared.email.attempt_email()` with
the worker transport timeout and the row `idempotency_key`. The key becomes a
stable Message-ID.

A missing snapshot or erased coordinate is terminal. An
unreadable coordinate is retriable within the worker budget.

The worker expires a claim before I/O when its attempt or elapsed ceiling is
spent. On SIGTERM it finishes the attempt in flight and releases the other
unattempted claims. When the last transport command of an occurrence settles,
it refreshes `CommunicationIntent.delivery_state` through
`disposition.refresh_after_settlement()`.
Each cycle reconciles pending occurrences whose commands are all terminal.
`WorkerOutcome` metrics carry `Outcome` and `Channel` dimensions, and each
settlement writes one log line with the attempt, channel, status, and reason.

## Console read projections

`ctf/services/communication/reporting.py` owns the console reads. It writes no
row. `read_admission.py` prepares current native authority over the complete
persisted target set before SQL projection, then rechecks local proof and target
state. Direct service calls require an `AdmissionActor` and a campaign UUID.

| Projection | Source | Bound |
| --- | --- | --- |
| Targets (v1) | `targets.py`: complete OpenFGA list of permitted events, then current `event.manage_communications` on each exact event scope, before offsets | 10,000 permitted events; 100 events per page |
| Targets (v2) | `targets.py`: the same list and admission on one scan window, continued by an encrypted cursor | 10,000 permitted events; 200 candidates and 100 events per request |
| Preview | `recipient_queryset` grouped by event; no row load | Target count |
| Delivery | `DeliveryAttempt` and `RecipientSnapshot` in separate grouped queries, plus the persisted `delivery_state` | 100 occurrences per page |
| Recipients | Snapshots for one occurrence and one event; also needs current `event.manage_participants` | 100 rows per page |
| Activity | Campaign, revision, and intent attribution columns | 100 revisions and 100 intents |

Separate grouped queries keep receipts from being multiplied by channel rows.
The delivery projection adds the latest `release_communication` task status for
a scheduled intent. Preview returns each event's local due time from
`event_timezone`.

Native principal and credential attribution identify the
actual revision, release and cancellation actor. Services never inherit a human
contact identity. Historical migration `0065_communication_attribution` preserves
revision-1 authors; `0077` joins both migration histories, and `0078` adds native
revision and cancellation attribution.

Strict
`shared.audit` stays the investigator record; it has no organizer read surface.

`_reschedule_event_tasks` cancels only the event-derived task types it
recreates. A pending `release_communication` task keeps its authored due time.

## Authorization and serialization

Native credentials carry the authenticated principal, current proof and action
ceiling through the controller and owning service. Current policy checks require
`event.manage_communications` on every target. Recipient detail also requires
`event.manage_participants` on the selected event. SQL owns exact account,
organization and workspace placement. Legacy user, staff and workspace roles
cannot substitute for policy. Provider unavailability remains a bounded 503.

Policy I/O occurs before domain row locks. Local credential and target checks
fence subsequent projection or commit. Event locks follow primary-key order,
ahead of campaign/revision mutations. Revise and cancel reload the campaign
under lock. Per-target strict audit retains principal, credential, operation,
correlation and authority evidence without message content.

`target-options/` exposes explicit `{kind,id}` parents and authorized event
options. The parent filter accepts zero or one of `account`, `organization` and
`workspace`. Parent names come from a narrow Workspaces projection of scopes
already admitted through event authority; this is not directory access.
The incoming workspace-only `targets/` contract remains a projection of the
same discovery helper. Authorization precedes offsets in both surfaces.

Both majors first ask OpenFGA ListObjects for the events that the caller's principal can act on (#3076).
An incomplete list, or one with more than 10,000 events, fails closed with HTTP 503.
The v1 routes then admit all permitted candidates before they page by offset.

The `/api/v2/ctf/communications/` routes of the same names bound the admissions for each request.
SQL narrows candidates to permitted events, by the exact parent, and by the credential ceiling.
Each v2 request then admits at most 200 candidates in `(event_start, id)` order.
`next_cursor` continues the scan, and `null` means that the scan is complete.

A v2 page can contain fewer than `limit` events, or none, before the scan ends.
Its `parents` or `workspaces` name only the parents of the events on that page.
`shared/api/continuation.py` encrypts the cursor, because live admission can
still deny the event at the scan position. An invalid cursor returns HTTP 400.
The console uses the v2 route and merges parents from every loaded page.

Organizer collection queries filter complete-target authority before pagination,
have finite limits and preload target aggregates. Continuation describes only
authorized campaigns; the organizer page can load each subsequent page.
Authorization must cover the complete persisted target set; hiding a deleted
target must not turn a multi-event campaign into a smaller authorization scope.
Body, envelope, reference-list and page limits are independent. Domain validators
reject unhashable discriminators, invalid Unicode and invalid URL parser inputs
with bounded errors. API errors use authored messages through `shared.api.errors`.

## Inbox and socket policy

The [participant inbox boundary note](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-participant-inbox-boundaries-2053.md)
(#2053) records the preflight constraints, including CTF-014's trusted-app,
branding and Django/gettext boundaries. It does not claim multilingual SPA support.
The [participant inbox design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-participant-inbox-design-2053.md)
records the receipt states, views, content checks, security controls and data flow.

`ctf.services.communication.inbox` matches event, immutable participant public
identity and user together. A committed receipt and released intent prove in-app
availability. Inbox reads exclude campaigns past the retention cut-off from
`retention.expired_campaign_ids`, so purge lag does not extend access.

A GET never
creates or changes a receipt. `interact_with_receipt` takes one closed
`ReceiptAction` (`read`, `dismiss`, `acknowledge`). It locks the event, the
participant and the receipt, rechecks live participation, and then sets that
action's first timestamp.

No action changes another timestamp. The pinned
acknowledgement policy governs explicit acknowledgement. Retained inbox access
is distinct from permission to compete or temporary-account lifetime.

`InboxFilter` selects the list view. `inbox` hides a dismissed message only when
its pinned policy has no open obligation. `action_required` lists open
obligations.

`dismissed` lists dismissed messages. The list adds inbox-wide counts
and the deployment link-host allowlist. Every inbox response carries Django's
never-cache headers (`no-store`, `private`).

Validation errors use one generic
`invalid` envelope that does not repeat the input.

Admission parses the body with `markdown-it-py` (CommonMark, tables and
strikethrough). It rejects image tokens, HTML tokens, link targets outside the
policy, GFM `www.` autolinks and rendered output above 131,072 bytes. The link-host
setting rejects `localhost` and IP literals at startup. The participant inbox and
the organizer preview render under the same server-projected allowlist.

The exact `/ws/notifications/` path is admitted for an eligible temporary account
after password change, through the existing origin/session/account stack. The
consumer retains the actual native credential and checks topic policy on
subscription, replay and each delivery. It projects retained payloads
through the current registration.

CTF wake-ups contain references only; legacy
bodies become a refresh hint. Revocation at final send retains the undelivered
receipt. The SPA shell refetches the inbox on a `communication` hint and
refetches CTF reads on a `refresh` hint.

It shows a fixed-text toast for a bare
`position_changed` or `range_ready` hint. It drops other frames.

Each event selects its live notification kinds in `CTFEvent.live_notifications`
(ADR-072). The SPA opens no notification socket when the effective list is
empty. The in-app adapter accepts a command without a wake-up when the event
does not select `messages`; the inbox entry stays available.

Challenge release
and first blood are fixed-text in-app ledger notices from `LIVE_NOTICE` scheduler
tasks. Position changes come from the `RECONCILE_POSITIONS` task. The
[live notifications design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-live-notifications-design-665.md)
records the data flows and controls.

The
communication Markdown profile on the canonical renderer drops media and renders
non-allowlisted links as plain text. An unknown content profile shows no body
and offers no read or acknowledge action.

## Public contract and verification

`CommunicationSchema` builds closed object schemas from the actual serializers
and audience/trigger alternatives from the domain vocabulary. Regenerate with
`manage.py api_contract` and `npm --prefix frontend run gen:api`; generated
artifacts are never edited manually. Participant operations advertise only
session authentication.

Behavior coverage lives in `tests/ctf/test_communication_*`, token tests, and the
real ASGI notification tests. PostgreSQL admission tests cover concurrent release,
cancel, removal and scheduler fences. Redis tests exercise fan-out/replay and a
live temporary participant's body-free replay followed by authority revocation.
ADR, import-linter, Ruff, OpenAPI drift/compatibility and frontend checks remain
mandatory.


## Legacy cutover retirement

Issue #3059 (ADR-065-R7) removed the legacy `CTFNotification` model, its
read and retired-write endpoints, and the PostgreSQL fence triggers. It also
removed the `CommunicationCutover` and `LegacyCommunication` models and the
`cutover_ctf_communications` command. The maintainer confirmed that no live
tenant retained legacy rows or an unactivated cutover. The destructive migration
drops `ctf_legacy_communication`, `ctf_communication_cutover`, and
`ctf_notification` and is irreversible.

Participant lifecycle notices use stable server-derived campaign identities and
remain visibly staged when email is unavailable.

`cancel_event` declares the `cancellation` notice in its transaction, after
event task cancellation and `on_event_cancelled`. `ledger.declare_notice`
commits the campaign, the scheduled intent and its `RELEASE_COMMUNICATION` task
with the cancellation. A refused declaration is logged and does not block
cancellation.

`is_event_cancellation_notice` is the only exception to the
cancelled-event fence in `_assert_release_allowed` and `_fence_reason`
(ADR-065-R6). The exception needs the `system_milestone` origin, the
`cancellation` kind and one target event. `create_system_event_campaign` sets
that kind only for a cancelled event.

The
[cancellation notice design (#662)](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-cancellation-notice-design-662.md)
records the architecture.

`notification.ledger.declare_participant_notice` declares registration,
range-ready and range-failure notices (ADR-065-R5,
[design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-participant-notices-design-664.md)). It commits
the system campaign, the scheduled intent and the `RELEASE_COMMUNICATION` task
in the caller's transaction. It skips the shared system authoring rate budget.
Release-time admission backpressure still applies. A `CTFCommunicationError`
rolls back only the declaration savepoint and is logged with its code.

| Notice | Producer | Occurrence |
| --- | --- | --- |
| `registration` | `participant.accounts.provision_participant_seat`, for a seat with a delivery email | `registered` |
| `range_ready` | `signals.sync_ctf_participant_range_status` for a delivered `ready` status, and `range.status.get_range_status` | Range instance ID |
| `range_failure` | `range.batch` spin-up errors | Range instance ID, or `account` |

A campaign from the older inline path has a `manual` trigger. The declaration
returns it as `existing` and schedules nothing.
For a delivered `ready` status, the receiver locks the affected events in
primary-key order before it writes participant rows.

Provisioning and recovery
use the same event-before-participant order. Organizer alerts use separate native organizer snapshots.
They never create participant audience rows. Password issuance stays volatile in `participant.credentials`; non-secret
login notices never retain passwords, tokens or issuance objects.

The deprecated
credential-resend helper fails at the retired dispatch boundary without changing
the participant's password.
