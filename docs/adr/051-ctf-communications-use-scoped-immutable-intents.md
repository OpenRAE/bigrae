# ADR-051: CTF communications use scoped immutable intents and exact RAES inject realization

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

CTF owns one normalized communications domain for manual, static, timed,
dynamic, RAES-runtime, and generation-bound range triggers. A draft campaign
selects one immutable workspace scope, explicit event targets, a closed audience
and trigger profile, an immutable locale-aware safe-content revision, channel
policy, and acknowledgement policy; each occurrence becomes an immutable
communication intent with server-resolved recipient snapshots and durable
per-channel delivery state. The event-workspace portion becomes operative only
after #2048's activation migration has backfilled every existing event, failed
on unresolved mappings, made the scalar binding required, and routed supported
new-event creation through workspaces.services; until then events remain
deployment-global records under their existing event-native authorization. After
activation, every CTF event has one immutable scalar workspace_id so every event
in a cross-event campaign can be proved to share one tenant, while CTF teams and
participants remain event-native membership and workspace membership grants no
CTF authority. Interactive release requires both workspaces.services
authorization and the existing per-event notification capability for every
target; the only platform-root override is an explicitly audited Django
superuser, and one campaign still cannot span workspaces. Only shared.raes
interprets the released RAES Inject/Event/Script/Story/ParticipantInjectDelivery
contracts; CTF persists a realization projection and never a competing portable
schema. Disclosure, external direction, and intervention remain distinct, and an
intervention without an exact generation-fenced participant-control mapping
fails before persistence, delivery, or effect. Rich content uses a bounded
Markdown profile with raw HTML, executable behavior, remote media, and
non-allowlisted links prohibited. PostgreSQL is workflow truth; the CTF
scheduler provides timing, a CTF-owned durable command/attempt worker provides
at-least-once delivery, shared.email and shared.notifications remain transports,
WebSocket writes are not reads, explicit acknowledgement is
participant-authenticated state, and shared.audit is evidence rather than queue
state. Participant-controlled range assets are treated as compromised and may
name only an allowlisted declaration/occurrence under exact workload,
deployment, range generation, event, workspace, scenario, and package bindings;
they can never choose content, recipients, scope, links, channels, schedules, or
control actions. CTF-014 constrains this design to the existing Django-app
extension, event-branding, and gettext/i18n incumbents; communication profiles
and adapters are closed application policy, not a new plugin, theming, or
translation surface.

## Rules

### ADR-051-R1

CTF owns communication campaign, immutable message revision, audience/trigger
policy, normalized intent, recipient snapshot, delivery attempt, and participant
read/acknowledgement state. shared.email, shared.notifications, shared.audit,
workspaces.services, shared.raes, and CTFScheduledTask retain their existing
transport/cross-cutting/timing ownership and must not become duplicate
communication workflow stores. The architecture layer allowlist admits only the
documented CTF-to-workspaces.services public-service edge; it never admits CTF
imports of workspaces models.

### ADR-051-R2

The event-workspace binding is not current merely because this ADR is accepted.
It becomes operative only when #2048's migration graph deterministically
backfills every existing event to its creator's personal workspace, fails on an
unresolved mapping, makes workspace_id required, and supported new-event
creation always resolves it through workspaces.services. After that activation
point every CTF event is bound immutably to one internal workspace_id scalar
resolved from a public workspace UUID (personal workspace when omitted for
compatibility) using the closed active-workspace USE_CTF_COMMUNICATIONS
operation, which proves tenant membership only and is allowed to every defined
workspace role. The active-state check is owned by workspaces.services because
its incumbent authorize functions do not implicitly reject archived workspaces.
Archived workspaces deny new event creation, campaign mutation/release, and
scheduled due-time authorization while authorized historical inbox/receipt/audit
reads remain available. Every campaign is single-workspace and every target
event must match it. Workspace membership never grants event, participant,
range, or communication authority; interactive release additionally requires the
central CTF notification capability on every target event, and programmatic
organizer endpoints require exact ctf:communication:read/write scopes rather
than ctf:event:write. Those scopes use the shared machine-readable scope
permission so runtime enforcement and OpenAPI x-required-scopes cannot drift. A
superuser-capable endpoint must not be blocked first by the organizer-group-only
coarse permission; the central CTF communication service owns and strict-audits
the root override. Nested audience lookup is always parent-scoped, and
email/user identifiers are never authorization identities.

