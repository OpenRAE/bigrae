# Individual and team scoreboards: architecture preflight (#2968)

Status: guidance before implementation, at revision `e31ed903a`.
Purpose: explain the boundaries for issue #2968. This note does not set an implementation sequence.
The supplied issue is the contract. This change has no formal requirement payload.

## Decision and concept boundaries

A team-mode event needs two sidebar entries that open different participant scoreboards.
This requires navigation and API selection changes.
The current API selects team rankings when `CTFEvent.team_mode` is true.
The individual scoring service already supports the same event.

Keep these concepts separate:

| Concept | Existing owner | Meaning |
| --- | --- | --- |
| Event mode | `CTFEvent.team_mode` | Team participation and competition rules. It stays true while a viewer sees individual rankings. |
| Scoring strategy | `CTFEvent.scoring_mode` | Point calculation. It does not select the displayed board. |
| Board selection | Participant route and optional API selector | Individual rows or team rows for the same event. |
| Publication | `scoreboard_visibility`, `is_scoreboard_frozen` | Who can read rankings, and which scoring cutoff applies to both views. |
| Bracket | Event-owned participant grouping | Filters eligible participants. Team totals include only the eligible members of that bracket. |
| Viewer eligibility | Credential and viewing-participant policy | Sets read admission. This is separate from eligibility to appear in rankings. |

Use one participant scoreboard page, hook, public endpoint, and response envelope.
An optional closed selector, such as `kind=individual|team`, supplies the missing API interface.
If the request omits the selector, the current default applies.
The default is team rankings for team events and individual rankings for solo events.
Keep the `team_mode` of the response as the event fact.
Render the selected board from the explicit selection.

Do not add a response discriminator unless the implementation shows that a consumer needs it.

Keep `/ctf/scoreboard/` operational with its existing default behavior.
Give the two explicit sidebar destinations different pathnames through the existing CTF route builders and router.
The existing pathname can stay the default or team destination where this is suitable.
Two additional routes are not necessary.
This prevents changes to generic scoreboard links and to the active-link behavior of the shell, which uses pathnames.
Keep participant paths under `/ctf/`, outside `/ctf/admin/`.

The Django SPA host must resolve direct loads and refreshes, and client navigation.

Declare both entries in `frontend/src/app/nav.ts`.
Do not build another sidebar in the CTF layout.
The shell currently receives bootstrap, which intentionally excludes active-event summaries.
Use the existing `useCtfCurrentEvent` projection to supply minimal event presentation context to navigation filtering.
Make event reads conditional on participant mode, and use their Query cache.

Do not add event state to bootstrap, a global store, or a second context or provider only for these links.
Show the team entry from the mode of the event.
Whether the viewer has an assigned team does not change this.
Hidden publication still produces the existing hidden screen.
Navigation does not give access to rankings.

Selection is the extension point across route, page, query key, and API input.
Event and bracket stay independent inputs.
Another presentation can use these extension points without changes to scoring or persistence.
Event-mode visibility is presentation metadata.
It is not a new permission policy or a general-purpose condition language.

## Existing contracts and cross-cutting layers

Paths in this table are relative to `shifter/shifter_platform/`.

