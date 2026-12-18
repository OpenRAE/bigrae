---
id: UX-040
title: "Core Web Vitals budgets"
status: DRAFT
type: NON_FUNCTIONAL
priority: SHOULD
created_at: 2026-05-09T04:38:58.951703Z
updated_at: 2026-12-17T00:00:00.000000Z
---

# UX-040: Core Web Vitals budgets

## Statement

Representative participant pages shall meet Core Web Vitals targets: Largest Contentful Paint ≤ 2.5 s, Interaction to Next Paint ≤ 200 ms, Cumulative Layout Shift ≤ 0.1. Targets shall be measured against the ADR-077 `mobile-slow-4g` lab profile. That profile has 562.5 ms latency, 1,474.56 Kbps download, 675 Kbps upload, 4x CPU slowdown, and a mid-tier mobile viewport. Continuous integration shall fail when a pull request regresses any of these metrics beyond a documented tolerance.

## Rationale

Core Web Vitals are the de-facto industry standard for perceived performance, used by Google in search ranking and by every modern performance tool. Treating them as enforceable budgets, not vibes, is what prevents the slow gradual decay typical of frontends without a perf gate.

## Traceability

- DOCUMENTS → ADR `ADR-077` (Performance budgets use a Playwright lab profile and committed budgets)
- DOCUMENTS → GITHUB_ISSUE `717` (ADR: performance budget enforcement (Core Web Vitals + bundle size))