### ADR-051-R3

Static, dynamic, manual, timed, RAES-runtime, and range sources converge only
after source-specific validation on one immutable CommunicationIntent. Scheduled
human work reauthorizes the live actor at due time; API-token-authored work
stores only non-secret user/token record identities and requires both the user
and that exact token/scope to remain active. CTFScheduledTask metadata carries
only bounded intent/occurrence identifiers; it never carries content,
recipients, raw credentials, delivery coordinates, RAES payloads, provider
settings, or commands.

### ADR-051-R4

Only shared.raes imports or interprets released RAES contracts. Its bounded
projection preserves contract/version, scenario/package digest,
Inject/Event/Script/Story and ParticipantInjectDelivery identity,
shared-time/script ordering, participant-delivery occurrence, delivery
classification, and policy/evidence references. CTF must not define a portable
inject mirror or silently approximate an unknown
delivery/content/audience/control profile. Disclosure, external direction, and
intervention remain distinct; an unsupported intervention fails before message
persistence/delivery and before effect.

### ADR-051-R5

Organizer/scenario rich content uses an explicitly versioned, centrally
validated bounded profile. The first profile accepts at most a 200-code-point
plain-text subject and 65,536-byte UTF-8 Markdown body, emits at most 131,072
rendered bytes, permits only inert text structure/code, permits only same-origin
relative links or HTTPS hosts from a dedicated normalized deployment allowlist,
and rejects raw HTML, script/style/forms, executable schemes,
credentialed/IP/localhost links, images, audio/video, iframe/object/embed,
remote embeds, data/blob URLs, and arbitrary attachments. Browser rendering
extends the canonical MarkdownContent component through a closed profile
parameter and shared adversarial fixtures; it remains under ADR-036 CSP, does
not accept raw inner HTML, and does not introduce a second Markdown renderer.

### ADR-051-R6

Intent release atomically persists immutable recipient snapshots, transactional
in-app availability, initial transport delivery commands, and strict audit
evidence. Delivery is at-least-once with one idempotency key per
intent/snapshot/transport, bounded retry/backoff/jitter, terminal failure,
partial-failure truth, and cancellation of unclaimed work only. Participant
removal revokes future targeting and inbox/read/acknowledgement authority,
cancels unclaimed work, and erases delivery coordinates without retargeting or
inventing history. Event cancellation prevents new release/due materialization
and cancels only event-qualified unclaimed work. The CTF-706 participant
cancellation notice (ADR-065-R6) is the sole cancelled-event exception: one
classification checks it at declaration, release and delivery, and
campaign/intent cancellation, recipient revocation, tenancy and retention remain
effective. Range replacement fences the old generation's unclaimed work and
requires a new generation-qualified occurrence; old intents remain truthful
retained evidence. Email provider acceptance, optional reference-only WebSocket
publication/socket write, participant read, explicit acknowledgement, and
intervention effect are separate states; aggregate status must not overclaim any
of them. Disabled or failed WebSocket fan-out never removes or fails a persisted
inbox item. The canonical CTF-account WebSocket boundary may admit only the
exact shared notification route after its existing live-participant and
required-password-change checks pass, and must retain normal topic
authorization; no broad /ws/ bypass is allowed. The Engine range event outbox
and process-local shared.email executor are not reused as the delivery queue.

### ADR-051-R7

Participant-controlled range assets are compromised. Range ingress accepts only
a bounded closed versioned declaration/occurrence signal authenticated by a
dedicated opaque, revocable range-trigger capability: a show-once CSPRNG secret,
persisted verifier, constant-time comparison, distinct non-Bearer non-user
authentication scheme as the ingress view's only authentication class, and
server-side issuer-deployment/audience/expiry/current-generation binding. It
reuses the ApiToken verifier pattern but not ApiToken rows, shf\_ bearer
authentication, user principals, scopes, CMS upload tokens, or webhook
signatures. The owning CMS/Engine facade resolves one frozen scalar projection
to the CTF participant/event/workspace, scenario, current range generation, and
validated RAES package digest. Declaration allowlists, database replay fencing,
shared-process rate limits that fail closed on backend outage, and strict
audit-before-effect are mandatory. The request cannot choose a campaign, body,
subject, link, locale, channel, workspace, event, team, participant, user,
email, schedule, policy, or control operation.

