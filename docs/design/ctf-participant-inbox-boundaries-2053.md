# Participant inbox and content boundaries (#2053)

This is the architecture preflight for CTF-008 and CTF-014. The inspection
date is 2026-10-29, at revision `9c5c5856a`. It specializes ADR-051. It is guidance for
implementation. It is not an implementation plan or evidence of shipped
behavior. ADR-040, ADR-036, ADR-065, and ADR-066 keep their compatibility,
security, retirement, and activation boundaries.

Application paths in this note are relative to `shifter/shifter_platform/`.

## Existing owners and material gaps

| Concern | Existing owner and consequence |
| --- | --- |
| Inbox API and authority | `ctf/api/communication_inbox.py`, `ctf/api/urls.py`, and `ctf/services/communication/inbox.py` already supply event-qualified list, detail, read, and acknowledge. Extend these. Do not create another participant notification API. Do not use organizer permissions. |
| Persistence and identity | `ctf/models/communication.py` and `communication_delivery.py` own immutable revisions, occurrences, snapshots, and one receipt for each snapshot. `communication/release.py` commits in-app availability with the admitted occurrence. No message store, repository wrapper, outbox, or workflow framework is missing. |
| Receipt state | `RecipientReceipt` and `interact_with_receipt` already keep the first read and acknowledgement timestamps. A durable dismiss state, its projection, and its action are absent. A toast close in `CtfWorkspaceLayout.tsx` is only local presentation state. |
| Safe content | `ctf.communication_contracts` owns admission and digests. `MarkdownContent.tsx` already has the closed `ctf-communication-markdown/v1` parameter. Admission currently validates image destinations, but it does not reject image syntax. `MAX_RENDERED_BYTES` is declared but not used. Removal of media during rendering does not satisfy rejection at admission. Regex URL checks do not prove equivalence to Markdown or browser parsing. An unknown runtime profile currently selects the general renderer. The TypeScript literal type is not a runtime gate. The existing `markdown-it-py` dependency and `ctf/content_images.py` show CommonMark token parsing. Use that parsing approach. Do not use its broader image-copy admission policy or its fetch workflow. |
| Browser and realtime | The `useEventNotifications` hook of the shell still expects announcement and challenge frames that contain content. `notification/realtime.py` now emits `communication` references or `refresh`. No participant inbox hook or page, durable dismiss UI, reconnect recovery, or cross-tab receipt convergence exists. Use the shell and the query client, and adapt their current protocol. Do not restore legacy payloads. |
| Retention and caching | `communication/retention.py` physically purges expired campaigns. Inbox queries do not apply that cutoff independently. Inbox responses currently have no explicit private or no-store policy. List pages include full bodies. Thus, a finite row limit alone does not limit response bytes or rendering cost. |

## Identity, authority and interaction semantics

The API `message_id` is the **recipient snapshot UUID**. It is not the campaign,
revision, transport notification, or event UUID. The existing unique intent key
distinguishes the campaign, occurrence, and range generation. The unique
`(intent, participant_public_id)` snapshot and the one-to-one receipt collapse
a retry. Equal content in two occurrences stays as two inbox entries. Never
remove duplicates by subject, digest, email, user alone, or campaign.

Each list, detail, continuation, and receipt action resolves the live session
and the exact parent event through `participant_for_inbox` and
`inbox_for_participant`. Require the event, the live participant public
identity, and the snapshot user identity together. Do this before you slice or
disclose content. Workspace membership, organizer authority, and knowledge of a
UUID give no access to the inbox of another person.

A participant can join again with a new participant identity. That identity
must not recover the messages of the old identity. Team changes do not change
the target of an admitted snapshot.

Keep `viewing_participant_q`. Do not use the scoring or competition predicate.
A disqualified viewer can manage their own receipts and gets no play rights.
Ban, removal, account deactivation or deletion, and a deleted event deny
access. Retained access after event completion or workspace archive is
separate from competitive play. It never extends the lifetime of a temporary
account, and it never bypasses the forced-password-change gate of that account.

