# Unused SPA code and CTF API retirement boundaries

Architecture preflight for [issue #3057](https://github.com/OpenRAE/bigrae/issues/3057).
Diataxis purpose: explanation. Source revision: `52ccfc87a`, 2026-12-11.
This document records design constraints, not an implementation plan or delivery evidence.
The issue has no attached requirement UID.

## Decision and retirement authority

Remove the listed unused SPA code without replacing it.
Retire only the obsolete CTF range-access pointer, not participant range access itself.
The retained flow already supports per-box SSH and RDP through Mission Control.
No new service, contract, exception hierarchy, validation layer, or workflow is needed.

[ADR-040](../architecture/api-versioning-policy.md) requires a separately accepted ADR for this retirement.
No accepted decision naming this operation was found in the issue thread, ADR registry, or retirement manifest.
The delivery must record that decision and its exact scope before claiming compliance.
This preflight does not assert acceptance or establish that external consumers do not exist.
An unused first-party hook and a deprecation annotation alone do not authorize a published API break.

The proposed retirement decision is:

- Remove `/api/v1/ctf/range/access/` and its sole operation, `ctf_range_access_create`.
- Remove `ParticipantRangeAccessView` and the response-only `RangeAccessResponseSerializer`.
- Remove their facade imports and `__all__` entries in both CTF API packages.
- Preserve range status, VPN profiles, provisioning, lifecycle operations, and all Mission Control Guacamole operations.
- Record issue `3057`, the accepted retirement ADR, and the exact path in `openapi/v1.retirements.json`.

The endpoint has no request serializer or domain writer to retire.
Its POST returns a pointer without the instance UUID needed to open a target.
Do not replace it with a redirect, alias, 410 view, feature flag, or parallel API major.
The issue requires the route and view to disappear.
Existing middleware may still deny a request before URL resolution; that does not mean the operation remains mounted.

## Removal boundaries verified against the repository

All paths below are relative to `shifter/shifter_platform/` unless stated otherwise.

| Candidate | Boundary and surviving owner |
| --- | --- |
| `frontend/src/components/ui/tooltip.tsx` | No importing module was found in source or browser tests. Remove the unused wrapper, not `radix-ui`, which supplies other UI primitives. Do not remove tooltips implemented elsewhere. |
| `frontend/src/features/administer/badges.tsx` | No caller was found. Scenario Editor's `./badges` is a different, retained module. Similar names do not establish shared ownership. |
| `frontend/src/features/administer/format.ts::accountOriginLabel` | Its only caller is the unused badge module. Keep the module's `formatTimestamp` re-export: `AuditPage.tsx` imports it. `frontend/src/lib/format.ts` remains the shared formatter. |
| `frontend/src/features/raes-image-registry/routes.ts` | Neither router nor navigation imports it. Keep the live route literals in `frontend/src/router.tsx` and `frontend/src/app/nav.ts`. Keep the page and the base/deep-link host routes in `config/urls.py`. |
| `frontend/src/api/ctf.ts::useRangeAccess` | No caller was found. Its `CtfRangeAccess` import and the alias in `api/types.ts` become obsolete when the generated `RangeAccessResponse` component disappears. Do not hand-maintain an orphan replacement type. |
| `frontend/src/api/ctfAdmin.ts::useCtfParticipantAwards` | Remove the unused hook and its now-unused `CtfAwardListResponse` import. The awards API, serializers, and grant/revoke hooks remain. `ctfKeys.awards` still participates in mutation invalidation. An unused type alias is not a reason to retire its public schema. |
| `frontend/src/api/types.ts::CTF_EVENT_STATUSES` | Remove this unused UI constant only. Backend event enums, model validation, lifecycle services, other frontend choice lists, and generated status types remain authoritative in their existing roles. |

TypeScript's `noUnusedLocals` and ESLint's unused-variable rule apply after removal.
Other exports can be used inside their own modules; a Knip export finding is not proof of dead behavior.
Do not create a replacement route registry, formatting layer, status enum, or generic hook factory.

## Cross-cutting layers and canonical incumbents

| Layer | Required design boundary |
| --- | --- |
| Production routing | `config/urls.py`, `config/api_urls.py`, and `ctf/api/urls.py` own mounting. Remove the runtime route, not merely its OpenAPI annotation. Preserve browser routes and the Mission Control namespace. A standalone test URL configuration does not prove production unmounting. |
| Authentication and token scopes | `config/_drf_settings.py`, `shared/api_tokens/authentication.py`, `shared/api/permissions.py`, `shared/api/principals.py`, and `ctf/api/_base.py` retain fail-closed bearer authentication, current credentials, session authentication, CSRF, participant permission classes, and exact scopes. Do not remove `CTF_PLAY_READ` because this POST used it; retained reads require it. |
| Temporary-account admission | `config/middleware.py::CTFAccountBoundaryMiddleware` retains live-participant and forced-password-change checks. Keep its narrow Mission Control Guacamole prefix and terminal-page admission. Admission is not target authorization; never broaden the prefix or remove these exceptions as obsolete. |
| Participant and target authority | `ctf/api/organizer/ranges.py::ParticipantRangeStatusView`, `_resolve_active_participant`, `ctf/services/range/status.py`, and CTF bridges retain participant-scoped projection through CMS. Mission Control's `guacamole_authority.py`, `guacamole_session.py`, and `shared/range_access_authority.py` retain target ownership, allowed channels, current policy, and continuing access checks. CTF must not import Engine or Mission Control internals to replace the removed pointer. |
| Request and response shapes | `mission_control/api/guacamole.py`, `_validated` in `mission_control/api/_base.py`, and `GuacamoleInstanceSerializer` retain the per-box request contract. Its `instance_uuid` field is a nonblank trimmed string, not a DRF UUID field. Do not tighten that published shape during cleanup or substitute the numeric range ID. `ctf/bridges.py::cms_get_range_target_instances` filters runtime output to `uuid`, `name`, `private_ip`, and `os_type`; response schema annotations do not perform that filtering. Keep existing projections and bootstrap statuses. No new parser or schema is needed. |
| Publication and compatibility | `shared/api/schema.py::PlatformAutoSchema`, `shared/api/contract.py`, and `config/management/commands/api_contract.py` remain the only publication and retirement machinery. Runtime serializers generate `openapi/v1.json`; frontend `npm run gen:api` derives `src/api/schema.d.ts`. Generation must fail on warnings. Unrelated operation IDs, auth, fields, status codes, and schemas stay under the existing compatibility check. |
| Retirement metadata validation | `_read_retirements`, `_apply_retirement`, and `_remove_retired_path` already support this removal. Keep the existing `api_major` and `retirements` shape. A path entry rejects reintroduction and projects only that path from the trusted baseline. The header checker only requires a nonempty `adr` and positive integer `issue`; it does not verify ADR existence or acceptance. A green check cannot substitute for the decision record. |
| Authorization inventory | `tests/contracts/identity_authorization_surfaces.json` uses schema `shifter.identity-authorization-surfaces/v2`. Its HTTP rows must exactly equal generated OpenAPI operations. Remove the `ctf_range_access_create` HTTP row. Do not add a `retired` HTTP row, move it into `non_http`, or create a historical inventory copy. Older retirement notes describing that pattern are stale for this schema. Keep every surviving operation's authority classification. |
| Browser transport and state | `frontend/src/api/client.ts`, `api/errors.ts`, and `api/queryClient.ts` own same-origin URLs, cookies, CSRF, correlation IDs, bounded read retries, and no automatic mutation retries. `features/mission-control/guacamole.ts::useGuacamoleSession` already owns per-target queue/poll/open behavior. Keep the generated type aliases and existing TanStack keys for retained behavior. No second fetch client or client-side authorization belongs here. |
| Errors and leakage | `_CtfApiError`, `shared/api/errors.py`, `shared/errors.py`, and existing Mission Control mappings remain authoritative. Guacamole still has declared legacy flat errors and bootstrap status payloads; do not silently normalize those contracts in this cleanup. An unmounted URL can produce a Django 404 outside DRF. `apiFetch` already converts non-JSON failures to a generic `ApiError` without exposing body text. Do not add a global JSON-404 handler or an endpoint-local exception type. |
| Logging, audit, and secrets | Preserve `RequestIDMiddleware`, `shared/audit.py`, `shared/log_sanitize.py`, and configured logging. This removal adds no telemetry or audit store. Retained bootstrap URLs, VPN profiles, cookies, tokens, private target facts, and provider errors must not enter logs, audit details, snapshots, or public evidence. Formatting an exception does not redact its secrets. |
| Persistence and concurrency | The pointer writes no domain state. Keep participant/range records, Guacamole bootstrap persistence, expiry, ownership checks, session revocation, and provisioning state. No migration, backfill, transaction wrapper, repository class, or cleanup worker is justified. |
| Configuration and environment bindings | Preserve `config/_runtime_env.py`, `_env_manifest.py`, `env-manifest.json`, deployment inputs, and their existing validators. There is no new runtime parameter, environment binding, secret reference, cloud grant, Terraform input, or Helm value. Do not add a retirement toggle. |
| Host, OS, and build | Keep Vite's `src/main.tsx` entry, `@/*` aliases, single-bundle output, Django SPA host, WhiteNoise manifests, and ADR-036 browser policy. Contract generation uses synthetic test settings, no live database or credentials. Existing `contract.py` runs fixed-argv Git and pinned `oasdiff`, with documents in a private temporary directory. Never pass document contents, tokens, or signed URLs through process arguments or shell tracing. |
| Workflow and quality ownership | Repository-root `.ground-control.yaml`, `.gc/plan-rules.md`, `.importlinter`, `.pre-commit-config.yaml`, `.github/quality-path-filters.yaml`, and `_quality.yml` remain authoritative. Use `OpenRAE/bigrae` for issue/PR operations. Preserve API drift, generated-type, trusted-base breaking-change, coverage, import, and security gates. Do not change routing or exclusions to make deletion pass. |

## Extensibility without another abstraction

The retirement seam is already versioned: `api_major` plus exact `paths` or method-specific `operations` entries.
Use a path entry here because the complete path disappears.
A later retirement of one write method on a retained path uses existing `operations` metadata, not a broader path exemption.
Do not add an issue-number conditional, wildcard projection, or new comparator option for #3057.

The retained access seam is already parameterized by `protocol` and `instanceUuid` in `useGuacamoleSession`.
The server validates `instance_uuid` and resolves authority independently.
An additional target row or supported protocol must extend that existing contract, not restore the pointer hook or create a CTF-only bootstrap workflow.
The deleted image-registry constants reserve no future route abstraction; a future remount must reconcile client routing, navigation, and Django hosting together.

## Verification obligations and limits

Use existing tests rather than introducing a deletion-test framework.
The retiring operation's positive token test is `TestCTFPlayTokenAccess.test_play_read_scope_can_request_range_access` in `tests/ctf/test_drf_api_token_access.py`.
Preserve the rest of that module's authentication and scope coverage.
Production resolver checks must establish that the removed route cannot resolve or reverse.
Contract checks must establish exact retirement metadata, operation/schema absence, rejection of reintroduction, and preservation of unrelated operations.
`tests/shared/test_api_contract.py` already provides exact-projection and adversarial reintroduction fixtures; reuse that pattern.

Retained regression owners include:

- `tests/contracts/test_identity_authorization_surfaces.py` and `tests/ctf/test_ctf_api_contract.py` for inventory and contract boundaries.
- `tests/ctf/test_range_target_instances.py`, `test_temporary_range_access.py`, and `test_participant_accounts.py` for projection, authority, and temporary-account admission.
- `frontend/src/features/ctf/RangePage.test.tsx`, `features/mission-control/guacamole.test.tsx`, and `router.test.tsx` for SSH/RDP, VPN, and routing behavior.
- The image-registry page tests and host routes for retained navigation and deep links.

Run the issue's frontend lint, typecheck, and Vitest checks.
Use the existing build gate too; typechecking alone does not establish a valid SPA bundle.

Knip has no committed dependency or configuration in this checkout.
Record its exact version and entry/project scope when verifying no unused `frontend/src` files.
Account for Vite entrypoints, test setup, browser tests, and generated declarations.
Do not hide findings with broad ignores or add production imports to retain dead code.
Do not turn this cleanup into a new permanent dependency or CI policy without a separate reason.

Use `api_contract --check --breaking-against <trusted-base-commit>` in the documented synthetic test posture.
`--check` alone does not run compatibility analysis.
Comparing with the proposed commit or an overwritten baseline defeats the retirement check.
CI already provisions checksum-verified `oasdiff`; preserve that owner and fail-closed base resolution.
Follow [the testing reference](../dev/testing.md) for the existing lanes.

The delivery also requires the full ADR guard and appropriate Python lint, format, and import checks.
Use explicit paths for prose checks.

## Non-goals

This preflight implements no removal and changes no requirement status, generated artifact, retirement metadata, or acceptance record.
The delivery does not redesign Guacamole, VPN transport, CTF awards, event lifecycle, navigation, UI primitives, authentication, or errors.
Dependency pruning, optional export cleanup, repository-wide dead-code policy, database changes, infrastructure changes, and live deployment qualification are outside this issue's necessary boundary.
Preserve dated changelog evidence; do not rewrite history to remove mentions of the retired API.
Keep private scenario material and operational evidence in their owning repositories.
