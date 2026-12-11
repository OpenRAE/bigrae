# Leaderboard graphs: architecture preflight (#3004)

Status: guidance before implementation, checked against revision `5a2d800df`.
Purpose: explain design boundaries. This note does not set an implementation sequence.
The supplied issue is authoritative. No formal requirement is attached.
This note changes no runtime behavior and gives no feature acceptance evidence.

> **Decision update.** After this preflight, the user selected score-over-time graphs and an ADR-028 amendment.
> The [design note](ctf-leaderboard-graphs-3004.md) records that decision and its API, privacy, and data-flow contract.
> This note recommends graphs from current scores only, without an API change.
> Where the two notes differ, the design note governs.

## Scope and decision

The acceptance criterion requires graphs on leaderboards.
It does not specify the chart type or historical data.
Use score-comparison graphs from existing ranking responses as the minimum interpretation.
Cover the default, individual, and team participant boards and the organizer monitoring scoreboard.
The organizer scoreboard and monitoring URLs already share `MonitoringPage`.
They are not separate graph implementations.

Keep the existing tables for exact values and as accessible alternatives.
The phrase "related pages" does not require an analytics redesign or graphs on each CTF page.

Use a small CTF presentation component that these scoreboard surfaces share.
Its caller supplies the rows that are already selected and an accessible description.
The component does not fetch, authorize, rank, or calculate scores.
It does not infer the selected board from the event mode.
This design needs no new API, persistence, dependency, configuration, or background workflow.

The existing simple bar presentation in `admin/EventAnalyticsCard.tsx` is the nearest existing implementation.
Use its Card, theme, and presentation conventions.
Extract a shared primitive only where both uses get a benefit.
Its private `Bars` helper is not a general chart contract.
Do not copy its positive-only scaling, label-based keys, or minimum visible bar height into a signed-score chart.
Native DOM or SVG geometry is sufficient, and this scope needs no charting framework.

All frontend paths in this note are relative to `shifter/shifter_platform/frontend/src/`.
Other platform paths are relative to `shifter/shifter_platform/`, unless the text identifies them as repository-root paths.

## Existing owners and trust boundaries

```text
participant route -> ScoreboardPage -> useCtfScoreboard(event, bracket, kind)
organizer route   -> MonitoringPage -> useCtfOrganizerScoreboard(event, bracket)
  -> apiFetch -> existing DRF authentication and publication/event policy
  -> scoring service -> database -> existing response -> isolated Query cache
  -> selected rows -> table and score-comparison graph
```

Browser-to-portal and portal-to-database stay the data trust boundaries.
Graph geometry is a presentation transformation.
It is not a second scoring projection.

