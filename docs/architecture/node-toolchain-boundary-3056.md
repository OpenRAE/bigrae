# One platform Node.js toolchain (#3056)

Architecture preflight, 2026-12-11. Source baseline: `52ccfc87a737878316f22e0a85cf5fe66b8c9669`.
Issue [#3056](https://github.com/OpenRAE/bigrae/issues/3056) defines the scope; it has no requirement UID.
This explanation records design constraints, not implementation or delivery evidence.

## Decision and ownership

`shifter/shifter_platform/frontend/package.json` and its lockfile own the platform's Node.js tooling.
Extend the existing Vitest/V8, ESLint, and npm scripts; move Stylelint into this package.
Remove the second platform package and its obsolete configurations after their responsibilities have moved.
Other npm packages, including MCP and provider functions, remain independent.

Tool ownership does not determine browser delivery or application ownership.
The six first-party scripts remain in `static/js/`, with the same template URLs, script types, and loading order.
The Firebase imports remain version-pinned browser CDN imports.
Classic scripts remain classic scripts; auth and logout remain native ES modules.
No React migration, bundling of these scripts, new browser dependency, or second server is authorized.

Apply ADR-003, ADR-004-R24, ADR-019, ADR-022, ADR-029, ADR-036, ADR-037, and ADR-055.
This amends ADR-029's historical requirement to keep Jest until the static assets retire.
It does not amend the retirement criteria for Django routes.

## Canonical owners and boundaries

Paths in the first five rows are relative to `shifter/shifter_platform/`.

| Concern | Incumbent and required reuse |
| --- | --- |
| Tool policy | `frontend/package.json`, its lockfile, `frontend/vite.config.ts`, and `frontend/eslint.config.js`; keep one dependency resolution and explicit npm entrypoints. |
| Test support | `frontend/src/test/setup.ts`, the accessibility lint canary, and `workspace-invitation-accept.test.ts`. Place migrated tests and Firebase doubles under this existing test-support tree. Import the original static sources rather than copies. |
| Runtime assets | `static/js/`, `static/css/`, `templates/`, `config/settings.py`, and `Dockerfile`; retain Django staticfiles, WhiteNoise, and the existing SPA-only Vite build. |
| Authentication | `config/views.py`, `config/identity_platform.py`, and `static/js/identity_platform_{auth,logout}.js`; retain server token validation, session establishment, MFA, and browser redirect guards. |
| Invitations and errors | `workspaces/public_views.py`, `workspaces/services/`, `shared/workspace_invitation_handoff.py`, `shared/api/errors.py`, and `frontend/src/api/client.ts`; these have distinct established responsibilities. |
| Execution and ownership | Root and platform `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/_quality.yml`, `.github/quality-path-filters.yaml`, and `scripts/quality_ownership/{contract,classify_paths}.py`. |
| Reporting and dependencies | `sonar-project.properties`, coverage artifact producers/downloads, `.github/dependabot.yml`, and the existing OSV and CodeQL jobs. |
| Guidance and policy | `docs/dev/testing.md`, `docs/adr/{index,exceptions}.yaml`, `docs/technical/dev/adr-enforcement.md`, `.ground-control.yaml`, and `.gc/plan-rules.md`. |

No new DTO, application schema, controller, service, repository, database migration, exception hierarchy, or telemetry component is needed.
The consolidation changes developer and CI execution, not persisted application state.
Cookie-notice storage remains unrelated to auth credentials; Firebase persistence remains in memory.

## Path, configuration, and dependency constraints

Keep the Vitest project root at `frontend/`.
Existing setup files, coverage globs, API canaries, and invitation tests depend on that root or `process.cwd()`.
Tests and doubles inside the owning package also avoid dependency resolution through a leftover parent `node_modules` directory.
Keep Firebase doubles under `__mocks__` so the existing Sonar exclusions still identify them as test support.
Verify the combined package from a clean install without relying on the removed toolchain's installed dependencies.
Deleting the parent package removes its Node.js `type: module` boundary; do not retain CommonJS `require` assumptions in migrated tests.

ESLint must use the common platform directory as its execution base and explicitly select `frontend/eslint.config.js`.
Use the corresponding common-base file patterns in that one configuration.
The accessibility canary's ESLint API invocation must use the same base and configuration.
Preserve separate scopes for TypeScript/React, plain browser JavaScript, and Vitest test support.
Retain `eslint-plugin-security`, existing browser globals, and existing justified rule exceptions for the static scripts.

Do not apply TypeScript/React rules or test globals to unrelated production scripts.
Keep generated files, test support where appropriate, and vendor bundles outside production lint scopes.
The existing accessibility canary must still detect its deliberate violation.

Move Stylelint's existing rules and exceptions without broadening their scope.
Its explicit configuration and vendor-ignore paths must resolve from their new location.
Use the package's installed executables through npm scripts in CI, hooks, and Makefiles.
A missing install must fail; an unqualified `npx` download or global executable must not conceal it.

The lockfiles currently resolve ESLint 10.5.0 for static scripts and ESLint 9.39.5 for the SPA.
The SPA's React 7.37.5 and React Hooks 5.2.0 lint plugins declare peers through ESLint 9, not 10.
ESLint 9 reached end of life on 2026-08-06, according to its [support table](https://eslint.org/version-support/).
The implementer must resolve this compatibility risk explicitly before claiming a supported combined toolchain.

Do not use `--force`, `--legacy-peer-deps`, remove plugins, or silently downgrade security tooling to force installation.
If supported compatible versions require broader changes, obtain a scope decision instead of expanding this refactor silently.
Keep Vitest and its V8 provider on matching versions, existing security overrides, and compatible Node engine requirements.
Node 20.19 is the current CI selection; this preflight used Node 22.23.4 and does not prove CI-version compatibility.
Node 20 also reached end of life on 2026-04-30; see the [Node.js release schedule](https://github.com/nodejs/Release/blob/main/schedule.json).
Review CI and the pinned Docker build-stage image together when resolving runtime support; action-internal Node versions are separate.

## Test semantics and coverage

Migrate the five Jest suites and their Firebase doubles to native Vitest APIs.
`vi.resetModules()` requires subsequent awaited dynamic imports; a cached top-level import does not rerun bootstrap behavior.
Reset mock implementations, module state, and call counts.
Preserve the live namespace reference for `lastAuthObserver` and the shared auth instance within each test.
Restore fetch, QR globals, Intl spies, storage, cookies, timers, console spies, and DOM state between tests.
Repeated imports must not accumulate `DOMContentLoaded` listeners and silently execute bootstrap twice.

Use a synthetic HTTPS jsdom origin where cookie and redirect behavior requires it; Jest environment comments do not configure Vitest.
Keep asynchronous failures observable and await persistence setup, observer handling, and session exchange.

Use Vitest's test-only `alias` seam for the two Firebase SDK modules and the relocated doubles.
Match the exact provider host and SDK filenames, with a version segment rather than a duplicated version literal.
Use absolute replacement paths derived from the configuration location.
Do not put test aliases in production Vite resolution or fetch Firebase during unit tests.
The browser's pinned SDK version remains a separate runtime dependency decision.

Use one V8 coverage producer and one LCOV artifact in `frontend/coverage/`.
Include all first-party SPA and static sources, including unimported scripts.
Exclude test support, generated schema types, and third-party vendor bundles; keep the SPA entrypoint and composition root measured.
With Vitest 4.1.12, external static sources need `coverage.allowExternal` and configuration-relative absolute include globs.
A plain `../static/js/**/*.js` include failed the installed provider's matching probe even with external coverage enabled.
Avoid widening the project root or including arbitrary sibling code to fix coverage.

Preserve the SPA floors separately: statements 79%, branches 70%, functions 74%, and lines 81%.
Native glob-scoped thresholds can retain those floors when the combined report also measures static code.
A combined percentage alone can conceal a SPA regression; Vitest includes glob-scoped files in its global total.
Do not lower floors or introduce exclusions to absorb a runner change.
Keep the existing SonarCloud changed-code gate independent of these local floors.

LCOV `SF` paths must resolve to original repository sources in the scanner checkout.
Use the native reporter's `projectRoot` option if path normalization is needed; do not add a report-rewriting script.
Reconcile the producer, upload, download, Sonar `needs`, and `sonar.javascript.lcov.reportPaths` together.
Retain missing-artifact failure and check source attribution and hit counts, not only artifact existence.
The existing invitation test executes source through `window.eval`; its passing assertions do not prove source coverage attribution.
An unexecuted first-party file must remain visible as uncovered, not disappear from the report.

## Security and cross-cutting gates

| Layer | Required preservation |
| --- | --- |
| Browser document policy | `config/_browser_security.py` owns enforced CSP and headers. Preserve script types, QR-before-auth ordering, same-origin static delivery, and the exact Firebase authority. A jsdom test does not enforce CSP; never enable `unsafe-eval`, inline scripts, or new CDN origins to satisfy it. |
| Public configuration shape | `identity_platform_client_config()` and Django `json_script` encode the existing config once. Preserve keys and parsing. Do not copy deployment settings, email admission policy, secrets, or browser configuration into Vite environment variables. |
| Authentication and authorization | Django CSRF middleware, `_parse_id_token`, Firebase audience/issuer/tenant/revocation checks, `IdentityPlatformBackend`, and session establishment remain authoritative. Preserve in-memory provider persistence before observer registration, post-exchange sign-out, MFA, and redirect safety assertions. Mock success must not substitute for server admission. |
| Invitation validation and persistence | Preserve fragment scrubbing before POST, the existing token bound, CSRF, same-origin credentials, rate limiting, service validation, and non-secret session references. Retain `private, no-store` and `no-referrer` responses. Do not move invitation policy or database ownership into JavaScript. |
| Errors and observability | Retained auth/invitation JSON responses are not the DRF `/api/v1` envelope. Keep fixed browser error copy and existing error-code branches. Preserve `shared.errors`, `shared.log_sanitize`, and shared audit at their current server boundaries; never expose raw provider text, tokens, or exception details. Do not force retained scripts through the SPA API client. |
| Environment and OS exposure | No new runtime binding is required. `config/_runtime_env.py`, `_env_manifest.py`, and `env-manifest.json` remain unchanged. Unit fixtures use synthetic credentials only. No real token, password, cookie, or TOTP secret enters argv, shell tracing, logs, LCOV, or artifacts. Preserve `SONAR_TOKEN` as a secret environment binding. |
| Supply chain and images | Keep `npm ci`, the committed lockfile, reviewed overrides, Dependabot ownership, OSV lockfile discovery, CodeQL, and pinned workflow actions. The Docker frontend stage remains build-only and uses `npm ci --ignore-scripts`; runtime ships no Node server. Test-only configuration must not require missing static sources when the image builds the SPA. |
| Quality ownership and failure | Update the existing closed ownership contract when legacy jobs disappear. `contract.py` owns shape checks and errors; the ADR guard owns blocking responsibility and `if`/`needs` reachability checks. No replacement parser, permissive fallback, advisory conversion, or duplicate path map is needed. |

## Workflow, extensibility, and evidence limits

The surviving SPA quality job can own both source sets using the existing package scripts.
Its lint steps must run independently of `inputs.skip_tests`.
Remove stale legacy job dependencies from Python tests and SonarCloud without dropping their lint prerequisite or coverage input.
Preserve the separate Playwright journeys, direct accessibility PR Gate, and built-image checks.
One toolchain does not mean one installation across isolated CI jobs, or one test runner for unit tests and browser journeys.

Root `make test` must execute the combined lane once.
Retain old local targets only as delegation to the same package scripts, without repeated aggregate execution.
Reconcile the nested platform Makefile, hooks, npm cache paths, Dependabot's npm entry, and the testing command matrix.
The platform's uv and Docker Dependabot entries remain in scope for their own ecosystems.
Reuse `test_make_lanes.py`, quality-ownership tests, existing browser tests, and the lint canary for relevant verification.
Changed guardrail files need matching ADR enforcement documentation; do not weaken checks or add an exception to make migration pass.

The extension seams are source-directory globs, scoped lint rules, test-only SDK aliases, and native coverage groups.
New static scripts and SDK-version updates must not require a second package, per-file CI wiring, copied mocks, or source copies.
Keep path resolution derived from configuration locations, not machine-specific checkout paths.
Do not broaden this change into all repository npm packages, a workspace framework, an auth SDK wrapper, or general test infrastructure.

At this baseline, the five Jest suites passed all 77 tests.
The existing invitation and accessibility-canary Vitest suites passed all eight tests; the full ADR guard also passed.
The ESLint outside-base probe failed as expected; the coverage probe distinguished relative and absolute external includes.
These are preflight observations, not proof of migrated tests, Sonar ingestion, container builds, or live Firebase journeys.
The existing hermetic Django-page journey explicitly leaves external-provider login and participant password changes to the deployed browser tier.
Do not describe mocked unit success as that deployed acceptance evidence.

## Tool references

- [ESLint configuration path resolution](https://eslint.org/docs/v9.x/use/configure/configuration-files#specifying-files-and-ignores)
- [Vitest 4 test-only aliases](https://v4.vitest.dev/config/alias)
- [Vitest 4 module reset behavior](https://v4.vitest.dev/api/vi#vi-resetmodules)
- [Vitest 4 coverage options and thresholds](https://v4.vitest.dev/config/coverage)
