# ADR-073: Retire RAES participant-runtime records

## Status

Accepted 2026-12-10. The maintainer approved the removal in
[issue #3044](https://github.com/OpenRAE/bigrae/issues/3044).

## Context

Issues #1288 and #1289 added the RAES participant-runtime record store and
its write helpers, validators, and read projections. Mission Control exposes
two list routes and the `raes_participant_runtime` property of the current-range
response. No production code writes a record. Only tests call the writers.
The frontend uses the property only in test fixtures and generated types.

The [participant-control design](../architecture/raes-participant-control-realization-envelope-1967.md)
for #1968 does not permit control data in this store. The #3044 assessment
found no active implementation that needs the records. The open program
checklist in #1319 still cites #1288–#1290. Its latest checkpoint identifies
separate remaining work and names no new consumer of this store. The open
documentation issue #3050 cites the history of the ACES routes.

## Decision

Retire the complete record surface under ADR-040-R2:

- The `RaesParticipantRuntimeRecord` model and its table. A `DeleteModel`
  migration drops the table. No compatibility path stays (ADR-024-R1).
- The write helpers, payload validators, read projections, and record-only
  contract constants.
- The participant-runtime projection in `shared/raes/presentation.py`.
- The two list routes, their operation policies, and their serializers.
- The `CurrentRangeResponse.raes_participant_runtime` property.

The RAES participant-runtime capability declarations in
`shared/raes/worker_apparatus.py`, `shared/raes/participant_access.py`, and
`shared/raes/backend-manifest.json` are a different concept. They do not
change.

## API contract

The retired paths are:

- `/api/v1/mission-control/range/{request_id}/raes/participant-implementations/`
- `/api/v1/mission-control/range/{request_id}/raes/participant-runtimes/`

One issue 3044 entry in `openapi/v1.retirements.json` records both paths and
the `CurrentRangeResponse` property. The generated `openapi/v1.json` loses
only these elements and the `RaesParticipantRuntimeRecord` and
`RaesParticipantRuntimeRecordListResponse` schemas.

## Consequences

The former routes return HTTP 404. The current-range response omits the
property. A future participant-runtime store needs its own decision and a
production writer.

## Implementation design

Paths in this section are relative to `shifter/shifter_platform/` unless
specified. The issue assessment and the #1967 design select removal. Adding a
writer would add a store that has no production owner or consumer.

### Runtime and authorization

| Boundary | Decision |
| --- | --- |
| Shared persistence | Remove the model from `shared/models.py`. Remove `shared/raes/participant_runtime.py` and `shared/schemas/raes_participant_runtime.py`. This removes the implementation, runtime, behavior-history, and evidence record kinds together. |
| Shared reads | Remove `shared/raes/participant_runtime_projections.py`. Remove the participant projection, its reducers, and its access-channel types and constants from `shared/raes/presentation.py`. Remove `PARTICIPANT_RECORD_KIND_TO_CONTRACT_VERSIONS` and `SHIFTER_SUPPORTED_PARTICIPANT_RUNTIME_PROFILES` from `shared/raes/contracts.py`. |
| Mission Control routing | Remove both URL patterns in `mission_control/api/urls.py`, the view exports in `mission_control/api/views.py`, and `mission_control/api/raes_participant.py`. Django returns its normal unmatched-route 404. This applies even to the range owner and requires no authentication, object lookup, or response body from either retired view. |
| Mission Control response | In `mission_control/api/ranges.py`, omit the property for both the active-range and no-range responses. Remove the projection call. In `mission_control/api/serializers.py`, remove the field, the two record response serializers, the record query serializer, and their exports. |
| Authorization inventory | Remove the two operation IDs from `mission_control/api/operation_policy.py`. Set the corresponding GET rows in `tests/contracts/identity_authorization_surfaces.json` to `retired` with the inventory's `not-mounted` authority, as other retired rows use, and reduce `current_operation_count` by two. Keep the historical baseline. |

The current-range read keeps this flow across the browser, application, and
database boundaries:

```text
Browser or API client
  -> Django v1 router -> MissionControlReadAPIView -> CurrentRangeView

CurrentRangeView
  -> CMS range service -> authorized range selection
     No range: return the no-range response
     Active range: call the Shared operation projection for redacted records
                   and return the active-range response

Former list URL -> Django v1 router -> 404
```

Reuse `MissionControlReadAPIView` in `mission_control/api/_base.py` and
`authenticated_credential` in `shared/api/principals.py`. Keep
`cms.services.get_active_range` and `get_range_by_request_id`, implemented in
`cms/services/_range_queries.py`, at the current authorization boundary.
Keep `mission_control/utils.py::build_connection_urls` and the existing lease,
VPN, and scenario-name readers. Retained operation endpoints use
`mission_control/api/raes.py` and `shared/raes/projections.py`. The `raes_projection`
field keeps `shared/raes/presentation.py::build_range_raes_projection`.

Keep `shared/schemas/_raes_validation.py` and `shared/schemas/raes_operation.py`
for operation records, including the shared digest and validation errors.
Remove the retired exception example from `_raes_validation.py`.
Use the existing DRF error handler in `shared/api/errors.py` for retained views.

Retirement adds no logging, audit, configuration, policy action, or dependency.
Existing logging uses `shared/log_sanitize.py` and the module logger in `ranges.py`.
The capability declarations listed above keep their existing configuration.
The existing `.importlinter` and `scripts/check_layer_imports/layer_imports.yaml`
rules cover the remaining dependencies (paths relative to the repository root).

### Database

Append one Django `DeleteModel` migration after the current Shared leaf
`0033_retire_model_access_scopes`. Recheck the leaf before implementation.
Drop `shared_raes_participant_runtime_record` and its indexes and constraints.
The model has scalar correlation keys. There is no dependent foreign key or
data transfer. Delete any rows in the table with the table itself.

Keep `0008_raes_hard_cutover` and `0009_raes_hard_cutover_cleanup` intact.

There are no deployed tenants, and the change keeps no backward
compatibility. The existing migration Job applies the migration.

### Contract artifacts

Add one issue `3044` entry with `adr` set to `ADR-073`, both full paths in
`paths`, and `{ "schema": "CurrentRangeResponse", "property": "raes_participant_runtime" }`
in `response_schema_properties`. Keep prior entries.
Reuse `shared/api/contract.py::apply_accepted_retirements` and the existing
`config/management/commands/api_contract.py` command. The helper projects those exact paths and
the property out of the trusted baseline and rejects their reintroduction.
The two unreferenced response components disappear from generated OpenAPI.
The repository uses the existing retirement metadata and compatibility gate.

Generate OpenAPI with `manage.py api_contract` and generate TypeScript with
`frontend/package.json` script `gen:api`. Keep `npm run typecheck` as the
consumer check. Remove obsolete fixture members from `frontend/src/api/mission-control.test.tsx`
and the following tests under `frontend/src/features/mission-control/`:

- `RangeDashboardPage.test.tsx`
- `RangeDetailPage.test.tsx`
- `TerminalWorkspacePage.test.tsx`

Keep `frontend/src/api/mission-control.ts::useCurrentRange` and its request,
polling, and cache behavior. Keep the generated `CurrentRangeResponse` import
through `frontend/src/api/types.ts`.

### Verification

- Run the issue search for removed symbols. Classify the exact retirement
  metadata, retired authorization inventory rows, and migration-only history
  as historical evidence. Exclude old migrations and the new deletion migration
  from the live-code search. The test in `tests/test_raes_cutover_migrations.py`
  uses historical app state to check the intermediate schema. Its fixture
  returns the database to the latest leaf. Preserve this test and its literals.
  The live code, record tests, and generated clients must have zero matches.
- Delete the participant-specific Mission Control, Shared RAES, and Shared
  schema tests. Remove sidecar seeds and assertions from `test_range_api.py`
  and `test_raes_api.py`. Remove the obsolete response fixture member from
  `test_api_token_access.py`. Keep their operation and authorization coverage.
- Use the Django test client with an authorized range owner. Check response
  key absence with and without an active range. Check 404 for both former
  URLs with the real request ID. Retain the operation API success and denial
  tests. For committed negative checks, derive the retired paths and property
  from the exact entry after checking that entry. Run the affected Mission
  Control and SPA tests.
- Run the new migration against a disposable migrated PostgreSQL database.
  Check that the exact table is gone and the operation-record table still
  exists. Run `manage.py makemigrations shared --check --dry-run` against that
  database. Run the existing historical cutover test to check its cleanup.
- Run `manage.py api_contract --check` and `manage.py api_contract --breaking-against origin/dev`.
  Run `tests/shared/test_api_contract.py` and the authorization inventory test
  in `tests/contracts/test_identity_authorization_surfaces.py`. Check that one
  entry has issue `3044`, ADR `ADR-073`, exactly the two paths, and exactly the
  named response property. The generic contract tests alone do not prove this.
- Compare parsed OpenAPI to `origin/dev`. Remove only the two paths, the named property and
  its `required` entry, and the two named schemas from the baseline. The
  result must equal the candidate. Verify the three capability files against
  the same baseline.
- Prove the checks detect regressions with targeted mutations. Restore one
  retired route or property in contract input and confirm rejection. Return
  the retired property as `null` in one current-range branch and confirm the
  client proof fails. Omit the deletion operation and confirm the schema and
  table checks fail.
- Run `python3 scripts/adr_guard/adr_guard.py --all --level ci` from the root.
  Run `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run lint-imports --config ../../.importlinter` from the platform directory.
  Use targeted tests locally and the existing CI suite for full coverage.
