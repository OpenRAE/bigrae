# Shared contract validation (#2873)

Architecture preflight, 2026-12-13, at `15caa5e7d`.
Diataxis purpose: explanation for contributors.
[Issue #2873](https://github.com/OpenRAE/bigrae/issues/2873) replaces handwritten contract validation with Pydantic and consolidates canonical digests.
This note records design constraints, not implementation steps or completed qualification.

## Decision and scope

Keep each contract in its current owning module and replace structural validation with existing Pydantic v2 facilities.
Preserve public constructors, parser signatures, result types, exception identities, wire projections, and persisted digest values.
Keep domain policy and runtime effects outside model validation.
ADR-001, ADR-019, ADR-031, ADR-032, ADR-037, ADR-043, and ADR-044 already govern these boundaries.
No new ADR, schema registry, validation framework, exception hierarchy, or runtime service is needed.

The baseline contains 60 functions with the specified prefixes across 23 files in `shared`.
The issue's earlier counts are not a current file inventory.
The inventory includes operational functions, so a prefix search cannot define the refactor's semantic scope.

| Existing owners, relative to `shifter/shifter_platform/shared/` | Boundary to preserve |
| --- | --- |
| `contracts/operation_envelope.py`, `contracts/operation_result_payloads.py` | Transport shape versus operation-specific payload shape; result step ordering remains in `contracts/operation_results.py` |
| `contracts/range_cells.py`, `contracts/subnet_coordination.py`, `contracts/range_escape.py` | Artifact binding, network allocation, and escape evidence are separate contracts and policies |
| `contracts/remote_access.py`, `contracts/vpn_pki.py` | Logical access declarations, realized bindings, profile validation, and certificate evidence remain distinct |
| `contracts/raes/operation_input_identity.py`, `contracts/raes/artifact_binding.py`, `contracts/raes/status.py` | Immutable projections and observation mapping; no second RAES plan parser |
| `contracts/schemas/_raes_validation.py`, `schemas/raes_package_source.py` | Sidecar records and source provenance retain their separate fields, bounds, and errors |
| `contracts/warm_pool/activation_input.py`, `contracts/warm_pool/policy.py`, `capacity/catalog.py` | Generation handoff, runtime policy narrowing, and deployment capacity remain separate |
| `verified_identity.py`, `notifications.py`, `cloud/aws/capacity_inventory.py`, `raes/content_delivery_prep.py` | Verified identity, generated event IDs, optional observations, and delivery configuration preserve their current semantics |
| `email.py`, `contracts/guest_probe.py`, `cloud/__init__.py`, `cloud/kubernetes/_runner.py` | Connection deadlines, bounded SSH streams, backend capability admission, and verified task absence remain operational controls |

Do not rename handwritten validators merely to pass the prefix criterion.
Conversely, do not turn `_bounded_connection`, `_bounded_probe`, `_require_capability`, or `_require_absent_task` into schema fields.
The last two consult trusted runtime state; schema validity cannot prove capability support or resource absence.
Decision, 2026-12-13: the maintainer chose to rename these operational functions, with no change in behavior.

The digest acceptance criterion needs a compatibility qualification: one implementation for live canonical JSON contract digests.
Frozen migrations and non-JSON checksums cannot safely become that function's JSON callers.
Decision, 2026-12-13: the maintainer approved this scope for live canonical JSON digests.

## Model ownership and compatibility

Use `BaseModel`, `Field`, `Annotated`, `TypeAdapter`, and field/model validators rather than another private validation toolkit.
Reuse the existing SDK `ClosedModel`, `Digest`, and related constraints where their semantics match.
Their canonical source is repository-root `shifter/shifter_adapter_sdk/runtime.py`.
`ClosedModel` forbids extra fields, freezes attributes, and revalidates instances; it does not enable strict scalar validation.
Do not globally change that base or `shared.contracts.schemas.base.SpecBase` to fix one contract.

For existing dataclasses, Pydantic dataclasses can retain one field definition and the dataclass interface.
Check positional construction, `asdict`, `replace`, equality, frozen behavior, and post-initialization validation before selecting that form.
Do not introduce a parallel DTO containing the same fields solely to validate the original object.
Do not replace public dataclasses with `BaseModel` without checking all consumers.
Preserve object and exception identity through the existing `shared.*` compatibility re-exports.
Update affected re-exports and their consumers together, including `shared.schemas._raes_validation` and archive callers under `shared.raes`.

A Pydantic dataclass decorator alone changes validation failures to Pydantic exceptions.
`VerifiedIdentity` currently promises `VerifiedIdentityError` from direct construction, as its tests and provider callers require.
Preserve that constructor boundary with narrow error translation; field adapters inside the existing boundary can avoid a duplicate record schema.
Do not bypass validation through `model_construct`, unchecked model copies, or trust in a previously constructed instance.

The following details are part of compatibility:

- Match strictness per field and input path. Reject booleans where integers are required; do not admit numeric strings accidentally.
- `VerifiedIdentity.email_verified` requires the boolean object `True`. A truthy conversion or an equality-only literal check is insufficient.
- Preserve opaque issuer/subject case and whitespace. Nonblank validation must not silently normalize identity strings.
- Preserve UUID input distinctions: envelope parsers require strings; other parsers accept UUID objects or broader mappings.
- Preserve timezone rules and exact timestamp output, including UTC normalization, `Z`, rounding, and microseconds where applicable.
- Preserve missing, null, empty, defaulted, and optional fields separately. An optional field is not automatically an emitted null.
- Preserve list order, tuple results, duplicate rejection, canonical target ordering, and defensive copying of nested data.
- Frozen models do not freeze nested lists or dictionaries. Preserve isolation from caller mutation where existing parsers copy inputs.
- Preserve exact-key rules by version. Envelope v1 forbids `authority_digest`; v2 requires it. A nullable shared field would weaken both contracts.
- Reuse existing discriminator sets and result-step tables. Do not copy their vocabulary into an independent schema table.
- Preserve each wire projection explicitly. A blanket `model_dump(mode="json")` can change enums, timestamps, defaults, and absent fields.
- Preserve the constructor boundary for already-valid identity objects and existing error/absence behavior for optional observations.

Unknown RAES intent currently maps to `None`; invalid capacity observations can also produce `None`.
An absent notification event ID generates a UUID.
Do not turn those outcomes into unconditional model errors or serialize them as null identifiers.

Use model validators for cross-field structural invariants, such as unique members or ordered capacity limits.
Keep policy checks, network overlap checks, profile directive admission, secret detection, and authorization in their existing owners.
Attach existing checks to the owning model boundary where needed; do not copy them into a second parser.
Retain custom semantic validation when a Pydantic field constraint cannot express the rule accurately.

`schemas.registry` and `schemas.persistence` already own persisted spec slugs and version wrapping.
Reuse them for scenario artifacts; do not register transport DTOs as scenario schemas.
The dependency-light artifact consumer checks the bound envelope without importing the full producer schema graph.
Retain that producer/consumer distinction.

Keep `envelope_byte_limit` and operation-specific byte budgets; native plan inputs can exceed the ordinary envelope budget.
Bound raw inputs before expensive parsing where the current ingress does so, and retain limits on nested collections.
Schema consolidation must not expand the size accepted by another operation family.

## Canonical digest boundary

Retain `shared.contracts.operation_envelope.canonical_payload_digest` as the shared public entry point.
Build on SDK `runtime.canonical_digest`, which already supplies the common sorted, compact JSON and SHA-256 implementation.
SDK code must never import platform `shared` code.
Shared JSON digest callers should converge through the shared entry point, including current direct SDK callers.
Domain helpers may still select the projection, adapt an existing return spelling, or translate an existing exception.
They must not contain independent JSON hashing implementations.

| Current owner | Existing bytes and return value that must survive |
| --- | --- |
| `contracts/operation_envelope.py`, `contracts/schemas/_raes_validation.py` | Sorted compact JSON, ASCII escaping, UTF-8, `sha256:` prefix; current `json.dumps` defaults permit non-finite floats |
| SDK `runtime.canonical_digest`, `contracts/raes/completion_evidence.py` | Sorted compact JSON with ASCII escaping, UTF-8, non-finite floats rejected, `sha256:` prefix |
| `contracts/range_cells.py` | Sorted compact JSON with literal Unicode, UTF-8, non-finite floats rejected, `sha256:` prefix |
| `audit/integrity.py` | Its explicit normalized record projection, literal Unicode, finite JSON, and unprefixed 64-character hexadecimal digest |
| `capacity/catalog.py` | Existing sorted projection and six-decimal numeric strings; first 16 hexadecimal characters without a prefix |
| `contracts/subnet_coordination.py` | Newline-separated version/network/prefix/subnet bytes; authored subnet order is significant; this is not a JSON digest |

The required extensibility seam is keyword serialization options on the existing digest helper, specifically `ensure_ascii` and `allow_nan`.
Keep existing SDK defaults and shared compatibility defaults unchanged through delegation.
Callers select their existing options explicitly; a caller-controlled request must not choose the canonicalization profile.
Preserve prefix removal and truncation in domain projections, rather than adding an algorithm or encoding registry.

One obvious future Unicode-bearing contract can then use the existing helper without editing its algorithm.

Non-finite compatibility is a current mismatch, not permission to admit NaN at new ingress boundaries.
Do not silently tighten a retained digest contract while claiming a behavior-preserving refactor.
Any hardening that changes accepted retained values needs a separate compatibility decision.

Do not hash Pydantic's JSON text, normalize Unicode, sort arrays, use `default=str`, or change float formatting.
These actions can change identity while leaving visually similar JSON.
Byte-budget serialization is also not necessarily digest serialization: sidecar budgets currently include JSON spacing.
Preserve each byte limit under its current serializer.

Keep `shared/migrations/0020_audit_integrity_chain.py` frozen for reproducible upgrades.
It deliberately implements the historical canonicalization-v1 profile independently of mutable runtime code.
Raw artifact checksums, ciphertext checksums, archive checksums, naming hashes, and signed continuation encoding are separate protocols.
`safe_log_fingerprint` is a random per-process correlation token, not a content digest.
None should be routed through JSON hashing to satisfy a textual count.

## Cross-cutting layers

The refactor changes validation mechanics inside existing trust boundaries.
It introduces no endpoint, executable adapter, network connection, store, or credential transport.

```mermaid
flowchart LR
  HTTP[Authenticated request and bounded JSON] --> Service[Owning service authorization]
  Service --> Input[(Immutable operation input and outbox)]
  Input --> Worker[Exact-generation worker parsing]
  Worker --> Executor[Existing cloud and guest executors]
  Executor --> Result[(Append-only result inbox)]
  Result --> Apply[Engine digest, ownership and generation checks]
```

Paths in this table are relative to `shifter/shifter_platform/` unless marked as repository-root paths.
Grouped filenames share the stated package or directory.

| Layer and canonical incumbents | How the intended design satisfies the boundary |
| --- | --- |
| HTTP admission: `config/_drf_settings.py`, `shared/api_tokens`, `shared/credentials.py`, `shared/authorization`, owning domain services | Preserve authentication, principal scope, credential ceilings, and authorization. A valid model proves shape, not permission or trusted provenance. |
| Raw JSON and request DTOs: `shared/api/strict_json.py`, `shared/api/closed_serializer.py`, `shared/raes/json_ingress.py`; SDK `decode_message` | Retain byte/depth bounds, duplicate-member rejection, and finite-number checks before model validation. A model cannot recover duplicate keys already discarded by decoding. Standalone contracts must not import the RAES parser facade. |
| Native contract composition under `shared/contracts/`: `operation_envelope.py`, `operation_results.py`, `operation_result_payloads.py`, `persisted_envelope.py`, `schemas/persistence.py` | Keep transport, payload, persisted spec, and SDK protocol distinct. Preserve accepted versions, dynamic envelope budgets, step order, key sets, and legacy cleanup projections. |
| Launch and persistence: `engine/services/_launch`, `_launch_authority`, `_operation_apply`; repository-root provisioner `db/operation_input.py`, `db/appends.py` | Keep immutable input, authority binding, SQL discriminator agreement, generation fencing, append-only grants, replay conflict detection, locks, outbox/inbox, and transactions unchanged. Hash validated owner projections at the existing boundary. |
| Identity and access: `shared/verified_identity.py`, `shared/contracts/remote_access.py`, `shared/contracts/vpn_pki.py`, `shared/contracts/range_credentials.py` | Keep protocol verification before identity construction, logical targets separate from endpoints, strict ownership/readiness/version checks, profile allowlists, and private-key rejection. Secret references never grant access themselves. |
| Secret-safe sidecars: `shared/contracts/schemas/_raes_validation.py`, `shared/contracts/schemas/raes_operation.py`, `shared/schemas/raes_package_source.py`, archive consumers in `shared/raes` | Reuse recursive secret-key/value rejection, diagnostic allowlists, single-line bounds, provenance limits, and the record-kind/version rules for each family. Typed JSON alone does not provide these controls. |
| Configuration: repository-root `shifter/installation/warm_pool.py`, `range_egress.py`, and `registry.py`; `config/_cloud.py`, `config/_env_manifest.py`, `shared/contracts/warm_pool/policy.py`, `shared/capacity/catalog.py` | Preserve install-time validation, rendered runtime shape, composition-root backend selection, narrowing-only overrides, and runtime revalidation. No environment variable or binding shape needs to change. Reuse incumbent projection/parity tests instead of a competing configuration model. |
| Host and workload exposure: `shared/cloud/sensitive_env.py`; `shared/cloud/kubernetes/` modules `_job_manifest.py`, `_secrets.py`, `_runner.py`; `shared/contracts/guest_probe.py` | Preserve `split_env`, per-Job Secret references, pinned Job identity, bounded streams, host-key checks, timeouts, and verified cleanup. Do not put model dumps, tokens, private keys, or rejected payloads in argv, literal Pod environment values, events, or probe diagnostics. |
| Errors: `shared/contracts/exceptions.py`, existing family errors, `shared/api/errors.py`, `shared/errors.py`, existing opaque PKI/worker parsers | Translate Pydantic failures into the existing boundary exception and authored bounded message. Keep error codes, public detail rules, and request correlation. Do not expose Pydantic input, context, arbitrary key paths, or exception strings. |
| Logs and audit: `shared/contracts/log_sanitize.py`, `shared/contracts/range_escape.py`, `config/logging.py`, `shared/audit/integrity.py` | Reuse current sanitizers, safe IDs, diagnostic codes, and audit projections. Log at existing owning boundaries; add no payload logging, new metrics labels, or generic validation event stream. Keep audit-chain bytes unchanged. |
| Packaging and enforcement: `.importlinter`, `.github/quality-path-filters.yaml`, `.pre-commit-config.yaml`, root `pyproject.toml` and `uv.lock`, runtime Dockerfiles | Keep `shared.contracts` Django/DRF-free and package initializers inert. Provisioner and preparation images already include the SDK and Pydantic. Preserve hash-pinned exports, Python 3.12 compatibility, selected-file image copies, and consumer quality routing. |

Exception translation needs particular care: several callers persist or interpolate `str(exc)` from existing contract errors.
Examples include provisioner `db/operation_input.py` and Engine `_operation_apply/applier.py`.
Passing Pydantic errors directly to those callers would create a new disclosure path.
The shared exception's `value` handling truncates text; it does not redact secrets.
Do not supply rejected input as that argument.

`repr=False` and `hide_input_in_errors` do not make all structured error exports or custom messages safe.
Suppress foreign error chaining where the incumbent opaque boundary requires it; use authored messages rather than serializing parser exceptions.

## Evidence required from implementation

Reuse existing behavior tests under `tests/shared`, including schemas, RAES, capacity, identity, network, access, and warm-pool suites.
Reuse Engine operation-application tests and provisioner input/result and wire-contract tests.
SDK runtime tests and installation/runtime projection tests cover changes to shared digest or configuration semantics.
Preserve ADR-019's external-boundary mocking rule; do not add internal patch targets to support the new model layout.

Compatibility evidence must include fixed expected bytes and digest values, rather than computing expectations with the replacement helper.
Include literal Unicode, key ordering, list ordering, timestamps, null/absent fields, numeric edge cases, and every existing output spelling.
Exercise retained operation inputs/results, replay conflicts, scenario artifacts, audit-chain verification, and migration/runtime agreement.
Negative tests must cover boolean/integer confusion, coercion, nested extras, missing version-specific fields, malformed UUIDs, size bounds, and secret-bearing invalid input.
Check direct constructors and public parser return types, not only model field declarations.
Targeted mutation testing must exercise strictness, closure, digest options, and secret-rejection predicates.

The implementation must pass repository ADR enforcement and the applicable native checks from `AGENTS.md`.
Python import changes require Import Linter; changed code requires the existing Ruff and consumer checks.
Fresh-process imports without Django settings and selected-file image imports must still work.
No Terraform, Helm, deployment, or live-cloud change is required by this design.
This preflight does not claim that runtime or image qualification has been performed.

## Non-goals and prohibited shortcuts

Do not redesign authorization, RAES authoring, cloud workflows, result state machines, persistence, or application configuration.
Do not merge scenario intent, operation transport, runtime observations, deployment policy, and access authority into one universal model.
Do not add another shared base, parser framework, digest registry, dynamic exception factory, or copied validation hierarchy.
Do not weaken secret checks, accept ignored extension bags, alter historical migrations, or rewrite retained records to make parity pass.
Do not pull Django, DRF, provider clients, or RAES authoring tools into contract imports.
Keep scenario content and operational evidence in their owning repositories; use synthetic compatibility fixtures here.

## Library references

- [Pydantic strict validation](https://docs.pydantic.dev/latest/concepts/strict_mode/) explains differences between Python and JSON validation.
- [Pydantic dataclasses](https://docs.pydantic.dev/latest/concepts/dataclasses/) describes dataclass validation and its differences from models.
- [Pydantic errors](https://docs.pydantic.dev/latest/errors/errors/) documents input-bearing error details.

The checked-in lock and package manifests remain authoritative for the version used by implementation.
