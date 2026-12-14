# ADR-029: SPA cutover frontend stack, deployment, and API boundary

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

The Shifter portal migrates from server-rendered Django templates to a
single-page application. The SPA is React 18 with TypeScript, built by Vite, and
shipped as content-hashed static assets through Django's existing staticfiles
plus WhiteNoise manifest pipeline; the bundle is built at container-image build
time before collectstatic and is never committed. The client runtime uses React
Router v7 in library/data-router mode for route and URL state, and TanStack
Query v5 over a single typed fetch client for server state, caching,
invalidation, idempotent GET retry, and mutation no-retry policy. No Node SSR
meta-framework and no second server are introduced: the SPA is client-rendered
and served from the single Django origin, so there is exactly one session and
one CSRF posture. The SPA consumes the existing canonical DRF /api/v1/ surface
(NamespaceVersioning, the shared error envelope in shared/api/errors.py,
PageNumberPagination) and adds no parallel API. Browser auth stays
session-cookie based with the CSRF token sent as the X-CSRFToken header; shf\_
API tokens remain for programmatic clients only and are never placed in the
browser. Migration is phased per module and legacy Django template routes remain
until a module-specific issue explicitly retires them. Full design detail,
backend API gaps, and no-go criteria are in
docs/architecture/spa-cutover-architecture-1300.md. Governing issue: #1300.

## Rules

### ADR-029-R1

New SPA frontend code uses React plus TypeScript built by Vite, shipped as
content-hashed static assets via Django staticfiles/WhiteNoise (built at image
build, never committed to the repo). Do not introduce a Node SSR meta-framework,
a second server or origin, or an alternate bundler; a different frontend stack
requires a superseding ADR.

### ADR-029-R2

SPA data access goes only through the canonical DRF /api/v1/ surface -- no ad
hoc JSON routes and no legacy per-app /\*/api/ endpoints in SPA code paths. Do
not add csrf_exempt for session-authenticated browser calls: the browser sends
the session cookie plus the X-CSRFToken header. Do not place shf\_ API tokens in
the browser. Backend validation and domain behavior stay server-side; the SPA
must not duplicate backend validation rules.

### ADR-029-R3

Migration is phased. A legacy Django template route is retired only by a
module-specific issue that meets the retirement criteria in
docs/architecture/spa-cutover-architecture-1300.md. Frontend guardrails (the SPA
build, typecheck, lint, unit, and e2e CI jobs, and the SPA-to-/api/v1 boundary
check) land with the first SPA implementation change, not deferred after it.

### ADR-029-R4

SPA route state uses React Router v7 library/data-router mode, and server state
uses TanStack Query v5 layered over the single typed fetch client. Do not
introduce a parallel router, global server-state store, per-module fetch
wrapper, or framework/SSR mode without a superseding ADR. Router loaders stay
thin or omitted so cache invalidation remains owned by TanStack Query. Issue #2875
binds that client to the generated OpenAPI paths for each published major
through openapi-fetch. Operation types determine path, method, parameters, body
and response; arbitrary-path or caller-selected response-type escape hatches are
prohibited. Preserve centralized session/CSRF, request correlation, safe
ApiError conversion, path traversal checks, and bounded binary delivery as
described in docs/architecture/typed-openapi-client-preflight-2875.md.

## Enforcement

- agent-policy

## Evidence

- `docs/architecture/spa-cutover-architecture-1300.md`
- `docs/architecture/typed-openapi-client-preflight-2875.md`
- `docs/design/typed-openapi-client-design-2875.md`
- `docs/architecture/node-toolchain-boundary-3056.md`
- `docs/design/spa-design-system-foundation-1299.md`
- `docs/design/ctf-scoreboard-refresh-preflight-576.md`
- `docs/design/ctf-scoreboard-refresh-576.md`
