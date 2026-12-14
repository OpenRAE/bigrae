# ADR-074: Retire RAES participant-runtime records

## Status

Accepted 2026-12-10. The maintainer approved removal in
[issue #3044](https://github.com/OpenRAE/bigrae/issues/3044).

## Context

No production code writes `RaesParticipantRuntimeRecord`.
Only tests use its write helpers. Mission Control returns an empty list
from its two record endpoints and `null` for its current-range projection.
The frontend uses that property only in fixtures and generated types.

The [participant-control design](../architecture/raes-participant-control-realization-envelope-1967.md)
for #1968 does not use this store. The #3044 assessment found no open work
that needs these records.

## Decision

Retire the record surface under ADR-040-R2:

- Remove the model, write helpers, validators, projections, and record-only constants.
- Drop the table with a Django `DeleteModel` migration.
- Remove both Mission Control list routes, their policies, and serializers.
- Remove `CurrentRangeResponse.raes_participant_runtime` and its projection call.
- Remove the record-specific tests and frontend fixture properties.

There are no deployed tenants and no backward-compatibility requirement.
Keep historical migrations intact. Retain the operation-record model and API.

The participant-runtime capability declarations in `shared/raes/worker_apparatus.py`,
`shared/raes/participant_access.py`, and `shared/raes/backend-manifest.json`
are a different concept. Keep them unchanged.
Paths in this paragraph are relative to `shifter/shifter_platform/`.

## API contract

The retired paths are:

- `/api/v1/mission-control/range/{request_id}/raes/participant-implementations/`
- `/api/v1/mission-control/range/{request_id}/raes/participant-runtimes/`

Record both paths and the response property in `openapi/v1.retirements.json`
under issue `3044` and `ADR-074`. Use the existing contract retirement gate.
Generated OpenAPI changes only by those removals and the two unreferenced
response schemas. Regenerate the TypeScript contract.

The maintainer also approved removal of provider-supplied `status_reason` from:

- `results[].payload.status_reason` in the retained operation-status list response.
- `raes_projection.status_reason` in the current-range response.

Both objects use dictionary schemas. These field removals therefore do not
change generated OpenAPI. This decision records them under ADR-040-R3.

Mark both authorization inventory rows as `retired` with `not-mounted` authority,
consistent with other retired rows. Preserve the historical baseline.

## Consequences and verification

Django no longer resolves either route. The current-range response omits the
property with and without an active range. The database no longer has the
participant-runtime record table; the operation-record table remains.
Focused regression tests cover these boundaries. Existing contract, authorization,
and operation API tests cover the retained behavior.

This change adds no runtime dependency, configuration, policy action, or service.
A future participant-runtime store needs a production writer and a separate decision.

## Summary

Under ADR-040-R2, issue #3044 retires the complete RAES participant-runtime
record surface: the Shared model and table, the write helpers, validators, and
projections, the two Mission Control list routes, and the current-range response
property. The participant-runtime capability declarations do not change. The
retained operation-status and current-range projections omit provider-supplied
status_reason.

## Scope

`shifter_platform`

## Rules

### ADR-074-R1

No code, route, serializer, schema, or frontend type restores the retired
participant-runtime record surface. openapi/v1.retirements.json records the
retired paths and property for issue #3044.

## Enforcement

- ci
- agent-policy

## Evidence

- `https://github.com/OpenRAE/bigrae/issues/3044`
- `docs/adr/074-retire-raes-participant-runtime-records.md`
- `docs/architecture/raes-participant-control-realization-envelope-1967.md`
- `shifter/shifter_platform/openapi/v1.retirements.json`
- `shifter/shifter_platform/tests/contracts/test_identity_authorization_surfaces.py`
- `shifter/shifter_platform/tests/shared/test_api_contract.py`
