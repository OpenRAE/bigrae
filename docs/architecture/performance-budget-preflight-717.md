# Performance budget architecture preflight (#717)

Architecture explanation, 2026-12-17. Source baseline: `48ef2bf08879954855ea631a6f7404f7a4b21a51`.
Scope: [issue #717](https://github.com/OpenRAE/bigrae/issues/717), UX-040, and UX-041.
This note constrains the forthcoming ADR. It does not select or accept that ADR, implement enforcement, or establish performance compliance.

## Scope and existing authority

Issue #717 delivers research and a reviewed, accepted ADR; a later issue delivers the budget gate.
Do not turn this documentation issue into frontend optimization, CI implementation, or telemetry deployment.
UX-040 and UX-041 are currently `DRAFT` requirements with priority `SHOULD`.
Their statements nevertheless define this issue's design targets:

- LCP at most 2.5 seconds, INP at most 200 milliseconds, and CLS at most 0.1.
- A slow-3G and mid-tier mobile profile, with documented PR regression tolerance.
- Documented per-surface JavaScript and CSS budgets, failing CI above budget unless a reviewed change includes rationale.

Apply ADR-029's same-origin SPA/API boundary, ADR-036's browser policy, and ADR-055's browser-test security and surface ownership.
Performance sampling does not inherit accessibility's requirement to scan every surface on every PR.
Its selection and cadence need their own explicit decision.
Do not copy the accessibility fingerprint ratchet: UX-041 expressly allows justified budget changes.

The final ADR needs one record under `docs/adr/` and matching identifiers, status, and rules in `docs/adr/index.yaml`.
Follow `docs/adr/README.md` and the existing `adr-registry` validator; do not introduce another ADR schema or registry.
Acceptance records actual review through the ADR CODEOWNER boundary, not a preflight claim.
Keep requirement status and traceability truthful; an accepted decision does not mean an implemented CI gate.

## Canonical owners to reuse

Paths beginning with `frontend/`, `config/`, `shared/`, or `ctf/` below are relative to `shifter/shifter_platform/`.

| Concern | Existing owner and boundary |
| --- | --- |
| Node dependencies and execution | `frontend/package.json`, `package-lock.json`, npm scripts, and `vite.config.ts`. The current package and CI use Node 24. Keep tools development-only and locked; do not add another package or runtime Node server. |
| Served application | `shared/spa.py`, `shared/spa_host.py`, `templates/spa/platform.html`, Django settings, and the platform `Dockerfile`. Build into `static/spa`, then resolve through staticfiles/WhiteNoise. |
| Routes and browser state | `frontend/src/router.tsx`, feature route helpers, the typed API client, and TanStack Query. Use these actual pages and server responses, not a parallel performance-only application. |
| Browser fixture infrastructure | `frontend/playwright.config.ts`, `e2e/auth.setup.ts`, `e2e/support/actors.ts`, `e2e/global-teardown.ts`, and `e2e/support/csp.ts`. Preserve target checks, normal session/CSRF, CSP detection, and credential cleanup. |
| Fixture persistence and policy | `scripts/run_openfga_integration.sh --browser`, `workspaces/management/commands/seed_e2e.py`, and `ctf/management/commands/seed_e2e_ctf.py`. Reuse disposable PostgreSQL, released OpenFGA, native policy grants, and synthetic records. |
| Surface identity | `frontend/e2e/a11y/matrix.ts` already records route, actor, loaded-state oracle, and remediation source. Reuse those identities where applicable; keep performance journeys and budgets separate from axe findings. |
| CI routing and completion | `.github/workflows/_quality.yml`, `deploy.yml` and its `PR Gate`, `.github/quality-path-filters.yaml`, and `scripts/quality_ownership/{contract,classify_paths}.py`. Preserve the existing closed ownership model and blocking dependency chain. |
| Local checks and maintenance | Root/platform Makefiles, `.pre-commit-config.yaml`, `.github/dependabot.yml`, and `docs/dev/testing.md`. Later enforcement must have explicit package commands and consistent local/CI ownership. |

No application DTO, service, repository, database table, exception hierarchy, or runtime configuration system is needed for this ADR.
Measurement data is test evidence, not application audit state or a domain model.
Keep the existing generated OpenAPI types and backend serializer/domain validation authoritative.
ADR-029's historical React 18 and Router v7 wording differs from the current React 19 and Router v8 package declarations.
Base compatibility research on the installed lockfile; this issue does not authorize stack upgrades or unrelated ADR reconciliation.

## Measurement semantics the ADR must settle

Navigation-only Lighthouse results cannot establish INP without interactions.
TBT and an aggregate performance score cannot replace UX-040's INP target.
INP concerns click, tap, and keyboard responsiveness through the next paint, not completion of an asynchronous API request.
Use a maintained metric implementation when interaction collection is needed; do not recreate Event Timing aggregation or CLS session windows.
Missing interaction samples, unsupported metrics, non-finite values, and collection errors must fail measurement rather than become zero.

Distinguish synthetic CI statistics from field Core Web Vitals, whose guidance uses the seventy-fifth percentile of visits.
A median across several synthetic runs is not that field percentile.
Define the observation interval, visibility/finalization behavior, and whether navigation and scripted interaction measurements share a browser session.
SPA transitions do not automatically start new document-level LCP, INP, or CLS measurements.
Specify fresh-document deep links for load measurements and separately bounded interaction journeys.
Do not label arbitrary router-transition timing as a Core Web Vital.

The ADR must specify all of these values and behaviors before acceptance:

- Numeric network latency, download/upload throughput, CPU slowdown, viewport, touch behavior, and device scale.
  Name units and distinguish simulated throttling from applied browser throttling; a mobile viewport alone supplies neither.
- Browser/tool versions, runner class, cache/compression posture, synthetic fixture size, and serial measurement isolation.
  Pin compatible tools; record versions with results and define how upgrades preserve comparability.
- Exact representative participant surfaces, loaded states, and real input actions.
  Existing seeded candidates include challenges, challenge detail, scoreboard, and inbox.
  A heading that appears during loading cannot prove that data and controls rendered.
- Run count, aggregation, absolute targets, regression comparison, numeric tolerance, and retry policy.
  Distinguish an absolute target violation from a regression against the trusted base revision.
  State their combination, treatment of existing over-budget pages, and behavior when the base evidence is unavailable.
- PR, scheduled, and on-demand coverage using the same measurement definitions.
  A later scheduled failure cannot substitute for the required PR failure.
  Bound timeouts and fail on missing surfaces, auth redirects, API failures, blank pages, and incomplete runs.
- Budget changes with rationale and review, including tool/profile changes and new surfaces.
  Never silently update a baseline after failure or retry until a passing sample appears.

Lighthouse CI is a candidate for local navigation assertions, not a complete answer by itself.
Its default assertion aggregation is optimistic; any selection must override defaults to match the reviewed regression policy.
Its authentication hook also needs explicit integration: Playwright storage state is not automatically a Lighthouse browser session.
Evaluate tool capabilities and operational cost against the existing Playwright lane before selecting another browser controller.
External measurement and dashboard products require separate approval before data transfer or service use.

## Bundle accounting and the extensibility seam

`vite.config.ts` currently sets `inlineDynamicImports: true`: all SPA routes share one JavaScript entry bundle.
The comment records a WhiteNoise rehashing constraint for split-chunk URLs.
Per-surface budgets must charge each SPA surface its full delivered shared JS/CSS cost.
Do not divide a shared bundle by route count or infer route-specific bundles from source directories.
Route-level code splitting is a separate architecture change requiring static URL compatibility evidence.

Specify separate JS and CSS limits, exact bytes or KiB, minification, compression format, and initial versus interaction-loaded assets.
Distinguish deterministic build sizes from observed network transfer sizes and cache hits.
Do not sum original and rehashed copies or raw, gzip, and Brotli variants as separate delivered resources.
Use the Vite manifest and actual served references; do not parse human-readable build output or guess hashed filenames.
Include shared dependencies and any retained first-party or vendor assets actually loaded by each selected surface.
Keep fonts/images visible as load contributors even when outside UX-041's JS/CSS size limits.

The extension seam belongs in test-owned data: stable surface identity, route/state reference, actor, loaded-state oracle, journey, profile, and budget reference.
One profile and one budget definition must feed PR, scheduled, and on-demand consumers.
Reuse existing matrix coordinates rather than building a universal surface registry or duplicating authorization rules.
Adding a participant page, workload size, or device profile must extend those data references, not hardcoded workflow branches.
Document how new participant routes enter the representative set and how stale references are rejected.

Existing tool configuration schemas should own tool-specific validation; any small mapping between tools must not become a second measurement framework.
Reject invalid units, negative or non-finite limits, duplicate surface IDs, and missing profile/budget references at configuration admission.
Do not silently substitute default budgets or omit a surface whose configuration fails.

## Cross-cutting security and runtime boundaries

| Layer the eventual design passes | Required treatment |
| --- | --- |
| Target parser and OS network boundary | Preserve `resolvePrTarget()` in `frontend/playwright.config.ts`: credential-free HTTP loopback and matching spawned server. No existing-server reuse, public bind, free-form remote URL, or credentials in URLs. A deployed tier needs a closed approved target selection; the current PR parser deliberately does not support one. |
| Authentication and authorization | Reuse `config/dev_auth.py`'s environment/direct-peer guard, Django sessions and CSRF, native principal grants, and OpenFGA admission. Measure as the participant actor with seeded membership; never use staff as a shortcut or replace policy with mocked API success. No browser API token or production credential is needed. |
| Environment/configuration shape | `config/_runtime_env.py`, settings, `_env_manifest.py`, and `env-manifest.json` own server bindings. `TESTING=1` selects simple static storage, while `--browser` forces debug mode. The ADR must identify this fidelity limit and choose a safe, explicit measurement posture; changing one environment flag does not produce production parity. Do not copy deployment secrets into `VITE_*` or budget files. No runtime binding is required by this documentation issue. |
| Browser policy and assets | Preserve `config/_browser_security.py`, CSP nonce handling, `no-store` host responses, same-origin API/static delivery, and the CSP fixture. Instrumentation must work with enforced CSP; do not permit `unsafe-eval`, disable CSP, or add telemetry origins to make a test pass. Validate final static asset responses and loaded-state assertions in addition to shell HTTP 200. |
| Host/process secret exposure | Auth setup uses private storage-state files and teardown. Keep that contract for any extra browser controller, including failure paths. Never pass session cookies, tokens, or authorization headers through argv, shell tracing, CLI overrides, screenshots, traces, or report uploads. Browser debug ports must stay local and transient. |
| Persistence and lifecycle | Reuse the job-local database, seed commands, and harness cleanup. Fix fixture sizes and reset mutating interactions between samples. No production tenant reads, cloud/range provisioning, schema migration, or parallel fixture database is needed. |
| Error envelopes and logging | Preserve `shared/api/errors.py`, `shared.errors`, `frontend/src/api/{client,errors}.ts`, `shared.log_sanitize`, and `config/_logging_config.py`. Measurement failures use bounded tool/test diagnostics and nonzero exits, not a new domain exception hierarchy. Report stable surface IDs, metric, unit, threshold, revision, and profile; omit raw API/provider bodies, DOM, query strings, and credentials. |
| Workflow trust and supply chain | Reuse read-only PR permissions, credential-free checkout, locked npm installation, pinned actions/images, dependency scanners, actionlint, and strict offline zizmor. No `pull_request_target`, cloud identity, privileged environment, new GitHub App, or runtime instrumentation dependency is justified by this ADR. |
| Evidence and observability | Existing CI summaries/artifacts are the established reporting destination. Specify sanitized numeric records, retention, trend grouping, and a named review owner. Authenticated Lighthouse HTML/JSON can contain page details; raw output is not automatically safe to upload. Do not publish storage state, traces, full URLs, or private content. No automatic LHCI public-storage upload or new dashboard service. |

RUM is a separate collection and privacy boundary, even if a candidate vendor supports it.
Do not add browser beacons, a metric-ingestion endpoint, user identifiers, or a new observability store under the guise of choosing a CI tool.
If the ADR proposes future RUM, distinguish that proposal from approved synthetic enforcement and identify its approval dependency.
Private pack content and operational evidence remain in their owning repository; all examples and fixtures here stay synthetic.

## Verification and non-goals

For this issue, review the decision for implementability, source accuracy, explicit units, privacy, and complete handling of all three metrics.
Register only real executable checks; an empty ADR check list does not prove runtime enforcement.
Run the full ADR guard and explicit-path documentation checks after drafting the ADR.
Future gate verification needs controlled over-budget and missing-data failures, boundary cases, and proof that failure reaches `PR Gate`.
Keep existing unit, accessibility, API-contract, authorization, security, and build checks independent.
Passing synthetic measurements establishes neither field performance nor deployed identity/range qualification.

Non-goals are gate implementation, performance optimization, splitting bundles, changing APIs or authorization, provisioning ranges, and accepting requirement delivery.
This preflight adds no exception, ADR identifier, implementation sequence, external service, or production code.

## External tool evidence

- [Web Vitals](https://web.dev/articles/vitals): metric thresholds and field-percentile interpretation.
- [Interaction to Next Paint](https://web.dev/articles/inp): interaction scope, next-paint meaning, and lifecycle measurement.
- [Lighthouse CI configuration](https://googlechrome.github.io/lighthouse-ci/docs/configuration.html): local collection, authentication hook, aggregation defaults, and upload destinations.
- [Chrome Lighthouse guidance](https://developer.chrome.com/docs/devtools/lighthouse): simulated versus applied throttling and measurement variability.

Reviewed 2026-12-17. Tool capability research does not authorize service use or source/artifact transfer.
