# Schema-bound browser API client (#2875)

Architecture preflight, 2026-12-13, at `15caa5e7d61d082b1589080dd43b8895f0bd0093`.
Diataxis purpose: explanation for contributors.
[Issue #2875](https://github.com/OpenRAE/bigrae/issues/2875) requires schema-checked calls through `openapi-fetch`.
This note refines ADR-029 and ADR-040. It does not implement the change or prescribe an implementation sequence.
Application paths below are relative to `shifter/shifter_platform/`.

## Decision and ownership

Keep `frontend/src/api/client.ts` as the single browser API transport and security boundary.
Use the standard `openapi-fetch` client with the generated `paths` types.
Bind both published majors through their disjoint path maps: `schema.d.ts` and `schema-v2.d.ts`.
Their keys already contain `/api/v1/` and `/api/v2/`.
Use the current origin as the base; do not append another API prefix or select the major independently from the path.

Calls use literal schema templates, method-specific library methods, and typed `params.path`, `params.query`, and `body` values.
The operation determines the response type. Callers must not supply a response type parameter.
Use library types and middleware rather than rebuilding its path/method/body inference.
Any small result-unwrapping helper must preserve the inferred response, including empty responses and success unions.
Do not expose a second arbitrary-path transport as a migration escape hatch.

The contract authoring chain remains runtime DRF routes, serializers, and annotations, then committed OpenAPI, then generated TypeScript.
`shared/api/contract.py`, `config/management/commands/api_contract.py`, and `npm run gen:api` own that chain.
`frontend/src/api/types.ts` and feature modules can retain aliases of generated components.
Do not copy schemas, field catalogs, pagination envelopes, policy vocabularies, or domain validators into frontend transport code.
Keep `ApiError` as the presentation wrapper, but derive its wire-envelope type from generated `ApiErrorBody` where possible.
Its `details` field describes arbitrary JSON; narrow unknown values for presentation instead of declaring a second, incompatible wire schema.

```mermaid
flowchart LR
  S[DRF routes, serializers, annotations] --> O[Committed OpenAPI per major]
  O --> G[openapi-typescript]
  G --> T[Generated paths and components]
  T -. compile-time contract .-> C[One browser API client]
  H[Existing feature hooks and direct secret flows] --> C
  C -->|same-origin session, CSRF, request ID| A[DRF authentication and parsing]
  A --> V[Owning serializers and authorized services]
  V --> P[Existing persistence and audit]
```

The dotted edge is a compile-time dependency. Generated types do not validate runtime bytes or grant authority.

## Cross-cutting layers

| Layer and canonical incumbent | Required behavior |
| --- | --- |
| Compile-time shape: generated `paths`, `operations`, and `components`; strict `frontend/tsconfig.json` | Reject unknown paths, unsupported methods, missing path parameters, and incompatible request bodies. Keep schema-inferred response types. OpenAPI string formats and domain constraints still need backend validation. |
| URL construction: current `UNSAFE_API_PATH` checks in `frontend/src/api/client.ts`; library path serialization | Preserve rejection of dot traversal, encoded traversal, backslashes, and fragments before dispatch. Check raw parameters or serialized paths before URL normalization can hide traversal. Checking only `Request.url` is insufficient. Let the library encode each parameter once; remove caller-side encoding when moving to `params.path`. |
| Browser destination: current-origin client, `frontend/vite.config.ts`, and `config/_browser_security.py` | Keep API traffic on the current origin and published API paths. The dev proxy already covers `/api`. Do not add a remote base URL, CORS rule, CSP source, runtime schema download, or caller-controlled transport override. Library options such as per-call `baseUrl`, `fetch`, and `credentials` must not bypass this boundary. |
| Browser credential: `frontend/src/api/csrf.ts`, SPA host cookie priming, and DRF `SessionAuthentication` | Keep `credentials: same-origin`. Read the current CSRF cookie for each unsafe request and send `X-CSRFToken`. Do not capture the cookie once at module initialization. Do not add bearer authentication to ordinary SPA calls or remove CSRF checks. |
| Server admission: `config/_drf_settings.py`, `shared/api_tokens/authentication.py`, `shared/api/principals.py`, and owning permission classes | Preserve bearer-first rejection and native session admission. Generated security metadata grants nothing. Exact resource, principal, account, organization, workspace, and live policy checks stay in owning services. |
| Request parsing and validation: existing app serializers and DRF parsers | Keep JSON, multipart, optional inputs, bodyless operations, read-only fields, and closed unions truthful. TypeScript is not a substitute for parser limits, serializer validation, or service invariants. Do not weaken backend validation to accommodate a client error. |
| Errors: `shared/api/errors.py`, `shared/api/schema.py`, `shared/errors.py`, and `frontend/src/api/errors.ts` | Keep one `ApiError` class, field-error behavior, stable status/code, and request correlation. Convert every non-OK response centrally, including empty, non-JSON, malformed, and legacy flat error bodies. Shape-check unknown envelope input before using it. Fall back to fixed public text; never expose HTML, raw response text, or parser diagnostics. |
| Correlation: `newRequestId`, `config/middleware.py::RequestIDMiddleware`, and `shared/audit/attribution.py::accepted_request_id` | Keep the existing cryptographic UUID/fallback generation. IDs must fit the server's 64-character alphabet `[A-Za-z0-9._:-]`. Do not substitute an opaque library middleware ID without proving that shape. Preserve server request IDs in `ApiError`. |
| Observability and confidentiality: existing backend audit, `shared/log_sanitize.py`, and frontend error presenters | Retain status/code/request-ID diagnostics without adding body, cookie, credential, signed-URL, or private-content logging. The transport does not emit domain audit events or duplicate backend audit ownership. |
| State and recovery: `frontend/src/api/queryClient.ts`, feature query keys, and existing authorization/publication recovery hooks | Retain bounded GET retry, the default mutation no-retry policy, signals, invalidation, polling bounds, principal/event cache isolation, idempotency keys, and retained uncertain-command bodies. Keep network errors and cancellation distinct from HTTP admission failures. Preserve explicitly bounded preparation polling in its existing owning hook. |
| Configuration and host: `config/_runtime_env.py`, `config/env-manifest.json`, installer/chart contracts, and the existing Vite/staticfiles build | No new environment binding, setting, secret, process, or deployment service is needed. Browser credentials remain in browser-managed cookies/headers. Never pass them through process arguments, build arguments, generated schemas, or `VITE_*` variables. Keep the existing Node.js 24 build and Django/WhiteNoise delivery. |
| Persistence: owning domain services and repositories; browser cache conventions | No database migration or new repository layer. Preserve existing server transactions and recovery records. Do not persist bearer proof, upload tokens, VPN bytes, or signed URLs in browser storage or query caches. |

## Caller boundaries that must remain typed

Replacing the implementation of `apiFetch<T>(path: string)` alone does not meet the issue.
The same unchecked interface exists in `account-administration.ts`, `authorization.ts`, and credential feature helpers.
It also appears in action builders in `ctfAdmin.ts`, `ctfInbox.ts`, and `mission-control.ts`.
Keep the relationship between each literal operation and its own parameters/body through these callers.
A union of unrelated paths plus a union of unrelated bodies loses that relationship.

Prefer concrete typed calls inside existing hooks when a generic helper obscures the operation's types.
A small closed action-to-operation selection is sufficient for existing action variants.
Do not introduce a route registry, command framework, custom conditional-type framework, or a new domain DTO family.
Preserve existing hierarchy-publication receipts, authorization reconciliation, and communication release recovery rather than replacing their workflows.

`mission-control.ts` still claims its request serializers lack schema annotations and keeps handwritten request interfaces.
At this baseline, the published operations already reference `LaunchRange`, `NGFWCreate`, and `CredentialCreate` schemas.
Use those generated request contracts and remove stale assertions about their absence.
Do not preserve a handwritten interface merely because it was historically necessary.
Presentation-specific subsets remain acceptable when derived from the generated shape and checked at the operation boundary.

Queries currently embedded in path strings must become `params.query`.
Examples include challenge exports in `ctfAdminOps.ts` and pack pagination in `adapter-packs.ts`.
Keep current omission of `undefined` and `null`, plus the representation of `false`, zero, cursors, and pagination parameters.
Do not assume every page uses the default DRF pagination envelope.
Communication v2 discovery uses `next_cursor`; other hooks use page numbers or offsets.

Preserve inferred multiple-success responses.
For example, account creation returns either a 201 account or a 202 pending-publication receipt.
Do not cast that union into the old caller-selected success type.
A 202 response is operation-specific: communication release accepts it, while VPN delivery uses it to signal preparation.

## Multipart and binary are separate transport cases

The existing pack-upload and challenge-file hooks pass untyped `FormData`.
Their generated `TenantPackUpload.archive` and `ChallengeFileUpload.file` properties have type `string`, because the v1 artifact states them as `format: uri`.
The serializers accept only a file.
Do not solve that mismatch with `as unknown as`, an unrestricted `FormData` overload, or a handwritten replacement upload schema.

Use the existing generator's supported binary-to-`Blob` transformation for browser types.
The [openapi-typescript Node API](https://openapi-ts.dev/node#example-blob-types) documents this transformation.
Keep requiredness and nullability from the schema.
Use the same transformation for local generation and CI drift checking, for both majors.
The v1 artifact stays as published. The two upload operations are corrected in v2 with `binary` file fields.
The [design record](../design/typed-openapi-client-design-2875.md#upload-contract-correction) describes the correction.
Do not edit generated declarations or add endpoint-name exceptions to the generator.

Upload callers provide schema-checked fields; a serializer converts those fields to multipart form data.
Preserve file bytes, filenames, optional display names, and backend upload limits.
The browser must set the multipart boundary.
The [openapi-fetch API](https://openapi-ts.dev/openapi-fetch/api#bodyserializer) provides the required serializer extension.
Do not serialize a `File` as JSON or route every JSON body through multipart encoding.

Keep `apiDownload` bounded and schema-bound, with the same shared auth and error behavior.
It must check the expected media type, declared length, actual byte count, and VPN-preparing response before exposing credential bytes.
A generic `parseAs: blob` call alone loses those protections.
Response middleware runs before library parsing and can preserve these checks without a second transport.
Do not consume a response body twice; clone only when necessary.
Leave existing bound values and download lifetime handling with their owning flow.

Preserve the explicit VPN preparation retry: only status 202 with code `vpn_preparing`, at most 24 retries, five seconds apart.
This existing hook behavior does not authorize retries for other mutation failures.

`features/mission-control/upload.ts` remains the deliberate storage-upload exception.
Its presigned storage `XMLHttpRequest` provides progress without session credentials or a CSRF header.
Do not send that URL through the API client or relax the API origin boundary to accommodate it.
Guacamole open/navigation and authenticated image URLs are also distinct from JSON API requests.
Keep their existing URL admission and server authorization; this refactor does not replace them with JSON fetches.

`features/credentials/AccessCredentialsPage.tsx` deliberately calls the client directly for one-time token issuance.
Keep the returned token out of TanStack Query mutation data and query caches.
Generated declarations describe credential administration; they do not authorize using issued bearer proof as the SPA transport credential.

The Python `shifter/shifter_client` package owns renewable service bearer transport, not browser sessions.
The retained static identity/session-exchange and invitation-staging scripts also have separate entry points.
Do not merge those transports or their authentication workflows into this client refactor.

## Failure semantics and verification boundary

`openapi-fetch` returns a result containing `data`, `error`, and `response`.
It does not reject every HTTP failure automatically.
Central conversion must use HTTP status, not error-payload truthiness.
An empty 403 or a proxy HTML 502 must still reject with the existing safe `ApiError` behavior.
Do not catch and relabel `AbortError` or network failures as successful responses or known authorization denials.
Those distinctions control existing retry and uncertain-write recovery.

Retain the existing Vitest and Testing Library tests for client security, query retry, uploads, downloads, and feature recovery.
Use real `Request`, `Headers`, and `Response` objects where the library needs browser semantics.
Existing mocks often expect `fetch(url, init)`; the library sends a `Request` object.
Update mock observation without weakening the assertions or globally replacing native browser behavior.
Client construction must remain compatible with tests that replace `fetch`; do not accidentally capture an obsolete mock at import time.

Type acceptance needs positive and negative compiler evidence under `npm run typecheck`.
The existing `ctfCommunications.test.ts` uses `@ts-expect-error` to prove generated discriminators reject invalid input.
Apply that pattern to unknown paths, unsupported methods, missing parameters, wrong bodies, bodyless calls, multipart fields, and the published majors.
Check inferred success unions and empty responses too.
Negative examples must not dispatch requests if Vitest executes their containing file.
Transpilation-only Vitest runs cannot prove these type failures.

The current quality owners remain `Makefile::test-spa`, `.github/workflows/_quality.yml`, and `.github/quality-path-filters.yaml`.
Keep frontend lint, strict typecheck, unit coverage floors, production build, and the existing browser journey/CSP checks.
Keep backend artifact drift, generated-type drift, trusted-baseline compatibility, and v2 migration-note gates.
If the binary projection changes the generator invocation, local generation and the CI type gate must call the same canonical generator.
Workflow changes also require `actionlint` and the existing ADR guard.
No parallel quality workflow, weakened compiler option, or new test runner is needed.

## Extensibility and non-goals

The extension points are generated path maps per major, shared client policy, and operation-specific body/response serialization.
Another operation should need only schema regeneration and a typed call.
Another published major should add its path map to the same client policy without duplicating CSRF, errors, or correlation.
Media handling belongs at the existing serializer/download boundary, not in a second client or an endpoint registry.

This issue does not redesign APIs, authorization, error envelopes, domain validation, caching, persistence, deployment, or legacy route retirement.
It does not add runtime domain-schema validation or promise that TypeScript checks UUID formats, lengths, or live permissions.
Do not broaden server contracts, silence type errors, or add compatibility exceptions merely to preserve an incorrect caller assertion.
If migration exposes a genuine schema/runtime discrepancy, verify the owning view and serializer before correcting it through ADR-040's compatibility process.
Do not change backend status, media, or error semantics as an incidental frontend refactor.
