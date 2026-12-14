# Communication target discovery design (#3076)

Design, 2026-12-12, against `061e97c561379b909a9e14f46b0dd8be95fdd68a`.
Application paths below are relative to `shifter/shifter_platform/`.
ADR-001, ADR-040, and [ADR-066](../adr/066-account-principal-resource-scope.md) govern the boundaries.

## Problem

`_target_candidates` applied a 10,000-event cap to the global non-cancelled query before authorization.
Events of unrelated tenants consumed that cap.
A caller with few eligible events got `CTF_COMMUNICATION_COLLECTION_BOUNDED` from both discovery routes.

## Decision

The authorization provider first lists the events that the caller's principal can act on.
SQL then scopes candidates to that list, so other tenants' events never enter the candidate order.
The maintainer selected this reverse lookup after review finding security-F1.

A continuation over a global candidate order discloses the count and schedule order of foreign events.
Empty pages and the end of the scan depend on those events, and encryption does not hide this order.
ADR-066 forbids an SQL membership prefilter, so the policy store must supply the list.

Discovery uses an explicit bounded continuation. The maintainer selected this option for #3076.
ADR-040-R3 classifies a changed pagination contract as breaking.
Thus the continuation ships as a parallel `/api/v2/`, and the v1 routes keep their offset contract.
`/api/v2/` holds only the two target routes. Every other operation stays in v1.

- Both majors scope candidates to the complete provider list. A list of more than 10,000 events fails closed.
- Each v2 request scans at most one fixed window of candidates (`_SCAN_BUDGET`, 200 events).
- The scan order is `(event_start, id)`. SQL applies the keyset after the previous window.
- SQL narrows candidates by the exact parent filter and the credential ceiling before the window.
- Live `event.manage_communications` admission runs on each scanned candidate before projection.
- The response carries an opaque `next_cursor`. A null value means that the scan is complete.
- A page can contain fewer than `limit` events, or no events, while `next_cursor` is not null.
- `parents` contains only the parents of the events on the same page.
- In v2, the query parameter `cursor` and the field `next_cursor` replace `offset` and `next_offset` on both routes.

The size of other tenants' catalogs does not limit discovery in either major.
The v1 limit of 10,000 candidates now applies to the caller's permitted events only.
The work for one v2 request has a fixed maximum.

### Complete permitted list