| Layer and existing owner | Design obligation |
| --- | --- |
| Routes and shell: `features/ctf/routes.ts`, `router.tsx`, `app/nav.ts`; `ctf/urls.py`, `shared/spa_host.py` | Keep the current routes, navigation, authenticated shell, CSRF cookie, and uncached host that has a nonce. The graph needs no specific route or navigation policy. |
| Temporary accounts: `config/middleware.py`, `config/credential_scope.py`, `ctf/services/principal_participation.py` | Keep the live-participation, forced-password-change, and exact-event credential boundaries. Existing participant paths are sufficient. Do not widen middleware admission or organizer access. |
| Authentication and scopes: `config/_drf_settings.py`, `shared/api_tokens/authentication.py`, `ctf/api/_base.py` | Keep bearer-first fail-closed authentication, session cookies, declared scopes, and existing organizer permission classes. Public `AllowAny` publication does not override an invalid credential. Do not add a new token, role, scope, or CSRF exception. |
| Publication and authority: `ctf/api/views.py`, `ctf/services/event_projection.py`, `ctf/api/organizer/scoreboard.py` | Participant graphs use only the public projection after its publication gate. Restricted admission uses the current credential resolution and native event or participation policy. Organizer graphs use the live projection, which has separate authorization. Hidden means no graph data. Unavailable authority stays an error. |
| Input admission: UUID converters in `ctf/api/urls.py`, `PublicScoreboardQuerySerializer`, `ctf/views/_parsing.py` | Keep closed `kind` validation, duplicate-selector rejection, team rejection for a solo event, and event-owned bracket resolution. Do not add graph query inputs or duplicate domain validation in the browser. |
| Contracts: `ctf/api/serializers/organizer_ops.py`, `shared/api/schema.py`, `shared/api/contract.py`; `api/types.ts` | Use `PublicScoreboardResponseSerializer`, `OrganizerScoreboardResponseSerializer`, and their generated aliases. Ranking lists are dictionary rows, not a new graph DTO. Response serializers document these paths. They do not automatically validate the emitted dictionaries. |
| Transport and server state: `api/client.ts`, `api/ctf.ts`, `api/queryClient.ts` | Use `apiFetch`, same-origin cookies, encoded queries, request IDs, cancellation, and bounded retry. Derive graphs from the existing observer. Do not add a second fetch or timer. Keep the event, bracket, and kind keys, and the separate organizer keys. Successful JSON is cast, and its schema is not validated at runtime. |
| Scoring and eligibility: `ctf/services/scoring/__init__.py`, `_read.py`, `_maintenance.py`, `ctf/services/participant/queries.py` | Use the existing scores, competition ranks, tie order, eligibility, and freeze and bracket semantics. `ranked_participant_q` owns ranking eligibility. Read permission and eligibility to rank are different. Do not aggregate scores in a controller or in the browser. |
| Persistence and lifecycle: `ctf/models/team.py`, `ctf/services/submission.py`, `ctf/services/award.py`, `ctf/services/event/_lifecycle.py` | The existing materialized columns and the authoritative submission and award recomputation stay the only leaderboard storage path. Reads must not repair or write state. Do not add chart snapshots, a migration, a cache table, or reconciliation that a read starts. |
| Safe rendering: `features/ctf/format.ts`, `components/ui/card.tsx`, `components/ui/table.tsx`, `index.css` | Use ranking accessors, stable identities, React text rendering, and theme tokens. Add finite-number guards at the geometry boundary, because `rankingNumber` checks only the type. These guards protect rendering, not domain admission. Do not use HTML tooltips, injected markup, or names in executable attributes. |
| Errors and diagnostics: `shared/api/errors.py`, `ctf/api/_base.py`, `shared/errors.py`; `api/errors.ts` | Keep sanitized error envelopes and typed `ApiError`. Do not invent chart exceptions. Do not expose raw JSON, exception text, SQL, or proxy HTML. Keep the loading, failure, hidden, empty, and no-event branches of the page. |
| Observability and privacy: `config/middleware.py`, `config/_logging_config.py`, `config/logging.py`, `shared/audit.py`, `shared/log_sanitize.py` | Use request correlation, existing scoring diagnostics, ECS logging, and bounded log sanitization. Do not add an audit workflow for each refresh, ranking-body logs, names in metrics, a new telemetry service, or organizer data in participant caches. |
| Browser policy: `config/_browser_security.py`, `lib/csp-nonce.ts`, `main.tsx` | ADR-036 enforces same-origin assets, no inline scripts or evaluation, denied style attributes, and nonced generated style elements. Keep graph geometry compatible with that policy. Prefer SVG geometry attributes or existing CSSOM conventions. Verify the actual browser behavior. Never relax CSP for a graph. |
| Build and runtime: `frontend/vite.config.ts`, platform `Dockerfile`, `shared/spa.py` | Keep image-time Vite bundling and Django staticfiles and WhiteNoise. Do not commit generated bundles. Do not use a package CDN, add an origin, server, or worker, or require runtime network access for chart assets. |
| Runtime environment: `config/_runtime_env.py`, `config/_env_manifest.py`, `config/env-manifest.json` | No environment binding is necessary. Keep deployment resolution and the generated binding inventory at the composition root. A graph row limit belongs in presentation code. |
| Deployment shapes: repository-root `shifter/installation/schema.py`, `shifter/installation/loader.py`, `shifter/installation/registry.py`, `platform/charts/shifter/values.schema.json` | Do not change an installation setting, backend contract, secret reference, or Helm value. Keep the root-model, backend-specific, and chart validation. The repository `.shifter.yaml` is the separate MCP-ops policy. It is not a chart configuration surface. |
| Secrets and OS exposure | This presentation-only design adds no secret read, shell command, credential argument, server process, or worker. Do not move chart data or credentials into environment variables, process arguments, static JSON, browser storage, or external processing. |

