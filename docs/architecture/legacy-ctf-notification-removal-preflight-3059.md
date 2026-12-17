# Legacy CTF notification removal boundary

Explanation for issue #3059, inspected at commit `52ccfc87a` on 2026-12-12.
This preflight defines removal boundaries; it is not an implementation plan or retirement approval.
Paths below are relative to `shifter/shifter_platform/` unless stated otherwise.

## Decisions that remain open

Removal is conditional on maintainer confirmation that no live tenant needs legacy rows or an unactivated communication cutover.
The #3059 thread contains no such confirmation at this baseline.
Issue #3053 records that no live tenant uses an older migration state.
That statement does not establish legacy row counts, cutover activation, or the disposition of staged declarations.
Confirm these facts without publishing tenant identities, message bodies, delivery coordinates, or database dumps.

Include soft-deleted rows and pending legacy scheduler work in the eligibility decision.
An activated cutover can still contain `channel_unavailable` or staged mappings; activation alone does not establish completed transfer.
Fresh installations can have no cutover singleton at all; do not make that historical marker a new installation prerequisite.

The participant home-page choice also needs maintainer confirmation.
The smallest proposed change removes its legacy panel and retains the existing event inbox as the communication view.
If the maintainer wants an inline ledger view, reuse that inbox contract and renderer.
Do not silently replace an event-wide announcement query with a different recipient or channel policy.
These questions were raised during preflight and remain open until answered.

ADR-065 and its ADR-040-R3 exception currently preserve historical reads.
Before removing those reads, record the maintainer's explicit retirement decision in ADR-065 and its registry entry.
Align the existing exception and current technical documentation with the accepted scope.
Do not treat the earlier write-retirement approval as approval to remove historical data or reads.
No new ADR, compatibility framework, or alternate communication service is needed.

## Existing owners and concept boundaries

The retained flow is:

```text
organizer API or trusted lifecycle declaration
  -> campaign validation and current event authority
  -> immutable message revision and occurrence
  -> release admission, recipient snapshots, receipts and delivery commands
  -> authenticated inbox / authorized reports
  -> existing worker and channel adapter for transport
```

`CommunicationCampaign`, `MessageRevision`, `CommunicationIntent`, `RecipientSnapshot`, `DeliveryAttempt`, and `RecipientReceipt` remain the communication domain.
Their owners are `ctf/models/communication.py`, `communication_delivery.py`, and `ctf/services/communication/`.
Keep authoring, release, delivery acceptance, read, and acknowledgement as separate facts.
Do not translate legacy `sent_count` into recipient receipts or backend acceptance.
`shared.notifications` and `WebSocketNotification` remain bounded replay and wake-up transport state under ADR-072.
They are not the legacy `CTFNotification` aggregate and must remain.

`LegacyCommunication` owns the legacy-to-campaign mapping; its campaign relation uses `PROTECT`.
The ledger models have no direct foreign key to `CTFNotification` at this baseline.
Remove obsolete mappings without deleting their ledger campaigns, revisions, intents, snapshots, attempts, or receipts.
Preserve occurrence keys, including existing `legacy:` identities, as opaque idempotency evidence.
Do not rewrite historical attribution or current credential records because a field or comment says “legacy”.

## Persistence and scheduler boundary

Issue #3053 is closed and its squashes are already present.
CTF has two replacement ranges, including `0033_isolated_participant_accounts_squashed_0094_ctfevent_submission_history_visible.py`.
Both original `0061_legacy_notification_fence.py` and that replacement install the PostgreSQL fence.
Append the removal migration after the current graph leaf using Django's normal migration dependencies.
Keep replaced migrations and their historical callable imports valid; do not edit applied history to make the final schema appear clean.
Use the historical model registry and the schema editor's database alias for migration checks.

The fence is broader than notification writes.
`ctf_notification_task_fence` on `ctf_scheduled_task` calls `ctf_reject_retired_notification_write()`.
That function reads `ctf_communication_cutover` and gates all newly claimed scheduler tasks after fencing begins.
The notification table also has `ctf_notification_writer_fence`.
Remove both triggers and the function before dropping their referenced tables.
Use backend-aware migration operations; SQLite never installed these PostgreSQL objects.