OpenFGA 1.20.0 returns a partial ListObjects result without an error in two cases.
The [versioned source](https://github.com/openfga/openfga/blob/v1.20.0/pkg/server/commands/list_objects.go) shows both.

| Truncation | Control |
| --- | --- |
| The result count reaches `listObjects-max-results` (default 1000). | The chart sets `OPENFGA_LIST_OBJECTS_MAX_RESULTS=0`. Zero means no limit. |
| The query reaches `listObjects-deadline` (default 3 s). | The provider fails closed when its monotonic round trip reaches the deadline. |

The server deadline starts after the request arrives, so it cannot fire before the client round trip ends.
The provider sends one attempt, because the SDK retry count is zero.
Thus a response received before the deadline is complete.

The chart sets the server's `OPENFGA_LIST_OBJECTS_DEADLINE` and the platform's `OPENFGA_LIST_OBJECTS_DEADLINE_MS` from `openfga.listObjectsDeadlineMs`.
The ListObjects client uses this deadline as its request timeout, not the shorter check timeout `OPENFGA_TIMEOUT_MS`.
The deadline is 1000 to 10000 ms, because the SDK reads a timeout of 100 or less as seconds.
The server ends each request at `OPENFGA_REQUEST_TIMEOUT` with an error.
The server does not start when the deadline is more than that timeout plus 3 seconds.
So the chart sets that timeout to the larger of 3000 ms and the deadline.

Datastore and resolution-depth errors fail the whole request.
The model declares no conditions, so a dropped condition error cannot shorten the list.

The provider also fails closed for a list over the request limit, a malformed object, a duplicate, or another object type.
The list only scopes the query. Live admission still decides each candidate.

### Rejected alternatives

| Alternative | Reason |
| --- | --- |
| Continuation over the global candidate order | It discloses foreign event count and schedule order (security-F1). |
| SQL membership prefilter | ADR-066: memberships grant nothing, and SQL must not evaluate OpenFGA relationships. |
| Streamed ListObjects | The stream ends normally at its deadline. The SDK 0.10.4 streaming transport catches and logs stream exceptions. |
| A parent that the caller must name and read first | Order and count stay visible inside a parent that the caller can read, but not act on. |

## Architecture

| Component | Responsibility |
| --- | --- |
| `config/api_v2_urls.py`, `ctf/api/urls_v2.py` | Mount the v2 schema, the v2 Swagger UI, and the two v2 target routes in the `v2` namespace. |
| `ctf/api/organizer/communication_v2.py` | Validates the closed v2 query and passes `cursor` to the service. |
| `ctf/api/organizer/communication.py` | Keeps the v1 offset routes. No change. |
| `ctf/api/serializers/communication_console.py` | Adds the v2 query and response serializers. They bound `cursor` length. |
| `ctf/services/communication/targets.py` | Owns the permitted-list scope, candidate narrowing, the v1 capped set, the v2 scan window, admission, and the cursor payload. |
| `shared/authorization/contracts.py`, `port.py` | Add `PermittedObjectsRequest`, `PermittedObjects`, and `AuthorizationProvider.list_permitted_objects`. |
| `config/openfga_authorization.py`, `config/_openfga_settings.py` | Call ListObjects once and prove completeness against `OPENFGA_LIST_OBJECTS_DEADLINE_MS`. |
| `platform/charts/shifter` | Sets no server result limit and one deadline for the server and the platform. |
| `shared/api/continuation.py` | Seals and opens opaque continuation tokens for a named purpose. |
| `shared/api/contract.py` | Generates each major's artifact and checks the v2 migration note. |
| `ctf/services/authorization.py` | Supplies the existing live event admission. No change. |
| `frontend/src/api/client.ts` | Sends a request to `/api/v2/` when the caller names that major. |
| `frontend/src/api/ctfCommunications.ts` | Calls the v2 route and uses `next_cursor` as the page parameter. |
| `frontend/src/features/ctf/admin/communications/CommunicationsPage.tsx` | Merges parents from all loaded pages and offers more discovery. |

In each major, `list_targets` and `scan_targets` stay the workspace-only projections of the native route.
`PublicScoreboardView` uses the default namespace versioning, so it appears only in the v1 artifact.

### Cursor

The cursor payload is the `(event_start, id)` position of the last scanned candidate.
That candidate is a permitted event, but live admission can still deny it.
Thus the token must be confidential and must resist tampering.

`shared/api/continuation.py` uses Fernet from `cryptography` (AES-128-CBC with HMAC-SHA256).
HKDF-SHA256 derives one key for each purpose from `SECRET_KEY` and each `SECRET_KEY_FALLBACKS` entry.
`MultiFernet` encrypts with the current key and accepts tokens from fallback keys.
A malformed, tampered, or foreign-purpose token raises `InvalidContinuation`.
The service maps it to `CTF_COMMUNICATION_CURSOR_INVALID`, and the API returns HTTP 400.

The token has no expiry. A stale token gives only a scan position.
Each request admits every event again with live policy.

### Failure behavior

| Condition | Result |
| --- | --- |
| Ordinary policy or scope denial for one event | The event is skipped. The scan continues. |
| Evaluator failure | `CTF_AUTHORITY_UNAVAILABLE`, HTTP 503. No partial page. |
| Incomplete permitted list, or more than 10,000 permitted events | `CTF_AUTHORITY_UNAVAILABLE`, HTTP 503. No partial page. |
| Credential revoked or narrowed during the scan | `CTF_COMMUNICATION_ACTOR_DENIED`, HTTP 404. No partial page. |
| Invalid cursor | `CTF_COMMUNICATION_CURSOR_INVALID`, HTTP 400. |
| Unknown parent filter | `CTF_COMMUNICATION_WORKSPACE_DENIED`, HTTP 404. |

### Data flow

```mermaid
flowchart LR
  subgraph Browser[Untrusted client]
    U[Organizer console or API client]
  end
  subgraph Portal[Portal trust boundary]
    V[Closed query validation]
    C[Credential preparation and recheck]
    T[Target discovery service]
    K[Continuation sealing]
  end
  subgraph Stores[Data stores]
    D[(PostgreSQL ctf_event and workspaces)]
    F[(OpenFGA policy store)]
  end
  U -- "parent filter, limit, cursor" --> V
  V -- "validated query" --> C
  C -- "current credential and ceiling" --> T
  T -- "sealed cursor" --> K
  K -- "scan position" --> T
  T -- "ListObjects for the principal" --> F
  F -- "permitted event IDs" --> T
  T -- "keyset window query over permitted IDs" --> D
  D -- "candidate events and placement" --> T
  T -- "event.manage_communications check" --> F
  F -- "decision" --> T
  T -- "admitted events, page parents, next_cursor" --> U
```

## Systems security engineering

| Asset | Protection need |
| --- | --- |
| Existence, names, and schedules of events of other tenants | Confidentiality |
| Parent labels of other tenants | Confidentiality |
| Portal and policy store capacity | Availability |

| Threat | Control | Verification |
| --- | --- | --- |
| A cursor discloses the identity or start time of a foreign event. | Fernet encryption with a purpose-specific derived key. | Test: the token text does not contain the event UUID or timestamp. |
| A client forges a cursor to skip or repeat events. | Fernet authentication. A forged position grants nothing, because admission is live. | Tests: a tampered token and a token from another purpose return HTTP 400. |
| A large catalog causes unbounded policy or database work. | One SQL query of at most 201 rows and at most 200 admissions for each request. | Test: one request admits at most `_SCAN_BUDGET` candidates. |
| A page discloses foreign population through counts or offsets. | No count. The cursor is opaque. Pages contain admitted events only. | Tests: foreign events and parents do not appear on any page. |
| Scan progress discloses the count or schedule order of foreign events (security-F1). | Candidates come only from the complete permitted list. | Test: the page count depends on eligible events only, and no page is empty. |
| A partial permitted list hides eligible events. | No server result limit. The provider fails closed at the deadline, over the limit, or on a malformed list. | Unit tests for each condition. Integration test: 1,005 events against the released server. |
| A credential ceiling for one event discloses other events. | SQL intersects candidates with the exact ceiling target. Live admission still applies. | Test: an exact event ceiling returns only that event. |
| Revocation during the scan discloses a page. | The existing credential recheck runs before the response. | Existing revocation tests. |

Residual risk: response timing can show how many permitted candidates a window admitted.
Foreign events are not candidates, so timing does not depend on them.

## Policy and architecture as code

No ADR guard, Import Linter contract, or OpenFGA model changes.
`shared/api/continuation.py` imports only Django settings and `cryptography`.
`shared.contracts` stays Django-free.

| Artifact | Change |
| --- | --- |
| `openapi/v1.json`, `frontend/src/api/schema.d.ts` | No change. |
| `openapi/v2.json`, `frontend/src/api/schema-v2.d.ts` | New. `gen:api` generates both majors. |
| `openapi/v2.migration.json` | New. Maps each v2 operation to the v1 operation that it replaces. |
| `.github/workflows/_quality.yml` | Runs the drift, type, and breaking-change gates for v2, and the migration note check. |
| `REST_FRAMEWORK.ALLOWED_VERSIONS`, `SPECTACULAR_SETTINGS.VERSION` | Allow `v2`. Each artifact's `info.version` is its major. |
| `platform/charts/shifter` values, schema, and templates | Add `openfga.listObjectsDeadlineMs` and the three server settings. Chart tests pin them. |
| `scripts/run_openfga_integration.sh`, `scripts/stack-smoke/openfga_fixture.sh` | Run the server and the platform with the same two settings. |
| `tests/contracts/identity_authorization_surfaces.json` | Classifies the two v2 operations with the same authority as their v1 routes. The inventory test reads every allowed major. |

The `/api/v2/ctf/` prefix is outside the temporary-participant path allowlist in `config/middleware.py`.
Thus temporary CTF accounts cannot reach v2 routes. The v2 routes deny them in any case.

## Evidence

- Both v2 routes page eligible events in a synthetic multi-tenant catalog larger than the scan window.
- The v1 routes keep the offset contract and reject `cursor`.
- Foreign events come before and between eligible events.
- The scan visits every eligible event once, in order, without foreign labels or events.
- Exact account, organization, and workspace filters exclude descendant placements.
- The existing tests for revoked credentials, evaluator failures, and ceilings still pass.
- Foreign events add no page and no empty page. Global candidates fail this test.
- An incomplete permitted list returns HTTP 503 on both majors.
- The released 1.20.0 server lists 1,005 permitted events and no foreign event.

## Non-goals

No change to campaign authorization, content, audience, delivery, scheduling, retention, or the participant inbox.
No new policy model or SQL permission mirror.