An API change would require an ADR-040 contract review.
It would also require regeneration through `npm run gen:api` in `frontend/package.json`.
Do not edit `openapi/v1.json` or `api/schema.d.ts` manually.
Do not add a schema library for the existing dictionary rows.

A new operation also needs a row in `tests/contracts/identity_authorization_surfaces.json`.
`tests/contracts/test_identity_authorization_surfaces.py` compares these rows with the generated OpenAPI document.
This design adds no operation.

## Semantics, reliability, and extensibility

- Participant selection uses `kind`, and `team_mode` stays the event fact.
  An individual board in a team event must graph individual rows.
- Select the same overall or bracket rows one time for the table and the graph.
  Never replace an empty bracket result with overall results.
  Keep the current behavior for unknown or foreign brackets.
  Reset stale presentation state when the event context changes.
- Participant frozen scores exclude submissions and awards at or after the cutoff.
  Organizer scores stay live, also when the response reports `frozen` for display.
  Label graphs consistently with those meanings.
- Team scores remove duplicate challenges and keep the best eligible member points.
  They include eligible awards.
  They are not sums of individual scores.
  The server owns dynamic scoring and deductions.
- Keep the server row order and the published rank values, including ties.
  Equal scores do not always mean equal ranks, because the server also uses the last-solve time.
  Use participant and team IDs for identity, because names can repeat or change.
  Do not use the chart position as a replacement rank.
  Do not sort the shared array in place.
- Support positive, zero, and negative scores with a visible zero baseline.
  Zero must not become a positive bar.
  Negative scores must not disappear or become absolute values.
  Handle one row, equal values, all zeros, all negatives, long names, and large scores without invalid geometry.
  Also check derived scale limits and coordinates.
  Valid individual numbers can still produce an invalid range or a division by zero.
  Malformed values must not become credible zero scores.
  Keep the table and show an honest chart fallback.
- Limit the plotted rows for large events, and keep the full table.
  Disclose the subset and its count.
  Do not imply that the subset represents each tied competitor.
  Keep the row limit as one presentation constant or component parameter.
  It is not a server limit or a deployment setting.
  Also limit the geometry work.
  Do not spread an unbounded leaderboard into `Math.max`, and do not create one element for each historical sample.
  A graph row limit does not limit the existing API response or the full table.
  Do not turn it into API pagination, database limits, or a claim of better server capacity.
- The extension point is a renderer input for the selected rows, the description, and an optional row limit.
  Participant and organizer callers keep policy, event, bracket, and board selection.
  Another comparison view can use the rendering without a change to the canonical API.
  It does not need a generic dashboard framework.
- Use the existing 15-second `SCOREBOARD_REFRESH` lifecycle, focus and reconnect behavior, and cancellation.
  The table and the graph must update together.
  Do not collect poll samples as score history.
  Hide old geometry when the response becomes hidden or unavailable, or belongs to another selection.
  Do not add shared HTTP caching.
  Do not keep restricted rankings after the existing Query lifecycle.
- Provide a meaningful graph name, score units, visible labels, and the exact-value table.
  If the graph has SVG title or description IDs, use accessible-label references that are safe for each instance.
  React `useId` already does this in other places.
  Support narrow viewports and both themes.
  Do not use only color or hover to show information.
  Do not animate on each poll, and do not repeat live-region announcements.
  If you add animation, obey reduced-motion settings.

## History and other existing owners

`ctf/services/scoring/_stats.py:get_score_timeline` and `ctf/api/organizer/scoreboard.py:ScoreTimelineView` already own participant history.
`api/ctfAdmin.ts:useCtfScoreTimeline` uses that endpoint.
Its authorization allows native submission-management authority or the own history of the exact participant.

ADR-028 separates published aggregate rankings from semi-private solve history.
Leaderboard publication does not give access to the timelines of competitors.
It does not justify new drill-down links to their solves.
The service has no freeze or bracket parameters, and it is not a team-history projection.
Do not send one timeline request for each leaderboard row.
Do not add participant histories to make a team history.