### ADR-051-R8

Communication content and recipient evidence use bounded retention separate from
transport/audit retention: the typed CTF communication retention setting
defaults to 90 days after the latest target event and is constrained to 1-365
days; shared WebSocket notifications keep their independent replay TTL;
body-free shared.audit evidence keeps its own archive policy. Delivery
coordinates use the existing field-encryption boundary and never appear in task
metadata, logs, audit free text, metrics labels, argv, environment dumps,
manifests, Terraform state, or public errors.

### ADR-051-R9

Legacy CTFNotification rows remain historical aggregate evidence and must not be
expanded into invented recipient success. Draft/scheduled rows and pending
SEND_NOTIFICATION tasks cut over atomically or fail migration; old and new
writers do not dual-write. Legacy API projection may temporarily adapt the new
service under ADR-040, and WebSocketNotification remains transport replay state.
Issue #580 retires CTFEmailTemplate and its per-event override API: ledger email
renders one trusted default template pair selected by the campaign's closed,
immutable notice_kind, with escaped scalar values only and the recipient
snapshot's event facts. Organizer-authored HTML never becomes email markup.

### ADR-051-R10

Shipping the capability requires maintained authorization/isolation,
content-safety, RAES conformance, adversarial-ingress/replay, PostgreSQL
concurrency/recovery, delivery/load, retention/redaction, configuration-parity,
migration/API-contract, and browser tests, plus participant, organizer,
scenario-author, technical, operator, and API documentation. The completed
feature is recorded as ctf-communications in
docs/adr/documentation-coverage.yaml only when the referenced user and technical
docs describe the shipping behavior and are index-reachable (ADR-022-R1).

### ADR-051-R11

CTF communications must not register triggers, audiences, channels, content
renderers, RAES handlers, or workload ingress through ctf.extensions or
AppConfig.ready. Existing trusted-Django-app flag/scoring extensions, CTFEvent
branding projection, and Django LocaleMiddleware/gettext catalogs remain their
separate CTF-014 incumbents. Authored message locale variants are immutable
campaign data, not UI translation catalogs or a custom translation workflow;
event branding never supplies content, link-host, email-template, or
authorization policy. The #2053 participant boundary note specializes these
constraints: organizer content never becomes Django template source, unknown
runtime profiles fail closed, Django middleware alone does not translate SPA
literals, and any future authored locale selection preserves the pinned revision
and recipient/receipt identity.

### ADR-051-R12

The #2049 delivery engine extends the #2048 communication ledger rather than
introducing another outbox or workflow owner. Occurrence release revalidates
source authority and atomically commits bounded immutable audience, commands,
in-app availability, and correlated strict audit; accepting a future declaration
commits recoverable timing work without exposing future content. Release,
lifecycle fencing, and worker claims share deterministic locking; claim leases
fence stale completion, recovery, and retries without holding database locks
across transport I/O. A claim is not evidence of a send. Reclaimed work rechecks
cancellation and current scope; conflicting idempotent replay is rejected.
Authored occurrence identity is separate from mutable retry/run-now timestamps;
rescheduling fences superseded declarations, scheduler event routing never
narrows campaign-wide authorization, and task controls cannot bypass
communication policy. Lifecycle communication handoff is recoverable without
browser polling. CMS retains range lease/credential-ceiling and expiry ownership
independently of communication delivery. Scheduler completion, channel
acceptance, participant receipt, and partial-failure aggregation retain distinct
truthful meanings. Retry and backlog budgets are bounded and shared across
processes, and all worker/configuration/secret/observability surfaces satisfy
the #2049 preflight. The #2100 API/cutover preflight specializes the final
slice: exact shared token scopes and live original-owner authorization,
session-bound parent-scoped receipts, shared closed parsing and safe error
envelopes, and a controlled single-writer legacy cutover that accounts for
in-flight work and channel readiness without inventing historical success. The #2052
scheduler preflight requires event-time changes to preserve independently
scheduled communication declarations and requires reporting to distinguish
terminal task failure from a healthy schedule; task routing never narrows the
full campaign target set. The #2052 API/console design note requires authorized
read-only preview through the existing audience policy without delivery
materialization, explicit previewed revision identity for send/schedule, atomic
admission across every target and requested channel, and truthful event/channel
projections. The console adds no workflow owner and does not activate ADR-066.
These are architecture obligations; registry validation alone does not prove
runtime delivery or recovery.

