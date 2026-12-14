# ADR-040: The versioned platform API is published from DRF with fail-closed compatibility gates

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

The canonical DRF /api/v1/ surface is published as deterministic committed
OpenAPI JSON generated from runtime URL routing, serializers, permissions, and
drf-spectacular annotations. Runtime DRF remains the authoring source and the
committed artifact is the downstream consumer contract; frontend and other
generated types derive from that artifact. Schema generation fails on warnings
or graceful fallbacks, drift compares runtime generation with the artifact, and
breaking-change analysis compares the proposal with a trusted base-branch
artifact or immutable major snapshot that the same change cannot rewrite.
Backward-compatible evolution remains in v1; ordinary consumer-breaking changes
require a parallel /api/v2/, aligned major metadata, and a machine-verifiable
migration note while v1 remains available for its migration window. A separately
accepted ADR may retire a complete product surface without preserving that
product under another API major. Authentication, application scopes, CSRF
conditions, pagination, and the shared sanitized error envelope are represented
from their existing canonical implementations rather than duplicated in
schema-only policy.

## Rules

### ADR-040-R1

The committed OpenAPI artifact MUST be generated deterministically from
config/api_urls.py, config/\_drf_settings.py, the included DRF
views/serializers, and drf-spectacular annotations. Hand-maintained OpenAPI,
frontend types as the source, schema-only copies of runtime validators, and
publication with any generator warning, unresolved serializer, fallback
operation, operation-id collision, or OpenAPI validation error are prohibited.

### ADR-040-R2

CI MUST fail on runtime-to-artifact drift and on consumer-breaking differences
from a trusted base-branch artifact or immutable per-major snapshot unless a
separately accepted ADR explicitly retires the complete affected product
surface. The compatibility oracle cannot be refreshed by the same proposed
change; compatibility semantics live in a pinned OpenAPI-aware checker or
package-local code rather than workflow YAML/shell. An ordinary break requires a
parallel URL major, aligned NamespaceVersioning/settings/schema metadata, and a
machine-verifiable migration note; a label, commit message, info.version-only
edit, or overwritten baseline is insufficient.

### ADR-040-R3

Within /api/v1/, additions are limited to new independent operations, optional
request inputs, optional response object fields, wider accepted requests, and
non-semantic documentation. Removed/renamed wire elements; newly required or
narrowed inputs; wider, optional, nullable, or new closed-union response
possibilities; changed status/media/pagination/error/operation-id semantics;
tightened auth/role/scope; and behavior-changing defaults are breaking and
require /api/v2/ plus migration evidence, except when a separately accepted ADR
removes the complete product surface rather than evolving it.

### ADR-040-R4

The contract MUST truthfully reuse and describe the existing security and
response boundaries: fail-closed shf\_ bearer authentication, same-origin
session authentication with CSRF on unsafe methods, exact application scopes
from shared.api_tokens (never fictitious OAuth2 or wildcard scopes), existing
per-app actor/role permissions, PageNumberPagination, and the sanitized
shared.api.errors envelope. Generation uses test settings and no live data,
credentials, cloud access, secret values, or sensitive process argv; deliberate
non-JSON operations declare their actual media and statuses.

## Enforcement

- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1329`
- [`/api/v1/` OpenAPI Contract Publication Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/openapi-contract-publication-preflight-1329.md)
- `docs/architecture/spa-cutover-architecture-1300.md`
- `shifter/shifter_platform/config/api_urls.py`
- `shifter/shifter_platform/config/_drf_settings.py`
- `shifter/shifter_platform/shared/api/errors.py`
- `shifter/shifter_platform/shared/api/schema.py`
- `shifter/shifter_platform/shared/api_tokens/authentication.py`
- `shifter/shifter_platform/shared/api_tokens/scopes.py`
- `shifter/shifter_platform/shared/api/contract.py`
- `shifter/shifter_platform/config/management/commands/api_contract.py`
- `shifter/shifter_platform/openapi/v1.json`
- `shifter/shifter_platform/frontend/src/api/schema.d.ts`
- `shifter/shifter_platform/config/api_v2_urls.py`
- `shifter/shifter_platform/openapi/v2.json`
- `shifter/shifter_platform/openapi/v2.migration.json`
- `shifter/shifter_platform/frontend/src/api/schema-v2.d.ts`
- `shifter/shifter_platform/tests/shared/test_api_contract_majors.py`
- `docs/architecture/communication-target-discovery-design-3076.md`
- `docs/design/typed-openapi-client-design-2875.md`
- `shifter/shifter_platform/cms/api/urls_v2.py`
- `shifter/shifter_platform/frontend/scripts/generate-api-types.mjs`
- `docs/architecture/api-versioning-policy.md`
- `.github/workflows/_quality.yml`