`participant_for_credential` is the existing owner for principal
participation. Its checks for active or paused events, time, and competition
are not the historical inbox policy. The prepared ADR-066 principal and scope
columns and policy adapters do not authorize an independent S8 activation here.
Future authority changes belong at the existing CTF service and shared
credential boundary. Do not combine old and new grants with OR. Do not
fabricate Django users.

Read, dismiss, and explicit acknowledgement are independent monotonic facts on
the existing receipt. Extend its action interface with a closed operation
choice, and keep the existing routes. Do not add combinations of Boolean flags
or a second receipt model. The service owns server timestamps and idempotency.
Repeated or concurrent actions keep the first timestamp and cannot erase
another action.

Dismiss hides an item from the default presentation. It does not delete
content, mark the item read, or acknowledge it. Dismissed required items must
stay reachable, with their unmet obligation visible. Acknowledgement is a
deliberate action, and only the pinned `explicit` policy allows it. Do not
backfill new state from delivery, existing timestamps, or historical aggregate
counters.

GET, prefetch, pagination, toast display, and socket writes never change
receipts. An intentional message-open interaction can POST read after the
authorized content loads. GET itself stays read-only. Keep the event,
participant, and receipt lock order in `interact_with_receipt`. Keep its live
checks against lifecycle removal. Receipt changes do not call release, enqueue
delivery, or start transport I/O.

Required acknowledgement uses existing accessible buttons and dialogs. These
have clear labels, keyboard operation, and focus restoration. Required
acknowledgement never blocks help, range or terminal access, logout, or
emergency navigation. The UI cannot show an inaccessible or unsupported body as
successfully reviewed or acknowledged.

## Cross-cutting gates

