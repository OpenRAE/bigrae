# Design: Schema-bound SPA API client

Design record for [issue #2875](https://github.com/OpenRAE/bigrae/issues/2875).
This document supplements [the preflight note](../architecture/typed-openapi-client-preflight-2875.md), ADR-029, and ADR-040.
Application paths are relative to `shifter/shifter_platform/`.

## Architecture

| Component | Responsibility |
| --- | --- |
| `openapi/v1.json`, `openapi/v2.json` | The published contract for each API major. DRF views and serializers generate them (ADR-040-R1). |
| `frontend/scripts/generate-api-types.mjs` | Generates `schema.d.ts` and `schema-v2.d.ts` with the `openapi-typescript` Node API. It is the CLI output plus one transform: `format: binary` becomes `Blob`. `npm run gen:types` and the CI types gate run it. |
| `frontend/src/api/client.ts` | The single browser API client. One `openapi-fetch` client binds the v1 and v2 path maps. It owns same-origin credentials, the CSRF header, the request ID, the path guard, error conversion, and bounded downloads. |
| Feature hooks in `frontend/src/api/` and `frontend/src/features/` | Call `api.get`, `api.post`, `api.put`, `api.patch`, `api.delete`, or `apiDownload` with a literal schema path. |
| `frontend/src/test/api.ts` | Test double at the `fetch` boundary. Tests drive the real client and receive each request as the server sees it. |
| `frontend/src/test/environment.ts` | The Vitest environment. It wraps Vitest's jsdom environment. It sends each multipart file as a Node `File` with its name, type, and bytes. On Node 24, Vitest's own conversion loses the bytes and the name. |

### Client interface

Each call names a literal schema path, for example `api.post("/api/v1/ctf/me/team/regenerate-code/", { body })`.
The schema gives the method, `params.path`, `params.query`, the request body, and the response type.
The caller does not give a response type.
A call returns the success data, or it rejects with `ApiError` for a non-2xx response.

The client accepts only the `params`, `body`, `signal`, and `bodySerializer` options.
A caller cannot change the base URL, `fetch`, credentials, headers, or middleware.

`openapi-fetch` infers the request options from the argument, so TypeScript does not report an unknown body field.
The client methods therefore use the library's `MaybeOptionalInit` type as the parameter type, not an inferred type.
TypeScript then reports unknown body fields and unknown query parameters.
This is the only custom type code. It uses `ClientPathsWithMethod`, `MaybeOptionalInit`, and `FetchResponse` from `openapi-fetch`.

One hook can serve more than one operation, for example the same command at account, organization, or workspace scope.
The hook then selects from a closed set of literal calls with a `switch`.
Each branch names its own path, so the schema checks each body against its own operation.
No hook builds a path from a string.

A multipart operation passes `bodySerializer: formDataBody`.
The generated type of a binary field is `Blob`, so the caller gives a `File`.

`apiDownload` sends the request with `parseAs: "stream"`.
It checks the status, the 202 preparation response, the media type, the declared length, and the received byte count before it returns a `Blob`.

### Failure behavior

| Condition | Result |
| --- | --- |
| Non-2xx response with the shared error envelope | `ApiError` with the status, code, message, details, and request ID. |
| Non-2xx response with an empty, HTML, or malformed body | `ApiError` with the status and a fixed message. The body text is not shown. |
| Path parameter that is `.` or `..` | `ApiError` 400 `invalid_path`. No request is sent. |
| Audit `entity_id` or `actor_id` filter that is not an integer | `ApiError` 400 `invalid_filter`. No request is sent. The filter is not dropped. |
| Network failure or abort | The `fetch` error propagates without change, so the query retry policy can classify it. |

### Upload contract correction

drf-spectacular describes a `FileField` as a `uri` string when request and response components are shared.
The v1 upload operations therefore state a `uri` string, but the serializers accept only a file.
The versioning policy treats a later schema correction as a compatibility change, so v1 keeps its published document.

- `config/_drf_settings.py` sets `COMPONENT_SPLIT_REQUEST` for v2 only. The v2 schema view and `api_contract --major v2` use the same settings.
- `/api/v2/cms/organizations/{organization_uuid}/packs/` and `/api/v2/ctf/challenges/{challenge_id}/files/` publish the upload operations with `binary` file fields. They use the v1 views, so the wire behavior does not change.
- `openapi/v2.migration.json` records the two operations.
- The SPA uploads through the v2 operations.

### Schema corrections found by the migration

The schema-checked calls found four v1 declarations that did not match the server.
Each correction adds an optional item, so the v1 breaking-change gate passes with no exception.

| Operation | Correction |
| --- | --- |
| Public scoreboard | The optional `bracket` query parameter that the view reads. |
| Organizer scoreboard | The optional `bracket` query parameter that the view reads. |
| Challenge export | The optional `fmt` query parameter (`bigrae`, `shifter`, or `ctfd`). |
| Event page update | The request body is partial, as the view validates it. |
| Event analytics | `EventAnalyticsSerializer` replaces the free-form object. A test checks the live payload against it. |

### Reasons for the choices

- `openapi-fetch` is the request client of the `openapi-typescript` project that already generates the types. The issue requires it.
- One client keeps one CSRF, credential, correlation, and error policy (ADR-029-R4).
- The client resolves `fetch` for each request. A replacement of the global `fetch`, such as a test double, then sends the request.
- The path guard runs in the path serializer. The `Request` constructor removes dot segments, so a later check cannot see them.

## Security

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Session cookie | Sent to another origin | The base URL is the page origin. Callers cannot set `baseUrl` or `fetch`. Credentials are `same-origin`. | Type tests reject `baseUrl`. Client test checks the request URL and credentials. |
| CSRF token | Unsafe request without the token | Middleware adds `X-CSRFToken` from the cookie on `POST`, `PUT`, `PATCH`, and `DELETE`. | Client test. |
| Request target | A path parameter changes the endpoint | Parameters are percent-encoded, so `/`, `\`, `#`, and `%2e` stay in one segment. The path serializer rejects a `.` or `..` segment. | Client tests with plain and encoded traversal values. |
| Request shape | Wrong path, method, or body sent to the server | Schema types reject the call at compile time. The server still validates every request. | `client.types.test.ts` in `npm run typecheck`. |
| Error content | Server or proxy text shown to the user | Only a shape-checked envelope supplies the message. Other bodies give a fixed message. | Client tests. |
| VPN profile bytes | Large or wrong download | Media type, declared length, and byte count checks. | Client tests. |

The trust boundary is between the browser and the Django origin.
TypeScript types do not validate runtime data and do not grant authority.
DRF authentication, permissions, and serializers stay the controls at the boundary.

Residual risk: TypeScript does not check string formats, lengths, or patterns.

## Data flow diagram

```mermaid
flowchart LR
  subgraph Browser["Browser (untrusted)"]
    Hook["Feature hook"]
    Client["client.ts: openapi-fetch client"]
  end
  subgraph Origin["Django origin (trusted)"]
    MW["Middleware: session, CSRF, request ID"]
    View["DRF view and serializer"]
    Service["Owning service"]
  end
  Contract["openapi/*.json"] -->|"generate-api-types.mjs"| Types["schema.d.ts, schema-v2.d.ts"]
  Types -.->|"compile-time types"| Client
  Hook -->|"path, params, body"| Client
  Client -->|"HTTPS request: cookie, X-CSRFToken, X-Request-ID"| MW
  MW -->|"authenticated request"| View
  View -->|"validated command"| Service
  View -->|"JSON data or error envelope"| Client
  Client -->|"data or ApiError"| Hook
```

## Policy and architecture as code

- ADR-029-R4 records the schema-bound client. The preflight note is its evidence.
- ADR-040 evidence adds this document and `config/api_v2_urls.py` routes for the two upload operations.
- The CI types gate runs `npm run gen:types`, so local and CI generation are the same.
- `tests/contracts/identity_authorization_surfaces.json` registers the two v2 operations with the authority of their v1 operations.