Do not use broad `CASCADE` SQL to hide unknown dependencies.
Remove the mapping before its referenced models, while preserving all unrelated schema, grants, audit guards, and workflow fences.

`CTFScheduledTask.mark_running()` sets transaction-local `shifter.communication_writer=ledger_v1` for the fence.
That setting becomes obsolete only with removal of the database fence.
Keep the scheduler's independent `claim_token`, stale-claim recovery, heartbeat, cancellation, and conditional completion protections.
Removing the cutover gate must not weaken communication admission or current worker ownership.

Stop and drain incompatible web, scheduler, and delivery processes before destructive deployment.
The existing migration-before-rollout machinery does not by itself prove old processes have stopped.
Do not roll back to binaries that require the removed schema or can send legacy work.
A deleted legacy table is not restored data merely because a reverse schema operation recreates it.
State the destructive migration's recovery limit explicitly; do not invoke the old fence reversal, which rejects initiated cutovers.
If eligible tenant state cannot be established, retain the affected data and recovery path rather than deleting them speculatively.

## Cross-cutting layers to preserve

| Layer | Canonical incumbent and required behavior |
| --- | --- |
| HTTP authentication and policy | `shared/api/permissions.py`, `shared/api/principals.py`, `shared/api_tokens/`, `ctf/services/authorization.py`, and `communication/admission.py`. Keep session/CSRF checks, current credentials, exact communication scopes, native event actions, and local credential fences. Event scopes, principal IDs, origins, and scheduler metadata do not grant communication authority. |
| Tenant and recipient shapes | Campaign resource-scope constraints, `workspaces.services`, `communication/audience.py`, and `recipient_fence.py`. Preserve exact account/organization/workspace placement, complete target authorization, viewing eligibility, and participant-versus-organizer constraints. Preserve organizer policy before locks and candidate checks under locks. |
| Input and content validation | `ctf/api/serializers/communication.py`, `CommunicationJSONParser`, `shared/api/closed_serializer.py`, and `ctf/communication_contracts.py`. Keep bounded closed JSON/query shapes and the canonical audience, trigger, channel, acknowledgement, UUID, and content validators. No replacement announcement DTO or validator is needed. |
| Content rendering and browser policy | `ctf-communication-markdown/v1` rejects images, raw HTML, executable schemes, embedded URL credentials, and unapproved external links. Reuse the inbox's profile-aware `MarkdownContent` invocation and allowed-link hosts. Preserve CSP and unsupported-profile handling; do not render ledger bodies through the legacy default profile. |
| Inbox access and cache isolation | `ctf/api/communication_inbox.py` and `communication/inbox.py` own session-only reads, private/no-store responses including errors, retention exclusion, live participation, and receipt policy. `frontend/src/api/ctfInbox.ts` keys data by principal, event, and view. Reads must not mark receipts, reveal email-only notices, or expose another recipient's snapshot. |
| Organizer reads | `communication/read_admission.py`, `reporting.py`, and `targets.py` own complete-target authority, bounded pagination, and separate roster permission. Organizer alerts remain in their own inbox, outside participant rows and campaign reports. Do not query all event campaigns directly from a new controller. |
| Transactions and concurrency | `campaigns.py`, `release.py`, `scheduling.py`, and `lifecycle.py` retain event-first lock order, immutable revisions, idempotency conflicts, atomic task/declaration creation, cancellation fences, and occurrence readiness. Remove only cutover-specific checks and the maintenance-only authoring bypass. Ordinary `enforce_operation_rate` and release backpressure remain mandatory. |
| Channel availability and outcomes | `adapters/registry.py`, `delivery.py`, and `disposition.py` retain available-channel selection, leases, bounded retries, no transport I/O under SQL locks, and the one persisted delivery-state writer. Removing mapped-campaign checks in `release.py` must not bypass normal availability policy or substitute in-app delivery for email. |
| Secret handling | `RecipientSnapshot.delivery_coordinate` uses `shared.field_encryption`; only the email adapter decrypts it. `shared.email.attempt_email()` remains the single bounded transport seam. Password issuance stays at its volatile credential owner. Never copy credentials, coordinates, or provider payloads into retained messages, reports, audit, or removal diagnostics. |
| Errors and audit | Reuse `CTFCommunicationError`, `ctf/api/_base.py::ctf_error_response`, and `shared/api/errors.py`. Keep opaque denials and bounded dependency errors without raw SQL, serializer input, provider text, or chained private causes. `communication/audit.py` and `ctf/services/audit` retain body-free strict authority/release evidence through `shared.audit`. No parallel exception family is needed. |
| Logs and metrics | Retain existing loggers and `communication/metrics.py` closed, low-cardinality outcome/channel/scope labels. Metrics failure cannot change delivery truth. Removal evidence contains counts and bounded codes only; escaping log text is not secret redaction. |
| Configuration and environment | `config/_ctf_communication_settings.py` owns bounded retention, allowed hosts, rates, retry budgets, and timeout/lease relationships. `config/_env_manifest.py`, `config/env-manifest.json`, and repository-root `shifter/installation/{schema,loader}.py` remain the configuration owners. This deletion requires no new setting, environment binding, secret shape, legacy-mode switch, or configuration parser. |
| Host and deployment | Reuse repository-root `shifter/installation/gcp_migrations.py`, `scripts/bootstrap/gcp_control_plane.py`, the existing entrypoint hydration, and database-duty reconciliation. The owner migration Job and runtime logins remain distinct. Do not put database URLs, keys, tokens, message content, or tenant evidence in argv, shell tracing, rendered artifacts, or public records. |