### ADR-051-R13

The #2053 participant inbox extends the existing event-scoped inbox service and
ledger. Its message identity is the recipient snapshot UUID; distinct
occurrences remain distinct while retries converge on that snapshot. Read,
dismiss and explicit acknowledgement are separate idempotent monotonic receipt
facts, never inferred from GET, prefetch, toast display, socket delivery or one
another. Dismissal preserves access to unmet required acknowledgement, which
never traps emergency navigation or becomes play authority. Every read, page and
action reauthorizes the exact live participation; retention, authorization loss
and browser context changes cannot preserve unauthorized content. The existing
versioned content validator and MarkdownContent profile own bounded
admission/rendering, including media rejection and deployment-owned link policy
under enforced CSP. Reference-only wake-ups are optional accelerators; offline,
reconnect and cross-tab reconciliation use the authenticated durable API. The
participant inbox boundary note records the cross-cutting gates and current
gaps; this rule adds no workflow owner or ADR-066 activation and passing
registry checks does not prove implementation.

### ADR-051-R14

Issue #1525 activates email only through the existing communication
ChannelAdapter and DeliveryAttempt outbox, with MIME/backend execution owned by
shared.email and no parallel fan-out or retry owner. Requests report committed
ledger acceptance; release remains distinct from delivery completion. Persist
the occurrence delivery disposition within the canonical intent owner, derived
consistently from per-recipient/channel outcomes without rewriting authored
intent or legacy aggregates. Provider acceptance is not mailbox
delivery/read/acknowledgement; stable Message-ID and lease fencing do not prove
provider deduplication after an uncertain send. The email preflight records
required backend capability evidence, pre-I/O retry ceilings, real transport
deadlines and shutdown bounds, isolated coordinate decryption, safe
rendering/header handling, closed error/log outcomes, deployment config and
least-privilege worker wiring, and restart/concurrency proofs. Preserve ADR-065
retirement and explicit recovery of mapped schedules. ADR-071 and the #1525
email delivery design record the implemented transport seam and the closed
delivery_state values (not_released, empty, pending, accepted, partial, failed,
withdrawn). Registry validation alone does not prove runtime delivery.

## Interface contract

