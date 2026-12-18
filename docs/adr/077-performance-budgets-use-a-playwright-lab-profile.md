# ADR-077: Performance budgets use a Playwright lab profile and committed budgets

## Status

Accepted.

## Scope

`shifter_platform`

## Context

UX-040 sets Core Web Vitals targets for representative participant pages.
UX-041 sets JavaScript and CSS size budgets for each surface.
Both requirements need continuous integration (CI) enforcement.
No performance budget tooling exists.

The SPA is one Vite entry bundle (`inlineDynamicImports: true`).
At source commit `48ef2bf08`, its JavaScript was 1,527,214 bytes raw and 416,214 bytes gzip.
Production serves static assets through WhiteNoise `CompressedManifestStaticFilesStorage`.
The platform does not install the Brotli package, so WhiteNoise serves gzip.

Lab tools that only load a page cannot measure Interaction to Next Paint (INP).
INP needs real click, tap, or key press interactions ([INP](https://web.dev/articles/inp)).
Lighthouse CI collects page loads only, and its default assertion aggregation is `optimistic`.
Its authentication hook needs a second browser controller.
Its quick-start upload target makes reports public ([LHCI configuration](https://googlechrome.github.io/lighthouse-ci/docs/configuration.html)).
Lighthouse 12.0.0 removed performance budgets.

The Chrome DevTools "3G" preset adds 2,000 ms latency to each request.
Under that preset, a page that needs two serial requests cannot reach LCP 2.5 s.
The maintainer selected the Lighthouse mobile applied-throttling profile for issue #717.
UX-040 names that profile.

The [#717 preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/performance-budget-preflight-717.md)
records the constraints.
The [#717 design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/performance-budget-design-717.md)
records the architecture, data flows, and security analysis.

## Decision

Measure Core Web Vitals in the existing Playwright runner with Chromium and the Google `web-vitals` library.
Apply network and CPU throttling through the Chrome DevTools Protocol (CDP).
Measure bundles with `size-limit` and gzip, from the paths in the Vite manifest.
Keep all budgets in one committed budget file, with a rationale and an issue for each value.
Fail a pull request (PR) on a bundle over its limit or on a Core Web Vitals regression beyond tolerance.
CI evidence is synthetic lab evidence; it is not field conformance.

Governing issue: #717.

## Rules

### ADR-077-R1

The targets are LCP 2,500 ms, INP 200 ms, and CLS 0.1 for each registered participant surface.
CI produces synthetic lab evidence only.
A lab median is not the field seventy-fifth percentile ([Web Vitals](https://web.dev/articles/vitals)).
Do not claim field Core Web Vitals conformance from CI results.
Real-user monitoring (RUM) needs a separate ADR.
That ADR must decide the privacy, collection endpoint, and dedicated-deployment boundaries first.

### ADR-077-R2

Core Web Vitals use the existing frontend Playwright runner, the pinned Chromium build, and the pinned `web-vitals` standard build.
`web-vitals` is a development dependency only; it never enters the product bundle.
Inject it with the Playwright init-script API.

Do not change the Content Security Policy (CSP) or page templates for measurement.
Do not use the `web-vitals` attribution build, because attribution records page elements.
Lighthouse and Lighthouse CI are not gates.
Do not send measurement data to an external service.

### ADR-077-R3

The only profile is `mobile-slow-4g`, applied through CDP in each sample:

| Parameter | Value |
| --- | --- |
| `Network.emulateNetworkConditions` latency | 562.5 ms |
| Download throughput | 188,743 bytes/s (1,474.56 Kbps × 1024 / 8) |
| Upload throughput | 86,400 bytes/s (675 Kbps × 1024 / 8) |
| `Emulation.setCPUThrottlingRate` | 4 |
| Viewport | 412 × 823 CSS px, device scale factor 1.75 |
| Mobile and touch | `isMobile: true`, `hasTouch: true` |
| Cache | Cold: a new browser context for each sample |

These are the Lighthouse mobile applied-throttling values ([throttling](https://github.com/GoogleChrome/lighthouse/blob/main/docs/throttling.md)).
The lane serves SPA static assets through WhiteNoise with gzip, as production does.
A measured JavaScript or CSS response without `Content-Encoding: gzip` fails the sample.
Record the runner class, browser version, and tool versions with each result.
Known fidelity limits are the loopback server, Django debug mode, and small synthetic data sets.

### ADR-077-R4

Surface identity is the ADR-055 matrix ID in `frontend/e2e/a11y/matrix.ts`.
The registered participant surfaces are `ctf-participant-challenges`, `ctf-participant-challenge-detail`, `ctf-participant-scoreboard`, and `ctf-participant-inbox`.

Each sample loads a fresh document at the surface's route.
It waits for the surface's loaded-state oracle, not a heading that also shows while loading.
Then it taps one real control and presses one key on a real control.
Each interaction must change visible state and must not change server state.
LCP and CLS cover the load and the journey; INP covers the journey interactions.
Use `reportAllChanges: true` and take the last reported value at the end of the journey.

A matrix surface whose actor is a CTF participant must be measured or excluded with a reason in the budget file.
The budget file excludes `ctf-participant-challenges-list-layout` and `ctf-participant-challenges-table-layout`.
They render the same route, document, and bundle as `ctf-participant-challenges`.
A new unlisted participant surface fails, and a budget entry for an unknown matrix ID fails.

### ADR-077-R5

Each surface has 5 serial samples.
The result for each metric is the median of the 5 sample values.
Playwright retries are 0 for this lane.
A missing, negative, or non-finite metric, a failed oracle, a redirect, or an API error fails the surface.
Do not drop or replace a failed sample.

The PR fails when a median is more than its committed reference plus its tolerance:

| Metric | Tolerance |
| --- | --- |
| LCP | The larger of 10% of the reference and 200 ms |
| INP | The larger of 20% of the reference and 40 ms |
| CLS | 0.02 |

The tolerance absorbs run-to-run variance on shared CI runners.
A reference above its absolute target is reported in every run.
UX-040 is not met while any reference is above its target.
The initial reference is the median from the enrollment run in the implementing PR.

### ADR-077-R6

The UX-041 bundle surfaces are the SPA and each retained Django page asset.
The SPA cost is the entry JavaScript chunk and its static imports, plus the entry CSS files.
Every SPA route carries this full cost; do not divide a shared bundle by route.
A future dynamic import gets its own interaction-loaded budget entry.
Each file under `static/js/` and `static/css/`, including `static/js/vendor/`, has its own limit.

`size-limit` with `@size-limit/file` and `gzip: true` measures the built files.
The configuration takes SPA paths from the Vite manifest, not from guessed hashed names.
A missing file or a size over the limit fails the PR.
Initial limits are the enrollment gzip size rounded up to the next KiB.
The SPA JavaScript entry gets 5 KiB more; every other entry gets 1 KiB more.

### ADR-077-R7

One committed budget file holds every bundle limit and Core Web Vitals reference.
Each value has a unit, a rationale, and an issue reference.
The file is validated on admission.

Duplicate IDs, unknown units, non-finite values, and unknown surfaces fail.
A bundle limit must be more than 0.
A Core Web Vitals reference must be 0 or more, because a CLS median of 0 is a valid measurement.
A raised limit or reference needs a changed rationale and issue in the same change.
A CI check compares the file with the trusted base revision to enforce this.
CODEOWNERS review applies to the budget file.

Never update a value automatically after a failure.
A lowered value needs no rationale.
A tool or browser upgrade that moves a result beyond tolerance fails like other changes.

### ADR-077-R8

A dedicated `deploy.yml` job runs the Core Web Vitals lane on every PR and feeds `PR Gate` directly.
It has no path-based skip.
The bundle check runs in the existing SPA job after the Vite build.
A nightly run on `dev` and an on-demand run use the same profile, surfaces, and budget file.
On-demand runs use the loopback harness only; this ADR approves no deployed target.

Each run writes a sanitized numeric JSON record and a job summary table.
The record holds the surface ID, metric, unit, samples, median, reference, tolerance, and profile ID.
It also holds the runner class, browser version, tool versions, and commit.
The nightly run uploads its record as an artifact with 90-day retention; the series of records is the trend.
No dashboard service is added.

The PR author reads the PR summary.
The budget-file CODEOWNER reviews budget changes.
The `.github/workflows/**` CODEOWNER triages nightly failures.

The lane keeps the ADR-055-R7 boundaries.
These are `contents: read`, normal session, CSRF, and OpenFGA admission, and no CSP relaxation.
They also exclude a free-form target URL.
Traces, screenshots, DOM, storage state, cookies, tokens, and full URLs never enter logs or artifacts.

## Interface contract

```json
{
  "kind": "performance-budget-enforcement/v1",
  "targets": {
    "lcp_ms": 2500,
    "inp_ms": 200,
    "cls": 0.1,
    "evidence": "synthetic-lab",
    "field_conformance_claim": false
  },
  "toolchain": {
    "runner": "playwright",
    "browser": "chromium",
    "vitals_library": "web-vitals",
    "throttling": "applied-cdp",
    "bundle_tool": "size-limit",
    "bundle_plugin": "@size-limit/file",
    "lighthouse_gate": false,
    "external_service": false
  },
  "profile": {
    "id": "mobile-slow-4g",
    "latency_ms": 562.5,
    "download_bytes_per_second": 188743,
    "upload_bytes_per_second": 86400,
    "cpu_slowdown": 4,
    "viewport_width": 412,
    "viewport_height": 823,
    "device_scale_factor": 1.75,
    "is_mobile": true,
    "has_touch": true,
    "cache": "cold-per-sample",
    "static_delivery": "whitenoise-gzip"
  },
  "sampling": {
    "samples_per_surface": 5,
    "aggregation": "median",
    "retries": 0,
    "execution": "serial",
    "missing_or_non_finite_metric": "fail"
  },
  "regression": {
    "comparison": "committed-reference",
    "lcp_tolerance_percent": 10,
    "lcp_tolerance_floor_ms": 200,
    "inp_tolerance_percent": 20,
    "inp_tolerance_floor_ms": 40,
    "cls_tolerance": 0.02,
    "absolute_target_on_pr": "report"
  },
  "coverage": {
    "surface_identity": "adr-055-matrix-id",
    "new_participant_surface": "fail-until-measured-or-excluded",
    "stale_reference": "fail",
    "participant_surfaces": [
      "ctf-participant-challenges",
      "ctf-participant-challenge-detail",
      "ctf-participant-scoreboard",
      "ctf-participant-inbox"
    ]
  },
  "bundles": {
    "compression": "gzip",
    "paths": "vite-manifest",
    "spa_cost": "entry-js-and-css-per-spa-route",
    "retained_django_assets": "per-first-party-file",
    "over_limit": "fail"
  },
  "budget_changes": {
    "registry": "single-committed-budget-file",
    "admission": "positive-limits-non-negative-references",
    "raise": "rationale-and-issue-in-same-change",
    "review": "codeowner"
  },
  "cadence": {
    "pull_request": "every-pr-dedicated-pr-gate-job",
    "nightly": "same-definitions-on-dev",
    "on_demand": "same-runner-loopback-only"
  },
  "evidence": {
    "record": "sanitized-numeric-json",
    "pull_request": "job-summary",
    "nightly_retention_days": 90,
    "dashboard_service": false
  },
  "security": {
    "pr_permissions": "contents-read",
    "normal_auth_boundaries": true,
    "csp_relaxation": false,
    "free_form_target_url": false,
    "sensitive_artifacts": false
  }
}
```

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/OpenRAE/bigrae/issues/717`
- `docs/requirements/UX-040/requirement.md`
- `docs/requirements/UX-041/requirement.md`
- `docs/architecture/performance-budget-preflight-717.md`
- `docs/architecture/performance-budget-design-717.md`
- `https://web.dev/articles/vitals`
- `https://web.dev/articles/inp`
- `https://web.dev/articles/lab-and-field-data-differences`
- `https://github.com/GoogleChrome/web-vitals`
- `https://github.com/GoogleChrome/lighthouse/blob/main/docs/throttling.md`
- `https://googlechrome.github.io/lighthouse-ci/docs/configuration.html`
- `https://github.com/ai/size-limit`
- `https://vite.dev/guide/backend-integration`
- `shifter/shifter_platform/frontend/vite.config.ts`
- `shifter/shifter_platform/frontend/playwright.config.ts`
- `shifter/shifter_platform/frontend/e2e/a11y/matrix.ts`
- `shifter/shifter_platform/config/settings.py`
- `.github/workflows/deploy.yml`
- `.github/workflows/_quality.yml`