The next reasonable UI variation is another bounded inbox view for the same event.
Keep event identity, inbox selection, page limits, and principal-qualified query keys at their existing seams.
An inline panel must consume the existing inbox API; it must not reconstruct recipients from campaign targets.
Future transport variation belongs at `ChannelAdapter`, not in a replacement home-page endpoint.
Keep exact parent and event selectors in organizer hooks; do not hardcode a workspace or scenario identity.

## Removal inventory and traps

- `ctf/models/notification.py` also defines live `CTFWebhook`; preserve it and its imports.
- `ctf/services/notification/` still stages ledger lifecycle notices, reminders, and live wake-ups. It is not a disposable legacy package.
- `run_ctf_scheduler.py` has a retired `SEND_NOTIFICATION` handler and a live `SEND_REMINDER` handler. Its `notification_id` branch is legacy; ordinary reminders remain ledger work.
- `campaigns.py::create_campaign(maintenance=...)` and `_enforce_creation_rate` contain the cutover-only rate bypass. Remove that mode rather than retaining an unrestricted bypass after its fence disappears.
- `communication/retention.py` deletes mapped legacy rows before ledger purge. Remove that dependency while preserving intent-before-revision-before-campaign deletion and body-free audit retention.
- `ctf/services/content_images.py` reads legacy announcement bodies in both organizer discovery and participant visibility. Remove those queries and the matching `ctf/signals.py` receiver. Preserve challenge, solution, event, page, image-fetch, and visibility controls. Ledger content rejects images, so no ledger image scan or new receiver is needed.
- `MonitoringPage.tsx` already shows ledger campaigns beside the legacy table. Retain its ledger compose/cancel behavior or link to the existing communications console. Remove only legacy hooks, types, table, and stale cache invalidations.
- `useAnnounceCtfNotification` is a misleadingly named live ledger hook in `ctfCommunications.ts`. Inspect behavior before deleting aliases or callers.
- Check `ctf/api/urls.py`, organizer facade exports, `organizer/participants.py`, serializer exports, `frontend/src/api/types.ts`, UI routes, tests, and generated types. The resend-invite route also uses `retired_notification_response`.
- Check non-versioned HTML SPA host routes and frontend route aliases separately from API routes. Removing an API path does not remove its UI entry point.
- #3040 is already closed and the old admin package is absent here. Do not recreate an admin removal or remove the policy admin site.