```json
{
  "kind": "ctf-communications/v1",
  "scope": {
    "campaign_workspace_count": 1,
    "event_authorization": "every-target-event",
    "recipient_authority": "event-scoped-ctf-participant",
    "platform_root": "audited-django-superuser-single-workspace"
  },
  "intent": {
    "type": "CommunicationIntent",
    "immutable": true,
    "sources": [
      "manual",
      "static-scenario",
      "dynamic-platform",
      "timed",
      "raes-runtime",
      "range-signal"
    ],
    "audiences": [
      "participant",
      "participant-set",
      "teams",
      "event",
      "events"
    ]
  },
  "raes": {
    "interpreter": "shared.raes",
    "delivery_kinds": [
      "disclosure",
      "external-direction",
      "intervention"
    ],
    "unsupported": "reject-before-persistence-delivery-effect"
  },
  "range_ingress": {
    "trust": "compromised",
    "authentication": "dedicated-generation-fenced-range-trigger",
    "credential": "opaque-show-once-revocable",
    "binding": "issuer-deployment-audience-expiry-current-generation",
    "request_fields": [
      "protocol_version",
      "declaration_id",
      "occurrence",
      "nonce"
    ],
    "forbidden_authority": [
      "workspace",
      "event",
      "scenario",
      "campaign",
      "subject",
      "body",
      "locale",
      "link",
      "channel",
      "user",
      "email",
      "team",
      "participant",
      "schedule",
      "policy",
      "control"
    ],
    "replay_fence": "database-unique-occurrence",
    "rate_limit": "shared-fail-closed",
    "audit_order": "before-effect"
  },
  "content": {
    "profile": "ctf-communication-markdown/v1",
    "subject_codepoints": 200,
    "source_bytes": 65536,
    "rendered_bytes": 131072,
    "link_policy": "relative-or-allowlisted-https",
    "raw_html": false,
    "remote_media": false,
    "executable_behavior": false
  },
  "delivery": {
    "workflow_truth": "postgresql",
    "semantics": "at-least-once",
    "timing": "ctf-scheduler",
    "states": [
      "in-app-available",
      "email-backend-accepted",
      "websocket-published",
      "socket-written",
      "read",
      "acknowledged",
      "control-effect"
    ],
    "aggregate_overclaim": false
  },
  "verification": [
    "authorization-isolation",
    "content-safety",
    "raes-conformance",
    "adversarial-ingress-replay",
    "credential-lifecycle",
    "postgresql-concurrency-recovery",
    "delivery-load",
    "retention-redaction",
    "configuration-parity",
    "migration-api-contract",
    "browser"
  ],
  "documentation": [
    "participant",
    "organizer",
    "scenario-author",
    "technical",
    "operator",
    "api-client"
  ]
}
```

## Enforcement

- agent-policy
- ci

## Evidence

- `docs/design/ctf-participant-inbox-boundaries-2053.md`
- `docs/architecture/ctf-participant-inbox-design-2053.md`
- `https://github.com/Brad-Edwards/bigrae/issues/2047`
- `https://github.com/Brad-Edwards/bigrae/issues/2048`
- [CTF Communications And RAES Inject Realization Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-communications-raes-inject-preflight-2047.md)
- [CTF Durable Communication Delivery Engine Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-communication-delivery-engine-preflight-2049.md)
- `docs/architecture/ctf-email-durable-delivery-preflight-1525.md`
- `docs/architecture/ctf-participant-email-preflight-664.md`
- `docs/architecture/email-delivery-design-1525.md`
- [CTF Communication API And Legacy Cutover Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-communication-api-cutover-preflight-2100.md)
- `docs/design/ctf-communications-console-boundaries-2052.md`
- `docs/architecture/ctf-api-integration-preflight-2052.md`
- [Multi-event communications and scheduling boundaries (#2052)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-multi-event-communications-preflight-2052.md)
- `docs/architecture/ctf-communications-console-design-2052.md`
- [Email Templating And Delivery Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/email-templating-delivery-preflight-581.md)
- [Shared WebSocket Notification Fan-Out Preflight (#941)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/notifications-websocket-fanout-preflight-941.md)
- [CTF real-time notifications preflight (#665 / CTF-802)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-realtime-notifications-preflight-665.md)
- `docs/design/ctf-email-template-rendering-preflight-1095.md`
- `docs/design/ctf-ledger-email-template-boundaries-580.md`
- `docs/design/ctf-reminder-content-preflight-582.md`
- `docs/design/ctf-recipient-time-zone-582.md`
- `docs/architecture/audit-system-architecture.md`
- `docs/architecture/raes-migration-adr.md`
- [Organization/workspace layer preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/organization-workspace-preflight-1325.md)
- `shifter/shifter_platform/ctf/services/notification`
- `shifter/shifter_platform/ctf/extensions.py`
- `shifter/shifter_platform/ctf/models/event.py`
- `shifter/shifter_platform/config/settings.py`
- `shifter/shifter_platform/ctf/management/commands/run_ctf_scheduler.py`
- `shifter/shifter_platform/shared/email.py`
- `shifter/shifter_platform/shared/notifications.py`
- `shifter/shifter_platform/shared/audit`
- `shifter/shifter_platform/shared/raes`
- `shifter/shifter_platform/workspaces/services`