| Layer | Required reuse and satisfaction |
| --- | --- |
| HTTP authentication | Keep the bearer-first fail-closed authentication of `_drf_settings.py`, `IsAuthenticatedSession`, `InboxView`, and `SessionCommunicationSchema`. Valid API tokens and service credentials must not become participant receipt sessions. An invalid bearer with a valid cookie must not become a participant receipt session. Use `config.session_credentials` and the session middleware. Unsafe session actions require CSRF. `CTFAccountBoundaryMiddleware` admits paths, not object authority. Never widen its participant prefix to admit admin work. |
| Parsing and public contract | Use `CommunicationJSONParser`, `ClosedJSONParser`, `ClosedSerializer`, `validate_query`, explicit inbox serializers, and `CommunicationSchema`. Reject duplicate JSON keys, unknown fields, repeated query keys, and malformed types or Unicode with bounded errors. The server derives actor and event ownership and timestamps. Current query limits are 1–100 rows and offset 0–100000. Content has separate bounds: a 200-code-point subject, 65,536 UTF-8 source bytes, and 131,072 rendered bytes. Extend serializers and the generated `openapi/v1.json` and `frontend/src/api/schema.d.ts` through `manage.py api_contract` and `npm --prefix frontend run gen:api`. Keep ADR-040 compatibility. Do not edit types manually or silently replace offset contracts. Add a row for each new operation to `tests/contracts/identity_authorization_surfaces.json`. `tests/contracts/test_identity_authorization_surfaces.py` compares these rows with the generated OpenAPI document. A row alone is not authorization. |
| Content admission and rendering | Make `ctf.communication_contracts` stricter for all HTTP and internal authors. Use the existing profile in `MarkdownContent` for participant bodies and organizer previews. At admission, reject these items: HTML; media or image syntax, including references; embeds; executable, credentialed, IP, or localhost URLs; and attachments. Render only inert text, code, and structure. Subjects are React text. Use the normalized meaning of the Markdown-decoded URL. Allow a fragment or an unambiguous same-origin path. Otherwise, allow only an exact deployment-allowlisted HTTPS host. Cover these cases with shared adversarial fixtures: entities, escapes, encoded controls and backslashes, protocol-relative links, reference links, GFM autolinks, and host and port normalization. Do not use raw HTML, `rehype-raw`, `dangerouslySetInnerHTML`, a second renderer, URL fetch, or content-image ingestion. Enforce rendered bytes and source bytes. Limit pathological parsing and rendering work. Unknown profiles fail closed and do not fall into the general renderer. |
| Browser policy and content policy | `config/_browser_security.py` and the nonce handling of the SPA host remain authoritative under ADR-036. Keep the enforced CSP, same-origin connections, and the current referrer policy. CSP does not enforce allowed navigation hosts. Its `img-src` does not permit communication images. Project each necessary normalized link-host policy from server configuration through the authenticated API. Never infer it from authored content, branding, caller options, or a Vite environment variable. An empty policy permits no external links. The settings hostname-shape validator does not prove URL safety. It can accept localhost or IP spellings that the content policy rejects. When an allowlist becomes stricter, render under the current policy and do not change an immutable revision. |
| Lifecycle and privacy | Use `communication/lifecycle.py`, the participant lifecycle services, `communication/retention.py`, and `prune_ctf_communications`. A released item survives the cancellation of future or unclaimed work. Retention uses the latest target-event end and the existing typed window. Scheduler lateness, delivery retry expiry, socket replay TTL, and content retention are different clocks. Apply the retention decision of the owner consistently to list, detail, and actions, including purge lag and races. Missing and purged items return the same opaque unavailable response. Never recreate a receipt from a retained wake-up. Keep physical erasure, encrypted coordinates through `shared.field_encryption`, and the existing `PROTECT` relationships. Participant projections need no coordinate decryption. They expose no other recipients, addresses, provider receipts or errors, or raw source documents. Use the Django cache-control mechanisms with private and no-store for inbox content and errors. The `never_cache` of the SPA shell does not cover API responses. |
| Errors and evidence | Use the chain `CTFCommunicationError` → `ctf.api._base.ctf_error_response` → `shared.api.errors`. It returns an opaque 404 for unavailable parents and items, 400 for invalid input, and 409 for a policy conflict. It returns 429 with retry guidance, and 503 for a dependency failure. Map new domain codes explicitly. The fallback is 503. Never return `str(exc)`, rejected content or keys, or raw detail dictionaries. Use `RequestIDMiddleware`, `config.logging.ECSFormatter`, `shared.log_sanitize`, body-free `shared.audit`, and the fail-soft closed labels of `communication/metrics.py`. Sanitization prevents log injection, but it does not prevent disclosure. Do not put bodies, subjects, URLs with secrets, recipient data, or exception dumps in logs, audit, or metrics. Keep the strict release audit atomic. Keep transport acceptance, socket write, read, and acknowledgement truthfully separate. Do not add a new receipt journal or labels for each recipient in metrics. |
| Configuration and runtime | This inbox needs no new secret, worker, or environment control. Use the typed policy of `_ctf_communication_settings.py`, the alias-conflict gate of `_product_env.py`, `_channels.py`, `_cache_settings.py`, and `_redis.py` with the existing TLS and AUTH. A changed binding must pass these checks: `_env_manifest.py`, the generated `env-manifest.json` (`name/default/source_file`), and `shifter/installation/{schema,loader,render,runtime_inventory*}.py`. It must also pass `scripts/gcp/render_runtime_env.py`, the Helm `values.schema.json` and templates, GCP overlays, Compose, and supported AWS bindings. The portal, scheduler, and worker use the same policy. Do not copy host lists into the browser build configuration. |
| Host, secrets and architecture | Keep the `config/asgi.py` composition: origin, session, credential revalidation, temporary-account boundary, and consumer. Keep the existing workload, SQL, and NetworkPolicy controls. Do not put a message, delivery coordinate, cookie, or token in URLs, query strings, argv, or shell interpolation. Do not put them in task metadata, environment dumps, frontend bundles, or Terraform state. Inbox delivery needs no cloud job and no additional egress or service. If job environment transport changes, `shared.cloud.sensitive_env.split_env` and Kubernetes job admission are also mandatory gates. They do not permit inline secrets. `.importlinter` and `scripts/check_layer_imports/layer_imports.yaml` keep cross-domain access at public service facades. Never import workspace or Engine models, and never copy their validators into CTF. |

## Recovery, pagination and extension seams

