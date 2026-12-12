# ADR-076: Retire CTF range access pointer

## Status

Accepted 2026-12-11. The maintainer approved removal in
[issue #3057](https://github.com/OpenRAE/bigrae/issues/3057).

## Context

`ParticipantRangeAccessView` serves `POST /api/v1/ctf/range/access/` (`ctf_range_access_create`).
It is the only operation in `openapi/v1.json` marked `deprecated`.
No first-party client calls it.
The per-box Guacamole flow through Mission Control supersedes it (#1740).
That flow uses `target_instances` from `ParticipantRangeStatusView` and `/api/v1/mission-control/guacamole/*`.

## Decision

Retire the obsolete range-access pointer under ADR-040-R2:

- Remove `POST /api/v1/ctf/range/access/` from `ctf/api/urls.py`.
- Remove `ParticipantRangeAccessView` and its `ctf.api.organizer` facade export.
- Remove `RangeAccessResponseSerializer` and its `ctf.api.serializers` facade export.
- Remove the `useRangeAccess` hook and `CtfRangeAccess` alias in the SPA.
- Remove the `ctf_range_access_create` test in `tests/ctf/test_drf_api_token_access.py`.
- Retain participant range status, VPN profiles, provisioning, lifecycle operations, and Mission Control Guacamole operations.

Do not replace the endpoint with a redirect, alias, or feature flag.

## API contract

The retired path is `/api/v1/ctf/range/access/`.

Record this path in `openapi/v1.retirements.json` under issue `3057` and `ADR-076`.
Regenerate `openapi/v1.json` and `frontend/src/api/schema.d.ts`.
Generated OpenAPI changes only by this path removal and the unreferenced `RangeAccessResponse` schema.
Remove the `ctf_range_access_create` HTTP row from `tests/contracts/identity_authorization_surfaces.json`.

## Consequences and verification

Django no longer resolves `/api/v1/ctf/range/access/`.
Existing API contract, authorization inventory, and token-access tests verify the boundary.
`manage.py api_contract --check --breaking-against <base>` verifies the retirement against the trusted baseline.