## API retirement and repository consistency

`openapi/v1.retirements.json` already records absent legacy writes under ADR-065.
The shared contract helper supports whole-path retirement and exact write-operation retirement.
Its operation parser deliberately rejects `get`; do not add a GET operation entry or weaken that parser for this issue.
After accepted complete route removal, record the whole event-notifications path and `/api/v1/ctf/me/announcements/` under the accepted decision.

Keep the existing retired-write metadata and reintroduction checks effective.
Metadata does not replace checking the mounted URL resolver for schema-excluded retired endpoints.
Do not exempt all CTF paths, rewrite the trusted API baseline, or weaken the pinned `oasdiff` gate.

Regenerate `openapi/v1.json` and `frontend/src/api/schema.d.ts` through the existing `frontend/package.json` `gen:api` command.
`manage.py api_contract --check` checks drift only.
The separate `--breaking-against <base-ref>` check is also required, as in `.github/workflows/_quality.yml`.
No parallel API major is needed for an explicitly accepted complete capability retirement under ADR-040.

Update current claims in `docs/technical/shifter_platform/ctf-communications.md` and `ctf.md` when removal is accepted and implemented.
Requirement links in `docs/requirements/CTF-008/requirement.md` and `CTF-801/requirement.md` still describe the legacy model.
Update stale traceability to real retained implementation and tests without claiming that a model directory proves delivery semantics.
Inspect `tests/contracts/identity_authorization_surfaces.json`, ADR evidence, and test imports when removing surfaces or commands.
Preserve historical migrations and dated decision records as history; replace maintained operating instructions with current support and recovery limits.

## Verification boundaries and non-goals

Reuse existing communication model, contract, REST, inbox, console, scheduling, delivery, lifecycle, retention, and content-image tests.
Remove only tests unique to retired behavior; convert retained security assertions to current fixtures and real policy boundaries.
Keep participant/organizer separation, revocation, expired content, no-store errors, email-only invisibility, receipt idempotency, and Markdown profile coverage.
Retain frontend inbox and communications tests and `frontend/e2e/journeys/ctf-inbox.spec.ts`.
Use existing PostgreSQL admission, delivery, scheduler-claim, and stale-worker tests; SQLite cannot prove trigger or locking correctness.
Add focused mutation evidence for changed safety decisions using the existing testing workflow, without introducing another test framework.

Migration evidence needs both a fresh squashed install and an original-history/populated upgrade through the new leaf.
Reuse `tests/test_squashed_migrations.py` and the existing original-history loader in the test harness.
That module enumerates the allowed migrations after the squashes; extend its expected set when adding the new leaf.
Prove trigger/function removal on PostgreSQL, working scheduler claims afterwards, surviving ledger identities and receipts, and no model drift.
Prove removed routes cannot dispatch, while retained ledger routes still enforce their full policy.
Do not delete broad tests merely because their names contain “notification” or “cutover”.

Keep `.importlinter`, root Ruff policy, `.pre-commit-config.yaml`, `.github/quality-path-filters.yaml`, and the ADR guard unchanged.
The later implementation needs applicable platform lint/import, API compatibility, migration, frontend, and PostgreSQL checks.
This documentation-only preflight requires explicit-path prose checks and the full ADR guard; it does not claim runtime or tenant validation.

Non-goals are redesigning the ledger, adding an outbox, changing recipient policy, inventing an announcement schema, or adding email transport.
Identity-cutover tooling, webhooks, live notifications, credential issuance, unrelated migrations, and unrelated admin behavior remain outside scope.
No tenant access, data export, migration execution, deployment, issue publication, or production rollback is authorized by this preflight.

Preflight checks: explicit-path Vale and the configured STE checks passed for this note and its architecture index link.
The full ADR guard failed because the existing ADR-004-R11 exception expired on 2026-12-11.
That policy entry was not changed; its owner must resolve it before implementation can claim a passing architecture gate.
No application tests or migrations were executed during this documentation-only preflight.