| Layer and existing owner | Required behavior |
| --- | --- |
| Navigation: `frontend/src/app/nav.ts`, `components/app-shell.tsx`, `app/RootLayout.tsx` | Use `NAV_GROUPS`, `visibleNavGroups`, the advisory `ctf_participant` permission, shared links, focus management, and `aria-current`. Add only the event presentation input that conditional visibility needs. Labels identify the two boards. Keep operator navigation and the loading and no-event behavior. |
| Browser routing: `frontend/src/features/ctf/routes.ts`, `router.tsx`, `ctf/urls.py`, `shared/spa_host.py` | Use route builders and the common page. Obey trailing slashes, the SPA catch-all, login redirect, CSRF cookie, and the uncached shell that has a nonce. Add a `browser-route` row for each new named Django route to `tests/contracts/identity_authorization_surfaces.json`. `tests/contracts/test_identity_authorization_surfaces.py` compares these rows with the named routes in `ctf.urls`. Some existing router comments about legacy pages are stale. The executable routing is authoritative. |
| Temporary credentials: `config/middleware.py`, `config/credential_scope.py`, `ctf/api/_base.py` | Keep `CTFAccountBoundaryMiddleware`, and the live-participant and forced-password-change checks. Participant browser and API prefixes already admit this surface. Do not make them broader. Current-event reads keep `CTF_PARTICIPANT_PERMISSIONS`, the declared play-read scope, and event-scoped participant resolution. |
| API authentication: `config/_drf_settings.py`, `shared/api_tokens/authentication.py` | Keep bearer-first fail-closed authentication, followed by session authentication. `AllowAny` on `PublicScoreboardView` keeps public publication. It does not bypass authentication failures or publication policy. Do not add a new credential type, scope, role flag, or CSRF exception. |
| Publication authority: `ctf/api/views.py`, `ctf/services/event_projection.py`, `shared/api/principals.py` | Both selections use `_scoreboard_access_allowed` and `authorize_event_projection`. Restricted reads require a current credential and either native event-read policy or exact eligible participation. Keep the credential ceiling, event binding, denial, and unavailable-authority behavior. Hidden and unauthorized projections keep empty rankings, no brackets, and `scoreboard_hidden`. Do not query rankings before admission. |
| Input validation: `ctf/api/urls.py`, `ctf/views/_parsing.py`, DRF serializers | Keep UUID event routing and `_resolve_bracket_filter`. Validate the new selector with one DRF `ChoiceField` contract, which schema generation also uses. Reject invalid or repeated new selector values with a bounded 400. Define an explicit team selection on a solo event as unavailable. Keep the behavior when the selector is omitted, and the existing fallback for unknown or foreign brackets. Do not make all existing query inputs stricter as a side effect. |
| API publication: `ctf/api/serializers/organizer_ops.py`, `shared/api/schema.py`, `shared/api/contract.py` | Extend the existing public operation with an optional selector and truthful schema annotations. Use `PublicScoreboardResponseSerializer`. Generate `openapi/v1.json` and `frontend/src/api/schema.d.ts` through `npm run gen:api`. Keep the aliases in `types.ts`. ADR-040 drift and trusted-base compatibility checks apply. Do not edit generated files manually. Do not create another row schema for the existing dictionary rows. |
| Browser transport: `frontend/src/api/client.ts`, `csrf.ts` | Use `apiFetch`, guarded same-origin API paths, URLSearchParams encoding, session cookies, request IDs, and AbortSignal. GET reads need no new CSRF handling. Do not put a token in URLs, browser storage, process arguments, or another origin. |
| Server state: `frontend/src/api/ctf.ts`, `queryClient.ts` | Extend the participant key with board selection, event, and bracket. Keep the omitted and default selections distinguishable, or normalize them safely. Use `SCOREBOARD_REFRESH`, enabled-state handling, cancellation, focus and reconnect behavior, and the bounded retry policy. Fetch only the selected board. Never use organizer cache entries. |
| Scoring and storage: `ctf/services/scoring/__init__.py`, `_read.py`, `_maintenance.py`, `ctf/services/participant/queries.py` | Call public `get_scoreboard` or `get_team_scoreboard`. Give the selected service the same freeze cutoff and resolved bracket. Use `ranked_participant_q`, materialized columns, cold recomputation, competition ranks, and null-last tie-breaking. Do not aggregate with the ORM in controllers or JavaScript. Do not repair or write on a read. |
| Rendering: `frontend/src/features/ctf/ScoreboardPage.tsx`, `format.ts`, shared UI components | Use the table, bracket selector, the frozen, hidden, loading, error, and empty states, `rankingKey`, `rankingNumber`, and `rankingString`. React text rendering keeps names as text. Selection controls the title and the name or team column. `team_mode` alone cannot do that now. Do not show rows of the old board under the heading of a new board. |
| Errors: `shared/api/errors.py`, `ctf/api/_base.py`, `frontend/src/api/errors.ts` | Keep shared envelopes, sanitized validation details, event-not-found handling, `scoreboard_unavailable`, request correlation, and typed `ApiError`. The shared validation handler uses the `serializer_class` of the view for public field names. Consider this if you return field-level selector details. Never echo rejected input, raw exceptions, SQL, provider errors, or proxy HTML. |
| Observability and privacy: `config/middleware.py`, `shared/log_sanitize.py`, scoring module loggers | Use request IDs and existing diagnostics. Do not add an audit workflow for each poll, a toast, ranking-body logs, a new metric dimension that contains names, or a telemetry service. Publish only existing ranking fields. Never publish raw user records, email, flags, or data only for organizers. |
| Runtime and configuration: Vite, Django staticfiles and WhiteNoise, `config/_browser_security.py`, `config/env-manifest.json` | Keep the existing image-time bundle and same-origin CSP. This feature needs no environment binding, deployment config field, secret access, shell command, temporary artifact, worker, migration, infrastructure change, or new dependency. Do not add shared HTTP caching or persistent browser storage of restricted rankings. |

The intended data flow is:

```text
shared sidebar -> explicit participant route -> common scoreboard page
  -> Query key(event, board, bracket) -> apiFetch -> existing public DRF endpoint
  -> existing publication/credential gate -> selected scoring service -> database
  -> existing safe response -> isolated Query entry -> common table
```