Keep `shared.notifications`, `SharedNotificationConsumer`, and
`notification/realtime.py:publish_communication_wakeup`. Subscription and each
replay or fan-out check the live topic policy again. Recipient-specific groups
and payload projection prevent the disclosure of broadcast content.

For a communication wake-up, the `event_id` of the envelope is the **snapshot
replay identity**. The `topic` identifies the parent event. Do not use that
envelope field to select the inbox event. Validate the bounded frame and
reference shape, and then invalidate the authorized query. A reference or a
topic does not give access to an item. Legacy `refresh` frames stay generic
hints.

Socket delivery state is transport replay evidence. It is not a participant
receipt. A second tab can receive no replay.

Build on `frontend/src/api/client.ts`, TanStack `queryClient.ts`, generated
types, `CtfWorkspaceLayout`, `features/ctf/routes.ts`, `frontend/src/router.tsx`,
`ctf/urls.py`, and `shared.spa_host`. Browser requests stay same-origin with
cookie and CSRF. Several existing CTF query keys omit the event identity.
Participant lookup helpers can select the first event. Neither pattern is safe
for this inbox.

Use an explicit event selection. Use list and detail keys qualified by
principal or session and by event. Make these keys from non-secret identity and
context, never from a cookie or session key. Resolve a selected or deep-linked
event at the server. Do not change the ambient event of another tab, and do not
use workspace context as participation. An event discovery projection, if
necessary, belongs to the CTF participant service.

Reconnect, online return, tab focus, and bounded polling must reconcile list and
receipt state from the API. This applies also when sockets are disabled or
frames are lost. `queryClient.ts` disables focus refetch globally. Thus,
convergence needs explicit inbox query options. A new global event bus is not
necessary.

Cross-tab signals, if used, carry only invalidation references. They never
become authority. Mutations keep the shared no-auto-retry policy. They keep the
exact message and action for an explicit retry, and they reconcile uncertain
responses. Do not add an offline mutation queue or a persisted browser message
store. Do not use a local timestamp as server truth.

Clear private content, toasts, pending mutations, and continuations on a change
of account, session, or event, and on loss of authorization. Cancel in-flight
reads and ignore responses from the old context. Do not show stale privileged
data on a 403 or 404. Do not carry previous-page placeholders across scope
changes.

The offline state must look stale. It must not claim that the server committed
a receipt. A bounded refresh checks authority again. A disconnected browser
keeps content that it already received.

Keep the deterministic `released_at` and snapshot order, and merge by
`message_id`. Offset pages can move when new releases, dismissal, and retention
deletion occur. Removal of duplicates alone cannot prevent skipped entries.
Refresh or reset the continuation on reconciliation, so that the full
authorized list converges. Keep finite page and query budgets, and aggregate
response and render budgets.

Do not fetch all messages to calculate unread counts. Do not render each
retained body. If you need stronger continuation guarantees, extend the
canonical page contract compatibly. Use an opaque, bounded continuation tied to
the event and filter. Authorize each page again, and do not treat a cursor as
authority. Do not add a new generic pagination framework.

Future rich-content variations use the existing pinned profile and version
interface, shared conformance fixtures, and the closed renderer parameter. A
future receipt action extends the same closed receipt operation. A future
transport extends the existing adapter contract. It does not change message
identity or receipts. The CTF-014 branding, gettext and i18n, and trusted app
extensions stay separate. None of them supplies HTML, link policy, a renderer
plugin, or executable message actions.

## CTF-014 customization boundaries

ADR-051-R11 and the [communications preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-communications-raes-inject-preflight-2047.md)
already own these distinctions. `ctf.extensions.register_flag_validator` and
`register_scoring_strategy` support trusted Django apps that the deployment
installs. Their process-wide callable registrations are not tenant plugin
admission. They are also not a sandbox or a general challenge-type contract.
Do not make them general for communication profiles, recipients, receipt
actions, or transport handlers. Do not put inbox work in `AppConfig.ready()`.

Signed scoring evidence in `shared.receipt_validation` is also separate from
communication `RecipientReceipt`. Neither can satisfy the policy of the other.

