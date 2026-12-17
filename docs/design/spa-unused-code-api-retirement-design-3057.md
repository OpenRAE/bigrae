# Design: Unused SPA removal and CTF range-access retirement

Design record for [issue #3057](https://github.com/OpenRAE/bigrae/issues/3057).
This document supplements [the preflight note](spa-unused-code-api-retirement-preflight-3057.md) and [ADR-076](../adr/076-retire-ctf-range-access-pointer.md).

## Architecture

The change removes dead code from two layers:

1. Frontend SPA (`shifter/shifter_platform/frontend/src/`):
   - Delete unused files `components/ui/tooltip.tsx`, `features/administer/badges.tsx`, and `features/raes-image-registry/routes.ts`.
   - Delete `accountOriginLabel` from `features/administer/format.ts`; keep `formatTimestamp` and `titleCase`.
   - Delete `useRangeAccess` from `api/ctf.ts`, `useCtfParticipantAwards` from `api/ctfAdmin.ts`, and `CTF_EVENT_STATUSES` and `CtfRangeAccess` from `api/types.ts`.
2. Backend CTF API (`shifter/shifter_platform/ctf/`):
   - Unmount `range/access/` in `ctf/api/urls.py`.
   - Remove `ParticipantRangeAccessView` from `ctf/api/organizer/ranges.py` and `ctf/api/organizer/__init__.py`.
   - Remove `RangeAccessResponseSerializer` from `ctf/api/serializers/organizer_ops.py` and `ctf/api/serializers/__init__.py`.

Failure behavior: requests to `/api/v1/ctf/range/access/` fail closed with a Django 404 after middleware admission checks.
Live participant range access continues through `ParticipantRangeStatusView` and `useGuacamoleSession` (`/api/v1/mission-control/guacamole/*`).
No new service, abstraction, configuration, or database migration is added.

## Data flow diagram

```mermaid
flowchart LR
  Browser["Participant Browser (SPA)"]
  MW["Django Middleware (Session, CSRF, Account Boundary)"]
  Router["Django URL Resolver (config/api_urls.py)"]
  StatusView["ParticipantRangeStatusView (/api/v1/ctf/range/status/)"]
  GuacView["Mission Control Guacamole (/api/v1/mission-control/guacamole/*)"]
  NotFound["404 Not Found (/api/v1/ctf/range/access/ unmounted)"]

  Browser -->|"HTTPS request"| MW
  MW -->|"Authenticated request"| Router
  Router -->|"GET range status"| StatusView
  Router -->|"POST per-box session"| GuacView
  Router -->|"POST retired path"| NotFound
```

## Systems security engineering

| Asset / Surface | Trust Boundary | Threat | Control | Verification |
| --- | --- | --- | --- | --- |
| Retired `/api/v1/ctf/range/access/` route | Browser to Django URL resolver | Unintended route retention or reintroduction | Unmount route, record in `openapi/v1.retirements.json`, enforce via `oasdiff` | `test_retired_range_access_is_unroutable` and `api_contract --check` |
| Authorization surface inventory | OpenAPI to `identity_authorization_surfaces.json` | Drift between mounted routes and audited surfaces | Remove `ctf_range_access_create` row to match OpenAPI 1:1 | `tests/contracts/test_identity_authorization_surfaces.py` |
| Retained participant range & Guacamole routes | Middleware and DRF permission/scope checks | Regression in `CTF_PLAY_READ` or temporary-account admission | Preserve `ParticipantRangeStatusView`, `_PLAY_READ`, and `CTFAccountBoundaryMiddleware` | `tests/ctf/test_drf_api_token_access.py` and `test_temporary_range_access.py` |
| SPA error handling | `apiFetch` client | Raw HTML/body leakage on 404 | Existing `apiFetch` converts non-JSON responses to `ApiError` | `npm run test` and `npm run build` |

Residual risk: any external script still calling `POST /api/v1/ctf/range/access/` receives 404 and must migrate to the per-box Guacamole flow.

## Policy and contract alignment

- [ADR-076](../adr/076-retire-ctf-range-access-pointer.md) records the ADR-040-R2 retirement decision.
- `shifter/shifter_platform/openapi/v1.retirements.json` records `/api/v1/ctf/range/access/` under `ADR-076` and issue `3057`.
- `shifter/shifter_platform/openapi/v1.json` and `frontend/src/api/schema.d.ts` are regenerated via existing commands.