Browser-to-portal and portal-to-database stay the trust boundaries.
The server resolves the event scope.
The board selector supplies no principal, tenant, permission, or scoring input.

The current `JsonResponse` path does not apply the response serializer at runtime.
Also, `apiFetch` casts successful JSON and does not validate its schema.
Keep runtime payloads and generated contracts aligned.
Use the existing defensive ranking accessors, and do not add a schema library.

## Gotchas, compatibility, and evidence

- Team totals are not necessarily the sum of individual totals.
  Existing team scoring removes duplicate challenges across members and keeps the best awarded points.
  It then adds the awards of eligible members.
  Individual rankings use the submissions and awards of each participant.
  Do not divide, distribute, or copy team scores to individuals.
- Read permission and ranking eligibility are different.
  Disqualified participants can keep viewing access and stay absent from rankings.
  Hidden participants and observers do not rank.
  Banned or unregistered participants do not get restricted viewing access.
- Use the scoring services to keep cutoff comparisons, dynamic scoring, award inclusion, soft deletion, and bracket semantics.
  A frozen board shows stored points filtered by timestamp.
  This issue does not add historical price snapshots.
  Individual live bracket reads use materialized scores.
  Frozen reads and filtered team reads cost more.
- Reset invalid event-scoped bracket state when the event context changes.
  Board changes, retries, and late responses must not mix event, bracket, board kind, or organizer results.
  Keep the existing logout boundary, which replaces the browser document.
- The shell matches active links by pathname, not by query string.
  Destinations that differ only by query would need coordinated active-link and focus behavior.
  Do not add that expansion here.
  Nested explicit paths can also make a generic parent link look active at the same time.
- `position_changed` in `ctf/services/notification/live.py` tracks team positions for team events.
  Keep that meaning and the generic scoreboard destination unchanged.
  The individual view uses the existing 15-second polling.
  A second notification kind or reconciliation workflow is not necessary.
- Ordinary API defaults and the meaning of `team_mode` in the response are compatibility obligations under ADR-040.
  The generic ranking lists already represent each row shape.
  Use DRF validation.
  Do not import the communication-specific `validate_query`, because its closed-query policy would change the existing behavior of this endpoint.

Evidence must show two actual sidebar links that open different rankings for the same team event.
Use synthetic participants whose individual and team totals differ.
Include a shared challenge and an award.
Test routing and real hooks together.
Two links or two headings alone cannot show acceptance.

Use `frontend/src/app/nav.test.ts`, `components/app-shell.test.tsx`, `features/ctf/ScoreboardPage.test.tsx`, and `api/ctfScoreboard.test.tsx`.
Cover cache isolation for each selection, navigation in both directions, deep links, refresh, current-event loading, no event, and solo-event regression.
Keep the polling and cancellation behavior, keyboard access, focus, accessible link names, and truthful failure states.

Backend evidence belongs with `tests/ctf/test_drf_api_token_access.py`, `test_native_notification_authority.py`, `test_scoring.py`, and `test_spa_host.py`.
Test both explicit selections across public, participants-only, hidden, and frozen policy.
Also test wrong-event credentials, eligibility, bracket filtering, and malformed selectors.
Keep default responses and organizer behavior.
Check API contract drift and compatibility.
A targeted mutation that ignores selection, omits it from the cache key, or bypasses publication must fail the related tests.

Use targeted local tests and the existing frontend lint, typecheck, and build scripts.
Full suites stay in CI.
Python changes also require the repository Ruff and import checks.
Architecture verification uses `python3 scripts/adr_guard/adr_guard.py --all --level ci`.
Import boundaries stay in `.importlinter` and `scripts/check_layer_imports/layer_imports.yaml`.
Keep `.github/quality-path-filters.yaml`, existing CI coverage, and `.pre-commit-config.yaml` intact.

## Non-goals and governing boundaries

This issue does not include a scoring rewrite, new leaderboard storage, or publication settings for each board.
It does not include event-mode mutation, an organizer-monitoring redesign, export changes, or notification semantics changes.
It does not include a generic scoreboard framework, a navigation schema replacement, or a new exception hierarchy.
It does not include a duplicate validation library or an account or bootstrap expansion.
It does not include legacy template revival, a mobile-shell redesign, a deployment change, a new service, or private scenario content.

The existing sidebar is hidden below the medium breakpoint.
This issue does not authorize a broader responsive-navigation redesign.

ADR-001, ADR-013, ADR-029, ADR-040, ADR-066, and ADR-072 already govern these boundaries.
No new ADR, exception, requirement-status edit, or workflow gate is necessary.
The canonical repository stays the `github_repo` value in `.ground-control.yaml`.
Release-please owns changelog updates.
This preflight changes guidance only.
It does not establish implemented or tested feature behavior.