Branding stays the existing `CTFEvent` projection and organizer validation:
`logo_url`, bounded hex `theme_color`, and description. If the inbox shows
event branding, use that projection. Also use the canonical first-party image
resolution of `contentImages.tsx`. A logo never admits images inside a message.
Do not add CSS, template paths, renderer options, or link-host policy to
message data.

Django templates are files that the deployment owns, and they render escaped
data. Never compile organizer bodies, descriptions, or subjects as Django
template source. Never apply `mark_safe`, and never expose request or model
objects as message context. The separate `ctf.services.email_template`
placeholder-only contract stays the owner of the existing email wrappers. It is
not a second message format or an inbox renderer.

Django UI and template translation already use `LocaleMiddleware`, `USE_I18N`,
`LOCALE_PATHS`, `locale/`, and the build-time `compilemessages` step of the
Dockerfile. Use `tests/config/test_i18n_configuration.py`. Do not describe
those settings as absent. React currently has no gettext or catalog
integration, and both SPA HTML hosts declare English. Middleware alone does not
translate React literals.

This issue must not claim multilingual SPA support. It must not add a CTF-local
catalog, translation editor, service, or browser translation library. Future
SPA catalog delivery belongs to the shared Django and gettext integration. That
delivery stays under the same authenticated API, cache, and CSP boundaries.

`MessageRevision.default_locale` is stored. The current authoring and inbox
contracts do not implement authored variants or locale selection. Keep the
current default content usable, and do not add locale fields here. If a
separate change adds variants, use that immutable revision and profile
interface.

For variants, normalize and limit tags, variant count, and aggregate bytes
centrally. Validate each variant with the same content policy. Bind locale,
content, and profile to the revision digest. The existing ADR selection rule is
exact tag, then base language, then the default of that revision. Never select
another revision, and never translate automatically.

Locale is presentation. It is never authority or a new occurrence, recipient,
or receipt identity. Product strings stay in Django catalogs. Authored messages
stay data.

## Evidence required and non-goals

Extend these existing suites:

- `tests/ctf/test_communication_{inbox,contracts,serializers,lifecycle}.py`.
- The delivery, occurrence, retention, and PostgreSQL concurrency suites.
- The shared notification and real ASGI tests.
- `MarkdownContent.test.tsx` and the query and shell tests.
- The ADR-055 Playwright and axe lanes.

The evidence must cover these cases:

- Two events on one account.
- Other recipients and parents.
- Removal, join again, and temporary accounts.
- Simultaneous receipt actions, removal, and purge.
- Distinct occurrences compared with retries.
- Email-only exclusion.
- Policy change and unsupported content.
- Stored and reflected XSS through the real admission, API, and UI under
  enforced CSP.
- Lost, duplicate, and out-of-order wake-ups.
- Offline, reconnect, and two-tab convergence.
- Moving pages and emergency navigation.

Include unknown-profile rejection and template-expression inertness. Branding
and template or i18n configuration must not relax the communication profile.
Unit rendering or a passing CSP alone does not prove admission or browser
safety.

Use `.ground-control.yaml`, `.gc/plan-rules.md`, `AGENTS.md`, the ADR registry
and exceptions, `.github/quality-path-filters.yaml`, `.pre-commit-config.yaml`,
and the `Makefile` and `frontend/package.json` checks. Run the full CI-level
ADR guard for architecture changes. The implementation adds native Python,
import, and API-contract checks. It also adds SPA, browser, and accessibility
checks as applicable.

Update the existing `ctf-communications` user and technical documentation and
its coverage entry for actual behavior. Do not create a second feature entry.
Do not claim completion from guidance.

This issue does not redesign campaign authoring, audiences, scheduling,
delivery leases or retries, email or PLAT-103, or RAES or range ingress. It
does not redesign credential issuance, customer scope, or S8 authorization. It
does not implement challenge or scoring extensions or platform localization.

The change needs no chat, attachment or media pipeline, HTML sanitizer stack,
or service worker. It needs no plugin or channel registry, external rendering
or analytics service, or new hosting. Do not revive the retired ADR-065
writers. Do not invent historical receipt success. Do not make acknowledgement
a play or lifecycle gate. Do not make WebSocket availability a prerequisite for
durable inbox access.
