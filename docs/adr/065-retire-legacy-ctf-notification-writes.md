# ADR-065: Retire legacy CTF notification writes

Status: accepted, 2026-09-19. Decision owner: @Brad-Edwards. Issue: #2100.

The maintainer explicitly chose retirement of legacy notification writes and the
new scoped communication routes. This is the separately accepted ADR-040
exception for the complete legacy write capability. Historical reads remain
available. No compatibility write may keep broad event-scope dispatch or return
`sent` for ledger acceptance. Retired HTTP operations return a bounded 410;
their exact paths/methods are recorded in `openapi/v1.retirements.json`.

Cutover requires maintenance downtime. Stop and drain all old web, scheduler,
and asynchronous email processes before recording the fence. A database lock
cannot recall external mail or prove that an old process has exited. The
maintenance command refuses unresolved `SENDING` notifications and `RUNNING`
jobs. PostgreSQL triggers enforce the durable fence against old notification
inserts/updates and every scheduler claim. New claim transactions identify the
ledger writer version and require activated cutover; old binaries cannot claim
lifecycle or provisioning tasks that could invoke legacy notification callbacks.
The version is transaction-local and cannot authorize a later connection user. Never roll
back to an old sending binary or reverse the fence migration: restore or repair
forward with the same writer ownership.

Conversion uses bounded transactions and a stable old-row mapping. Invalid
content, missing authority/scope, ambiguous task ownership, unsupported targeting,
and orphaned work block activation with bounded diagnostics. Historical counters
stay on the legacy aggregate; no successful recipients or read/ack receipts are
inferred. Pending email declarations retain their channel and due time but no
runnable delivery work while #1525 is unavailable. Explicit dependency recovery
uses the same mapped campaign and occurrence key. No silent substitution of
in-app delivery is permitted.

Non-secret participant notices use the ledger. Password issuance remains
volatile at its existing credential owner. Organizer-only legacy email alerts
are unavailable until a supported recipient/transport contract exists; the
participant ledger must not gain invented organizer participants or disclose
organizer-only material to participants.

Revision R4, 2026-10-30, issue #528. The maintainer chose the organizer
recipient contract. The existing ledger gains an explicit organizer recipient
kind with principal identity and recipient-kind database constraints. The event
owner and live co-organizers are delivery candidates, not authority. Release,
the delivery worker and the organizer inbox recheck the candidate set and
current native policy. Organizer alerts use the in-app organizer inbox, and
email when the deployment has email delivery. Organizer rows never enter the
participant inbox, the communications console or campaign reports. Only the
system origin can select organizer recipients. The
[design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-organizer-alerts-design-528.md) and the
[preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-organizer-alerts-preflight-528.md) give the
details. ADR-071 provides the email transport.

Revision R5, 2026-10-31, issue #664. The maintainer chose these rules for
participant lifecycle notices. Registration, range-ready and range-failure
notices are durable declarations in the transaction that causes them. Each
declaration is one system campaign for one participant occurrence, with a
stable identity. Every seat-creation path declares a registration confirmation
for a seat with a delivery email. These declarations skip the shared system
authoring rate budget, as organizer alerts do. Seat creation and range status
bound their number. Release-time admission backpressure still applies. The
[design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-participant-notices-design-664.md) gives the details.

Revision R6, 2026-10-31, issue #662. The maintainer chose a durable
cancellation notice on this ledger. The cancel transaction declares one
`cancellation` notice for the event, after task cancellation and the
communication fence. A scheduled release task releases it and retries on
backpressure. This notice is the only exception to the ADR-051-R6
cancelled-event release and delivery fence. The exception needs the
`system_milestone` origin, the immutable `cancellation` kind and exactly one
cancelled target event. Only the system campaign factory can set that kind, and
only for a cancelled event. Campaign and intent cancellation, recipient
revocation, tenancy and retention still apply. A notice failure does not block
cancellation or range cleanup. The
[design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-cancellation-notice-design-662.md) and the
[preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/ctf-event-cancellation-preflight-706.md) give the
details.

The API compatibility checker supports exact absent write-method retirements so
retaining GET on the same URL does not exempt it from compatibility checking.
Reintroducing any retired method fails the checker. All unrelated differences
remain subject to the pinned compatibility oracle.

Revision R7, 2026-12-12, issue #3059. The maintainer confirmed that no live tenant
holds legacy `CTFNotification` rows or an unactivated communication cutover, and
approved removing the legacy announcements panel from the participant event home
page in favor of the participant inbox. The legacy `CTFNotification` model and
table, the PostgreSQL fence triggers and function, the cutover models, service,
and command, the retired write stubs, the legacy read endpoints
(`/api/v1/ctf/events/{event_id}/notifications/` and
`/api/v1/ctf/me/announcements/`), and the legacy SPA hooks and tables are
retired and removed. Both retired paths are recorded as whole-path retirements
in `openapi/v1.retirements.json`. `CTFWebhook`, `CTFScheduledTask`, live
`ctf/services/notification/` ledger/realtime/reminder helpers, and
`WebSocketNotification` remain active.

