# `/api/v1/` versioning and compatibility policy

Status: active

Issue: [#1329](https://github.com/Brad-Edwards/bigrae/issues/1329)

Governing decision: [ADR-040](../adr/index.yaml)

This policy defines what may change inside `/api/v1/`, what forces a new major,
and how continuous integration enforces both. It is the operator-facing summary
of ADR-040; the architecture rationale lives in
[the publication preflight note](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/openapi-contract-publication-preflight-1329.md).

## Source of truth

The runtime Django REST Framework surface is the authoring source: URL routing
in `config/api_urls.py`, the DRF views and serializers, permission classes, and
drf-spectacular annotations. The committed OpenAPI artifact at
`shifter/shifter_platform/openapi/v1.json` is generated from that surface and is
the contract downstream consumers code against. Generate one single-page
application declaration for each major from that artifact:
`frontend/src/api/schema.d.ts` and `frontend/src/api/schema-v2.d.ts`.
`npm run gen:types` runs `frontend/scripts/generate-api-types.mjs`, which types a `binary` field as `Blob`.
The SPA client (`frontend/src/api/client.ts`) uses these declarations to check the path, method, parameters, and body of each call.
Feature API modules can expose aliases of the generated types.

Use the production URL configuration for contract generation. Standalone URL
configurations can serve focused route tests.

Regenerate the artifact and derived types after an API change.
Run either command group from the repository root.

```bash
# Backend artifact (also validates and fails on any warning).
cd shifter/shifter_platform
uv run python manage.py api_contract
```

```bash
# Artifact plus the SPA TypeScript projection.
cd shifter/shifter_platform/frontend
npm run gen:api
```

## What `v1` means

`v1` is the public API major carried in the URL. It is not the Django package
version, the frontend package version, or the OpenAPI document patch version.
The URL namespace, `NamespaceVersioning`, `ALLOWED_VERSIONS`, the schema
`info.version`, and the committed artifact path all agree on that major.

## Backward-compatible changes (stay in `v1`)

These are additive and safe for existing consumers:

- a new path or operation that does not affect existing operations;
- a new optional request parameter or optional request-body property;
- a new optional response field (consumers must tolerate unknown fields);
- a wider set of accepted request values that preserves prior meanings;
- documentation, descriptions, examples, and deprecation markers that do not
  change machine-readable behavior.

## Breaking changes

These break an existing consumer and are prohibited in `v1`:

- removing or renaming a path, operation, parameter, request field, response
  field, component, or security scheme;
- making an input required, narrowing accepted input, or changing a parameter's
  location or serialization;
- widening a response type or making a response field optional or nullable;
- adding a value to a closed response union or changing a field's meaning or units;
- changing success or error status codes, media types, pagination shape, the
  error-envelope shape, stable error codes, or operation identifiers;
- changing an operation from public to authenticated, removing an authentication
  alternative, or tightening a role or scope requirement;
- changing a default in a way that alters behavior for an omitted input.

A breaking change normally ships as a parallel `/api/v2/` surface with aligned
version metadata and a migration note. The existing `/api/v1/` stays available
through its documented migration window. A separately accepted ADR may remove a complete product surface without retaining that product in another major.
Before comparison, an exact retirement manifest projects only those paths and response properties from the trusted baseline.

Correcting an inaccurate published schema is still a compatibility change for clients that coded against it.
Resolve generator inaccuracies before the first publication.
A later correction is not routine drift.

A narrowly justified exception belongs in `docs/adr/exceptions.yaml` with an
owner, an expiry, the affected surface, and migration evidence. A pull-request
label, a commit-message token, or an `info.version` edit alone does not
authorize a break.

## Published majors

`/api/v2/` holds only the operations whose v1 contract changed. Every other operation stays in v1.
The first v2 operations are the two communication target discovery routes (#3076).
The tenant pack upload and the challenge file upload are also in v2 (#2875).
Their v1 request schema states the file as a `uri` string, which the server never accepted. The v2 schema states a binary multipart file.

`config/api_v2_urls.py` mounts v2 in the `v2` namespace. `ctf/api/urls_v2.py` holds its CTF routes, and `cms/api/urls_v2.py` holds its CMS routes. `openapi/v2.json` is its committed artifact.
v2 generation applies `SPECTACULAR_V2_SETTINGS` (`COMPONENT_SPLIT_REQUEST`), so request and response components are separate. v1 keeps the shared components it was published with.
`openapi/v2.migration.json` names each v2 operation once, the v1 operation that it replaces, and the change.
`manage.py api_contract --check --major v2` fails when an operation, a replaced v1 operation, or a change summary is missing.

## Continuous integration gates

The `API contract (shifter_platform)` job in `.github/workflows/_quality.yml`
runs on every pull request that touches the platform:

- **Drift gate.** For each published major, a fresh, hermetic generation must match the committed
  artifact byte for byte (`manage.py api_contract --check`, and `--major v2`). Generation fails on
  any warning, unresolved serializer, operation-id collision, or invalid
  document, so a graceful-fallback schema can never be published.
- **Single-page-application types gate.** Regenerating `schema.d.ts` and
  `schema-v2.d.ts` from the committed artifacts (`npm run gen:types`) must
  produce no change, so the published contract and the shipped types cannot diverge.
- **Breaking-change gate.** A pinned, checksum-verified OpenAPI checker (`oasdiff`) compares the committed artifact with the base branch's published artifact.
  The trusted base commit supplies that artifact. The same pull request cannot rewrite it. A consumer-breaking change to `v1` fails the build
  unless an accepted exception covers the exact change. Whole-feature retirements
  use retirement metadata.

Issue #3038 records one schema correction in `docs/adr/exceptions.yaml`.
The v1 range scope listing already returns `null` for owners without a Django user ID.
The comparator accepts only the new nullable `owner_id` in the listing's 200 response.
Clients that use generated types must regenerate them to accept an integer or `null`.

## Scope of the current contract

The committed `v1` artifact includes bootstrap, dashboard, account administration, CMS, Mission Control, and CTF operations.
`config/api_urls.py` mounts `config.account_admin_urls` before the other domain includes.
CTF routes are mounted in `config/api_urls.py` and appear in `openapi/v1.json` under `shifter/shifter_platform/`.
The earlier CTF exclusion pending [#1372](https://github.com/Brad-Edwards/bigrae/issues/1372) no longer describes the generated artifact.

Schema generation filters the mounted runtime surface.
The artifact therefore does not establish a complete runtime route inventory.
Exclusion from generation does not remove a runtime route or change its behavior.
