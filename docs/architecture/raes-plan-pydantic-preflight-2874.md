# Provisioner plan validation boundary (#2874)

Status: architecture preflight and design guidance, 2026-12-13.
Baseline: `15caa5e7d`. This explanation records constraints before implementation.
It does not establish delivery or live qualification.

[Issue #2874](https://github.com/OpenRAE/bigrae/issues/2874) replaces manual plan parsing with Pydantic validation without changing the plan wire format.
The issue's `raes_plan*.py` names predate the responsibility packages.
The current boundary is `shifter/engine/provisioner/realization/plan/reader.py::parse_plan`.
ADR-001, ADR-024, ADR-031, ADR-032 and ADR-043 already cover this design.
No new ADR, interface contract, or enforcement exception is needed.
The machine-checked architecture model remains ADR-032's `raes-plan-accessor-boundary/v1` in `docs/adr/index.yaml`.

## Decision and ownership

Use the provisioner's existing Pydantic dependency to validate serialized data inside `realization.plan`.
These consumer models replace structural readers; they do not define new authored intent.
Keep `shared.raes.runtime_target.serialize_provisioning_plan` as the producer and RAES as the semantic owner.
The worker must not import `raes`, `raes_contracts`, other RAES packages, Django, or portal services.
Its image contains only the inert `shared` initializer and `shared.contracts`, alongside the existing installation package and adapter SDK.

Keep the existing `parse_plan` entrypoint and frozen realization value objects in `types.py` and `composition.py`.
Their consumers use dataclass construction, tuples, equality, and `dataclasses.replace`.
Replacing these outputs with `BaseModel` objects adds unrelated compatibility risk.
Validate the wire once, then construct the existing process-local projection.
Do not persist, publish, hash, or dispatch a model dump in place of the original serialized plan.

Use typed fields, literals, constrained values, and resource-type discrimination for type and key validation.
Use ordinary Pydantic validators for normalization and relationships that field declarations cannot express.
Do not move the old `isinstance`, `.get`, and key-set parser into a model validator and call that migration complete.
An envelope with `payload: Any` followed by the unchanged manual parser also fails the issue's outcome.
Opaque upstream metadata can remain data where the existing contract deliberately checks only its outer shape.
Do not recreate the complete RAES authoring schema to validate unused internals.

Keep one owner for each invariant in the worker.
`contract`, `resources`, `values`, `domain`, `addressing`, `acl`, `services`, and `composition` contain the incumbent rules.
Replace structural checks rather than retaining two independent versions.
Retain relationship and backend policy functions where they already belong.
There is no reason to extend this refactor into shared cloud declaration parsers or introduce a generic validation framework.
Producer admission and worker validation remain separate trust boundaries; that deliberate revalidation is not duplicate workflow logic.

## Data flow and layers

The existing flow is authored content → RAES admission → serialized plan → immutable operation input → worker validation → realization → verified result.
Plan parsing establishes supported input, not caller authority or successful realization.
The following incumbents remain separate gates.
Platform paths below are relative to `shifter/shifter_platform`; worker paths are relative to `shifter/engine/provisioner`.

| Layer | Canonical incumbent and required behavior |
| --- | --- |
| Authentication and authorization | Native CMS admission, `shared.authorization`, Engine `services/_launch/payload_authority.py`, `_launch_authority`, and `_launch/generation.py` retain principal, scope, custody, and generation checks. A valid plan grants no action or cloud authority. Do not derive parser mode from authored data. |
| Producer semantics and capability admission | `shared.raes.runtime_target`, `manifest`, `composition_envelope`, and `domain_topology` retain upstream validation and supported-effect checks. Pydantic acceptance cannot widen capabilities, admit incremental effects, or replace these diagnostics. |
| Persistence and transport | Worker `db/operation_input.py`, `shared.contracts.operation_envelope`, and `shared.contracts.raes.operation_input` select and validate the exact operation/request pair. Preserve immutable inputs, discriminator equality, canonical digests, closed sidecars, and collection limits. No latest-row lookup, ORM access, mutable fallback, or new plan store. |
| Plan compatibility | Worker `realization/plan/contract.py` owns reviewed transport/producer pairs. Select compatibility before payload access. Preserve current authority, constraint, selected-carrier, operation-equality, and dependency checks. A syntactically valid digest is not independent proof of provenance. |
| Plan identity and topology | `resources.py`, `values.py`, `domain.py`, and `addressing.py` own address equality, duplicate aliases, resolved references, topology consistency, account policy, and static-address rules. Preserve canonical addresses and authored ordering. Provider-safe names belong downstream. |
| Runtime and provider admission | `realization/range/cloud.py`, `gcp/project/runtime.py`, `shared.contracts.gcp_runtime_plan`, and provider realizers retain cloud admission and project leases. `cloud_admitted` is trusted lifecycle state after complete cloud preflight. Parsing must finish before provider, Terraform, secret, or guest mutation. |
| Backend configuration | Worker `config/_env.py`, `_crypto.py`, `_gce/`, `_gdc.py`, and `_gcp_backend.py`, plus `installation.registry`, retain provider selection and typed configuration. RAES fields cannot become environment settings, backend overrides, or executable adapter bindings. |
| Launch environment and OS | Engine `launch_commands.py`, `ecs/_env.py`, `shared.cloud.sensitive_env`, and `shared.cloud.kubernetes._job_manifest` retain command and environment projection. The chart's `validatingadmissionpolicy-provisioner-jobs.yaml` remains authoritative for Job shapes. Keep identifiers in argv and sensitive values in the existing Secret-reference path. No plan, token, or content in argv or new env binding. |
| Secrets and sidecars | `shared.contracts.raes` binding contracts, `runtime_plugin_binding`, `runtime_plugin_preparation`, worker `config._crypto`, and existing secret-store/guest helpers retain custody and encryption. Delivery, participant access, artifacts, and prepared values remain separate from authored intent. Keep prepared-plan admission and joins; do not strip fields before those consumers inspect them. |
| Errors and observability | `RaesPlanError`, `realization/range/contract.py::_classify_failure`, `logging_config.py`, and `log_redact.py` remain the worker boundaries. Shared result contracts and `shared.api.errors` retain safe public envelopes. Preserve request/operation correlation and existing reason codes. Never expose raw validation input. |
| Results, audit, and readiness | Existing result append/inbox/applier paths, `shared.audit`, `shared.raes.completion`, and worker `realization/plan/snapshot.py` retain terminal evidence. Parsed intent is not provider state, composition verification, readiness, or verified cleanup. Do not serialize validation models into results. |

The transport limit is not uniformly 256 KiB.
`shared.contracts.operation_envelope.envelope_byte_limit` permits 16 MiB for native RAES inputs, including the rotation projection.
Other envelopes retain the 262144-byte limit.
The plan contract also bounds semantic collections to 65536 entries.
Respect those incumbents; avoid repeated JSON round trips, complete-plan copies, or unbounded error rendering.

## Compatibility and security details

### Version and execution context

Fresh realization accepts only `raes-provisioning-plan-v2` with producer `12.0.0` at this baseline.
Cleanup additionally accepts the exact previous v2 producers `11.0.1`, `10.7.2`, `10.6.0`, `10.2.0`, and `3.5.0`.
The isolated v1 / `2.0.0` cleanup view retains its name and `publickey` normalization.
It must not rewrite persisted bytes, compiled addresses, or deterministic secret identities.
Do not widen compatibility to a version range or let old producers reach provision or activation.

Keep `cleanup_only` and `cloud_admitted` as explicit keyword arguments supplied by the existing callers.
They are the necessary extension seam for operation-specific validation.
Pass trusted context to validation when needed; never add these flags to the wire or use mutable global switches.
Check provision, destroy, activation, EC2 realization, and credential rotation callers; cleanup compatibility must never become their shared permissive default.
Keep admitted cloud-only nodes separate from VM nodes through the existing `cloud_nodes` projection and cloud graph checks.

Future reviewed producer pairs belong in the incumbent compatibility selection, with exact fixtures.
Future resource variants belong beside their existing resource-type discriminator and capability gate, without changing unrelated provider callers.
No dynamic model registry, plugin discovery, new environment selector, or common provider framework is needed.

### Scalar, shape, and presence semantics

Pydantic's normal coercion is not the worker's security policy.
Use strict scalar fields where the current reader rejects strings, booleans, or floats.
For example, `True` cannot become a port or node count, and `"2"` cannot become CPU sizing.
Keep finite-number checks and whole-valued CPU semantics; positive RAM can be an integer or float.
Preserve the current RAM conversion and minimum, with absence left for backend defaults.
[Pydantic strict mode](https://docs.pydantic.dev/latest/concepts/strict_mode/) provides field-level controls.

Do not enable global whitespace stripping or coercion across identity, inline content, and credential-policy fields.
Defaults that require validation must also pass their field constraints; Pydantic does not validate defaults automatically.

Do not apply blanket tuple strictness to decoded JSON lists.
The boundary receives Python dictionaries; `model_validate_json` has different strict-mode behavior.
Keep declared container forms explicit, validate their elements, and produce tuples only for the existing realization outputs.
Do not use a JSON round trip to evade a type check.

Omission, null, empty, and malformed presence are distinct where the existing contract distinguishes them.
Examples include omitted/null count becoming one, source/sizing remaining absent, and empty compiler OS terms remaining unspecified.
Omitted network selection is open; an explicitly empty network list is closed.
Preserve `networks` versus `links` precedence and source string versus named-object forms.
Use field presence where needed; adding defaults must not erase that distinction.

Declare extra-field behavior for each shape.
Authority rows and realization-envelope identities already have closed fields.
Producer payloads also carry fields beyond the realization projection.
Do not blindly forbid valid producer metadata or silently discard data needed for later admission and digest comparison.
Do not inherit `shared.contracts.schemas.SpecBase`: its entity name/UUID rules do not describe an RAES wire resource.
Likewise, installation's private `_ContractModel` is not a general application base.

There are existing permissive readers to resolve against ADR-032 and released fixtures.
`composition._mapping`, `_opt_str`, and `_str_tuple` can discard malformed values; `acl.build_node_acls` ignores a malformed collection.
`resources.collect_resources` checks resource types and addresses but does not check the serialized `domain`.
Read-only synthetic probes confirmed acceptance of a wrong resource domain and a malformed ACL collection at this baseline.

Do not preserve those gaps as deliberate policy merely to match the old implementation.
Reject malformed present values and wrong domains under ADR-032-R7, while retaining valid released and reviewed cleanup shapes.
Synthetic fixtures sometimes omit `domain`; distinguish fixture shorthand and permitted legacy omission from an explicitly wrong domain.

### Relationships and policy

Preserve resource map-key/address equality, supported types, address/alias uniqueness, and every node/network/composition join.
Retain topology signatures, controller cardinality, member reachability, authority-account ownership, and dependency alias resolution.
Keep reserved management-account protection, portable usernames, credential strategies, password-strength policy, domain policies, and SPN uniqueness.
Use the existing regexes, vocabularies, and `ipaddress` rules rather than approximate replacements.

Preserve operation/resource payload equality before normalization can hide differences.
Defaults, omitted fields, discarded extras, or normalized strings must not make divergent wire payloads appear equal.
Keep supported fresh-create actions, refresh/order relationships, authority pointer syntax, recursive-carrier pairing, and substrate constraints.
Shape validation of recursive metadata must not become a second upstream constraint interpreter.
Selected realization-envelope identity and configuration digests must still match the plan identity.

ACLs and services remain different contracts.
Preserve ACL action/protocol normalization, wildcard-port restrictions, endpoint resolution, and direction defaults.
Services retain strict integer ports, bounded names, normalized TCP/UDP, duplicate-binding rejection, and no unknown-protocol fallback.
Downstream firewall precedence and concrete same-range CIDR checks remain mandatory.
A service port is not a guest installation request or participant-access grant.
Static addressing retains singleton/primary-network rules, canonical IPv4 membership, and provider-reserved address checks.

### Validation errors

Catch Pydantic `ValidationError` at the parser boundary and translate it to the existing `RaesPlanError`.
Pydantic supplies the validation failure; the domain error preserves the existing caller contract.
Use bounded authored diagnostics and suppress the raw exception chain with `from None`.
Do not create a second exception hierarchy or add plan errors to the safe-message allowlist merely to show their text.

Never log or return `str(exc)`, `repr(exc)`, `exc.json()`, raw `exc.errors()`, or the rejected model.
Nested error inputs can contain complete plan content, source locators, prepared secret values, and unknown keys.
Dynamic resource-map keys and extra-field locations are also untrusted input.
Use fixed schema-owned categories; if locations are retained, mask dynamic keys and cap their count and length.

The installation contract's `_config_issues_from_validation_error` demonstrates masking unknown keys, but its `ConfigIssue` API belongs to installation.
The shared telemetry policy loader demonstrates translation at the owning boundary; do not import its private policy helper.
Reuse these patterns without introducing a generic error service.

[`hide_input_in_errors`](https://docs.pydantic.dev/latest/api/config/#pydantic.config.ConfigDict.hide_input_in_errors) is defense in depth, not complete redaction.
It does not make arbitrary validator messages or dynamic error locations safe.
The entrypoint lets failures reach stderr, and `ECSFormatter` renders exception stacks when requested.
Sanitation must therefore hold for the raised domain error, not only the durable result envelope.
`safe_log_value` prevents log injection; it does not remove confidential data.

## Design

### Model layout

Each module keeps its incumbent invariants and declares the wire models for its shape.
The models are frozen and process-local.
Scalar fields use strict types; containers accept a list or a tuple.

| Module | Wire models | Retained relationship and policy rules |
| --- | --- | --- |
| `wire` | Base models and shared constrained types | None |
| `contract` | Version header, envelope, carrier identities, authority rows, substrate constraints, operations | Reviewed version pairs, legacy cleanup view, operation equality, dependency and identity joins |
| `resources` | Serialized resource with the `provisioning` domain and a supported type | Map-key equality, payload dispatch, dependency aliases, topology signatures |
| `values` | Node and network payloads | Name fallback, sizing conversion, image and OS projection, alias lookup |
| `acl`, `services` | ACL and service-port entries | Vocabulary normalization, wildcard ports, duplicate bindings |
| `addressing` | Node static-address properties | Singleton, primary-network, and provider-reserved address rules |
| `composition` | Content, account, and feature payloads | Target fallback, portable and reserved usernames |
| `topology` | Domain-topology carrier | Topology signature |
| `domain` | None | Controller, member, authority, and account policy |
| `reader` | None | Orchestration and the `ValidationError` to `RaesPlanError` translation |

The envelope model keeps each resource payload as a raw mapping.
The operation check compares the canonical JSON of the raw payloads, so normalization and Python equality cannot hide a difference.
The reader then validates each payload against the model for its resource type.
The existing frozen dataclasses stay the parser output.

### Data flow

```mermaid
flowchart LR
  subgraph platform[Platform trust zone]
    P[shared.raes serializer]
  end
  subgraph store[Operation input store]
    S[(Immutable operation input)]
  end
  subgraph worker[Provisioner worker trust zone]
    H[Version header and compatibility selection]
    E[Envelope models]
    T[Typed payload models]
    R[Relationship and policy checks]
    V[Frozen realization projection]
    X[Bounded RaesPlanError]
    C[Provider realization]
  end
  P -- serialized plan --> S
  S -- range_config mapping --> H
  H -- selected version pair --> E
  E -- raw resource payloads --> T
  T -- validated payloads --> R
  R -- process-local values --> V
  V -- realization intent --> C
  H -- rejection --> X
  E -- rejection --> X
  T -- rejection --> X
  R -- rejection --> X
```

The worker trust boundary is between the store and the version header.
No flow leaves the worker zone before validation completes.

### Threats and controls

| Threat | Control | Verification |
| --- | --- | --- |
| Type coercion makes a wrong value valid, for example `True` as a port | Strict scalar fields and finite-number checks | Strict-scalar tests |
| Normalization or Python equality hides divergent operation payloads | Canonical JSON equality of raw payloads before typed validation | Operation divergence tests |
| A malformed present value becomes a backend default | Typed optional fields and presence checks | Malformed-presence tests |
| A wrong resource domain enters realization | `domain` literal on the resource model | Wrong-domain test |
| Error text discloses plan content or dynamic keys | Fixed error categories, masked dynamic locations, suppressed chains | Sentinel redaction test |
| A version-skewed plan reaches realization | Header selection before envelope and payload validation | Version-selection tests |

## Evidence required of implementation

Reuse existing synthetic tests instead of a new harness.
Worker suites cover `test_raes_plan`, `test_raes_plan_contract`, `test_raes_service`, and `test_raes_snapshot`.
Retain operation-input, runtime-plugin preparation, GCE/EC2, range lifecycle, and failure-classification tests for the affected seams.
Platform `tests/shared/raes/test_plan_provisioner_parity.py` owns exact pins, released public accessors, and producer/consumer parity.
Some tests call private reader helpers; update them to observe the replacement boundary without restoring dead parsing helpers.

Evidence must cover malformed nested fields, unknown types/domains, unhashable discriminators, strict scalars, non-finite sizing, and missing/null/empty differences.
Include operation divergence that normalization could conceal, cleanup-only compatibility, prepared inputs, and cloud-admission context.
Confirm rejected input leaves the original dictionary unchanged and causes no provider, secret-write, Terraform, SSH, or guest mutation.
Place synthetic confidential sentinels in values and dynamic keys.
Assert their absence from errors, chains rendered to stderr, captured logs, and result diagnostics.
Targeted mutations of version selection, coercion, reference checks, and redaction must make the owning tests fail.

Check large valid inputs and invalid collections against existing transport limits without duplicating full payloads for diagnostics.
Keep module-size, Ruff, mypy, test coverage, and existing quality ownership gates.
The root `uv.lock`, provisioner `pyproject.toml`, and Dockerfile already supply Pydantic; no new dependency or release upgrade is required.
Run the required full ADR guard and import checks for the eventual source change.
Do not weaken `.importlinter`, `.pre-commit-config.yaml`, or `.github/quality-path-filters.yaml` to accommodate the models.

## Preflight verification

The unchanged worker passed 415 targeted parser, contract, service, snapshot, lifecycle, immutable-input, plugin, and GCE planning tests.
Platform producer/consumer parity passed 19 tests; one optional public-libvirt comparison skipped because that backend was unavailable.
The full CI-level ADR guard passed.
Vale, the explicit-path STE checker, and whitespace checks passed for the guidance changes.
These are baseline and documentation checks, not evidence that the proposed Pydantic migration works.

## Non-goals

This change does not revise RAES semantics, supported capabilities, producer versions, transport versions, persistence, or public APIs.
It does not redesign provider realization, cleanup, credential handling, adapter execution, or tenant authorization.
It adds no migration, deployment setting, service, workflow, parser switch, or private scenario fixture.
No shell execution, content retrieval, secret resolution, database access, or cloud client construction belongs in a validation model.
No deployment or live qualification is authorized by this preflight.