## Summary

The maintainer explicitly accepted retirement of the complete legacy CTF
notification write capability on 2026-09-19 for #2100. Legacy notification
creation, dispatch, schedule cancellation and bulk invitation writes return
bounded 410 responses. New authoring uses exact communication scopes and ledger
acceptance semantics. Historical notification reads remain legacy aggregate
evidence. This is the separately accepted ADR-040 retirement exception, not a
parallel-major migration.

## Scope

`shifter_platform`

## Rules

### ADR-065-R1

All legacy HTTP, HTML, service and scheduler notification writers MUST be
fenced. The exact retired write methods are enumerated in
openapi/v1.retirements.json; the compatibility projection MUST retain checks for
every non-retired method and reject reintroduced retired writes. No broad event
scope dispatch compatibility remains.

### ADR-065-R2

Cutover MUST occur in maintenance mode after all old web, scheduler and
email-dispatch processes are stopped and drained. RUNNING/SENDING ambiguity
blocks fencing. PostgreSQL fences prevent legacy notification writes and task
claims after the maintenance marker. Conversion is bounded, restart-safe and
atomic with task cancellation, preserving historical aggregate evidence without
invented recipient outcomes. Unsupported/orphaned work requires explicit
reconciliation. Never roll back to an old sender; forward recovery retains the
fence.

### ADR-065-R3

Email availability follows ADR-071 and the #1525 transport contract. Migrated
declarations preserve the email channel, scope, author and due time without
runnable delivery work while unavailable. Credential passwords/tokens and
volatile issuance objects never enter retained content. Lifecycle notifications
use scoped ledger declarations. The CTF-706 cancellation notice follows
ADR-065-R6. Organizer-only alerts follow ADR-065-R4.

### ADR-065-R4

Organizer alerts use an explicit organizer recipient kind in the existing
ledger: principal identity, recipient-kind constraints, the event owner and live
co-organizers as candidates only, and current native policy at release, delivery
and inbox read. Channels are the organizer in-app inbox and email when
available. Organizer rows never reach the participant inbox, the communications
console or campaign reports. Only the system origin can select organizer
recipients.

### ADR-065-R5

Participant registration, range-ready and range-failure notices are durable
ledger declarations in the transaction that causes them: one system campaign for
one participant occurrence, with a stable identity, and a scheduled intent with
its release task. Every seat-creation path declares a registration confirmation
for a seat with a delivery email. These declarations skip the shared system
authoring rate budget; release-time admission backpressure still applies. A
communication refusal never fails the causing change.

### ADR-065-R6

The CTF-706 participant cancellation notice is a durable ledger declaration made
in the cancel transaction, after event task cancellation and the communication
fence, and released by a scheduled RELEASE_COMMUNICATION task with backpressure
retry. It is the only exception to the ADR-051-R6 cancelled-event release and
delivery fence. The exception requires the system_milestone origin, the
immutable cancellation notice kind and exactly one cancelled target event; only
the system campaign factory sets that kind, and only for a cancelled event.
Campaign and intent cancellation, recipient revocation, tenancy and retention
still apply. A notice failure never blocks cancellation or range cleanup, and
transport failure never becomes successful delivery.

### ADR-065-R7

Issue #3059 retires the remaining legacy CTFNotification model and tables,
PostgreSQL fence triggers and function, cutover models/service/command, retired
write stubs, legacy read endpoints (/api/v1/ctf/events/{event_id}/notifications/
and /api/v1/ctf/me/announcements/), and legacy SPA hooks/views after maintainer
confirmation that no live tenant retained legacy rows or an unactivated cutover.
Both retired paths are recorded as whole-path retirements in
openapi/v1.retirements.json. CTFWebhook, CTFScheduledTask, live
ctf/services/notification/ helpers, and WebSocketNotification remain active.

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/2100`
- `docs/adr/065-retire-legacy-ctf-notification-writes.md`
- `docs/architecture/ctf-organizer-alerts-preflight-528.md`
- `docs/architecture/ctf-organizer-alerts-design-528.md`
- `docs/design/ctf-event-cancellation-preflight-706.md`
- `docs/architecture/ctf-cancellation-notice-design-662.md`
- `docs/architecture/ctf-participant-notices-design-664.md`
- `docs/architecture/ctf-communication-migration-decision-2100.md`
- `shifter/shifter_platform/tests/ctf/test_communication_cutover.py`
- `shifter/shifter_platform/tests/shared/test_api_operation_retirement.py`