The service emits `timestamp`, `points`, `cumulative`, `label`, and `type`.
The current monitoring timeline table looks for `challenge_name` and `cumulative_score` or `total_score` instead.
Do not copy those incorrect keys into a graph.
Do not show absent values as zero.

If a change touches that related page, use the actual service fields and a fixture with the API shape.
History can contain deductions, points before the start, challenge labels, and award reasons.
It is not a sanitized public series.
Historical score and rank graphs need a separate specification before implementation.
That specification must define publication, cutoff, team, and a bounded query contract.
This issue does not require that expansion.

Repository-root `tools/ctf-leaderboard/` is a separate operator display.
It is not the transport or rendering contract of the portal.
Do not import its shell refresh, pod access, environment hydration, static export, or external hosting pattern into this feature.
Its documentation about unavailable individual selection is older than the implemented `kind` selector.
Also, Chart.js references in security prose and comments do not show an installed frontend dependency.
The current frontend manifest has no chart library, and the existing analytics bars use native elements.

## Verification and governing boundaries

Use `features/ctf/ScoreboardPage.test.tsx`, `ScoreboardRoutes.test.tsx`, `admin/MonitoringPage.test.tsx`, and `api/ctfScoreboard.test.tsx`.
Evidence must show meaningful plotted values that match the selected table.
A graph heading or an empty SVG alone is not sufficient.
Test individual, team, and default selection, bracket isolation, signed and zero scores, duplicate names, row limits, polling, and hidden and error transitions.
Keep keyboard access, accessible names, table equivalence, contrast, and responsive layout.

Use Vitest, Testing Library, axe, and the existing browser CSP guard in `frontend/e2e/support/csp.ts`.
Register accessibility states that show a graph through `frontend/e2e/a11y/matrix.ts`.
Use synthetic scored fixtures and a readiness check for a loaded graph.
Use `ctf/management/commands/seed_e2e_ctf.py` and `frontend/e2e/support/actors.ts` for authenticated browser fixtures.
The current CTF seed has no scored challenges.
Its existing inbox state cannot prove that graph geometry rendered.

Keep the ADR-055 exact-finding baseline.
Do not add another runner, and do not hide new findings with broad exclusions.
DOM tests alone cannot show browser CSP compatibility or visible geometry.
The current browser accessibility runner scans the dark theme.
A pass of that runner alone does not show light-theme contrast.

ADR-055 also requires release-scoped manual accessibility evidence for surfaces that change materially.
Automated checks do not show WCAG conformance.
Keep browser evidence synthetic and diagnostics bounded.
Never publish authenticated traces, storage state, screenshots, DOM, or request and response bodies.
A targeted mutation that uses overall rows for a bracket graph or clamps deductions to zero must fail the related test.

Existing backend policy evidence is in `tests/ctf/test_drf_api_token_access.py`, `test_native_notification_authority.py`, and `test_organizer_scoreboard_api.py`.
Scoring evidence is in `test_scoring.py`, `test_brackets.py`, and `test_scoring_timeline.py`.
Keep those contracts.
Frontend-only changes do not require a scoring rewrite or a full local backend suite.
For implementation, run targeted tests and the existing frontend lint, typecheck, and build scripts.
Full suites stay in CI.

Repository-root `.importlinter` and `scripts/check_layer_imports/layer_imports.yaml` govern service boundaries.
`.github/quality-path-filters.yaml`, `.pre-commit-config.yaml`, and the existing frontend and API quality jobs stay authoritative.
Architecture changes require `python3 scripts/adr_guard/adr_guard.py --all --level ci`.
Python and import changes also require the Ruff and import checks of the repository.
This design does not justify a Helm, Terraform, workflow, secret, environment-schema, or deployment change.

ADR-001, ADR-013, ADR-028, ADR-029, ADR-036, ADR-040, ADR-055, ADR-066, and ADR-072 already govern the related boundaries.
No new ADR, exception, formal requirement, workflow gate, or shared domain abstraction is necessary.

These items are not in scope: a new score calculation, historical ledger, authorization policy, or exception hierarchy.
A validation framework, polling workflow, or telemetry system is also not in scope.
Legacy-template revival, a kiosk redesign, export changes, public data hosting, and private scenario content are not in scope.
Use the canonical repository in `.ground-control.yaml` for later workflow operations.
Release-please stays the changelog owner.
