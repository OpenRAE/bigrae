# Performance budget design (#717)

Design record for [issue #717](https://github.com/OpenRAE/bigrae/issues/717), UX-040, and UX-041.
[ADR-077](../adr/077-performance-budgets-use-a-playwright-lab-profile.md) records the decisions and their reasons.
The [preflight](performance-budget-preflight-717.md) records the constraints.
This document describes the measurement system that a later issue implements.
Source baseline: `48ef2bf08879954855ea631a6f7404f7a4b21a51`.

## Architecture

Paths are relative to `shifter/shifter_platform/` unless they start with `.github/`.

| Component | Responsibility | Owner |
| --- | --- | --- |
| Budget file | Holds each bundle limit and Core Web Vitals reference, with unit, rationale, and issue. | `frontend/` package |
| Budget admission check | Rejects invalid entries and unknown surfaces. | Frontend unit tests |
| Budget raise check | Compares the budget file with the trusted base. Fails a raise without a changed rationale and issue. | `scripts/adr_guard/` |
| Bundle check | `size-limit` with `@size-limit/file` and gzip. Reads SPA paths from `static/spa/.vite/manifest.json`. | SPA job in `.github/workflows/_quality.yml` |
| Vitals journeys | Data: ADR-055 matrix ID, route, actor, loaded-state oracle, tap target, key target. | `frontend/e2e/` |
| Vitals runner | Playwright test. Applies the CDP profile, injects `web-vitals`, runs 5 samples, compares medians. | `frontend/e2e/` |
| Harness | Disposable PostgreSQL and OpenFGA, seeded synthetic actors, Django server on loopback. | `scripts/run_openfga_integration.sh --browser` |
| Gate job | Runs the vitals runner on every PR. Feeds `PR Gate`. | `.github/workflows/deploy.yml` |

Interfaces:

- The bundle check and the vitals runner read the same budget file.
- The vitals journeys reference ADR-055 matrix IDs. They do not copy routes, actors, or oracles.
- The vitals runner writes one sanitized JSON record and one job summary table for each run.

Failure behavior:

- A failed sample fails the surface. There is no retry and no replacement sample.
- A missing budget entry, an unknown surface, or a missing built file fails the check.
- An asset response without gzip encoding fails the sample.
- Harness setup failure fails the job, and `PR Gate` fails.

## Data flow diagram

```mermaid
flowchart LR
  subgraph Runner["GitHub-hosted runner (trust boundary: CI job, contents: read)"]
    Repo[("Checked-out source and budget file")]
    Vite["Vite build"]
    Dist[("static/spa build and manifest")]
    SizeLimit["size-limit (gzip)"]
    Runner1["Playwright vitals runner"]
    Browser["Chromium with CDP throttling"]
    subgraph Loopback["Loopback boundary (127.0.0.1)"]
      Django["Django + WhiteNoise"]
      DB[("Job-local PostgreSQL")]
      FGA["Released OpenFGA"]
    end
    Session[("Private storage state files")]
    Record[("Sanitized JSON record")]
  end
  Summary["Job summary"]
  Artifact[("Nightly artifact, 90 days")]
  Gate["PR Gate"]

  Repo -->|"source"| Vite
  Vite -->|"hashed assets, manifest"| Dist
  Dist -->|"entry paths and files"| SizeLimit
  Repo -->|"limits"| SizeLimit
  SizeLimit -->|"pass or fail"| Gate
  Repo -->|"references, journeys"| Runner1
  Session -->|"synthetic session"| Runner1
  Runner1 -->|"profile, init script, taps, key presses"| Browser
  Browser -->|"HTTP with session cookie and CSRF"| Django
  Django -->|"queries"| DB
  Django -->|"authorization checks"| FGA
  Django -->|"gzip assets, API JSON"| Browser
  Browser -->|"LCP, INP, CLS values"| Runner1
  Runner1 -->|"numeric results"| Record
  Record -->|"table"| Summary
  Record -->|"nightly only"| Artifact
  Runner1 -->|"pass or fail"| Gate
```

## Sample sequence

```mermaid
sequenceDiagram
  participant R as Vitals runner
  participant C as Browser context
  participant D as Django on loopback
  R->>C: New context (412x823, DPR 1.75, touch, actor storage state)
  R->>C: CDP latency 562.5 ms, 188,743 B/s down, 86,400 B/s up, CPU 4x
  R->>C: Init script: web-vitals with reportAllChanges
  C->>D: GET surface route (fresh document)
  D-->>C: SPA host, gzip assets, API JSON
  R->>C: Wait for loaded-state oracle
  R->>C: Tap control, press key
  R->>C: Read last LCP, CLS, INP values
  R->>C: Close context
```

## Systems security engineering

| Asset | Boundary | Threat | Control | Verification |
| --- | --- | --- | --- | --- |
| Synthetic session cookies and CSRF tokens | Harness files to runner and browser | Disclosure through logs, argv, traces, or artifacts | Private storage-state files and teardown; no traces or screenshots uploaded; record holds numbers only | Record schema test; review of workflow artifact paths |
| CI job token | Workflow to GitHub | Write access abused by PR code | `contents: read`; no `pull_request_target`; no `id-token` | actionlint and zizmor on the workflow |
| Browser policy | Django to browser | CSP weakened to inject measurement code | Playwright init script; no CSP or template change; existing CSP guard fixture | CSP guard fixture fails on a violation |
| Authorization path | Browser to Django and OpenFGA | Mocked success hides real cost or bypasses policy | Real session, CSRF, and OpenFGA admission; participant actor only | Loaded-state oracle needs real API data |
| Measurement target | Runner to server | Requests sent to an arbitrary host | `resolvePrTarget()` loopback parser; no free-form URL | Existing Playwright config refusal |
| Budget integrity | PR to budget file | Silent raise of a limit or reference | Raise check against trusted base; CODEOWNERS review | Raise-check unit tests |
| Gate integrity | Job to `PR Gate` | Retry or optimistic aggregation hides a regression | Retries 0; median of 5; missing metric fails | Runner tests with controlled over-budget and missing-metric cases |
| Measurement data | Runner to third parties | Upload of page data to a public service | No Lighthouse CI upload; no external service | ADR-077 contract check |

Residual risks:

- Shared runners add variance. The tolerance absorbs it, and a real regression smaller than the tolerance can pass.
- The loopback server, debug mode, and small seed data do not match production latency or data volume.
- Lab results do not show field performance. RUM needs a separate ADR.

## Policy and architecture as code

- `docs/adr/index.yaml` registers ADR-077 and rules R1 to R8.
- The `adr-registry` check validates the `performance-budget-enforcement/v1` contract in ADR-077.
  A change to a profile value, tolerance, sampling rule, surface list, or security setting must change the contract and the validator together.
- The budget admission check, the raise check, and the CODEOWNERS entry are part of the gate implementation.
  Each executable check is registered against its ADR-077 rule when it exists.
- No exception is added to `docs/adr/exceptions.yaml`.
