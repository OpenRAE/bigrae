# Shared contract validation: design (#2873)

Status: implementation design. Date: 2026-12-14.
Diataxis purpose: explanation for contributors.

This design replaces handwritten validators in `shared` with Pydantic v2 models for [issue #2873](https://github.com/OpenRAE/bigrae/issues/2873).
It builds on the [architecture preflight](shared-contract-validation-preflight-2873.md).
ADR-001, ADR-019, ADR-031, ADR-032, ADR-037, ADR-043, and ADR-044 govern these boundaries.
The change adds no ADR rule.

Paths are relative to `shifter/shifter_platform/` unless marked as repository-root paths.

## Decisions

1. Each contract stays in its owning module.
   A Pydantic model in that module validates the wire shape.
   The public parser, builder, return type, and exception class do not change.
   A model uses `CLOSED_STRICT` by default.
   A parser that accepted any `Mapping` or a tuple before uses `CLOSED_MAPPING` and makes each scalar field strict.
   Two read-only views keep their tolerance of unknown keys: the warm-pool policy JSON and the RAES plan image-key view.
2. `shared/contracts/model_validation.py` holds the field types that more than one contract uses.
   It also holds `validate_contract`, which translates a Pydantic error into the contract's own exception.
   `validate_contract` can pass trusted caller state to the validators as context, for example the step that pins a result status.
   `checked_by` runs an existing check function inside a model and gives its failure an authored message.
   The translated message contains field locations and authored text, never the rejected input.
   Type and bound failures use fixed phrases that name only the declared bound.
3. Repository-root `shifter/shifter_adapter_sdk/runtime.py` `canonical_digest` gets the keyword options `ensure_ascii` and `allow_nan`.
   The SDK defaults do not change.
4. `shared.contracts.operation_envelope.canonical_payload_digest` is the one canonical digest function in `shared`.
   It delegates to the SDK function and accepts the same two options.
   Each live JSON digest call site in `shared` calls it with the options that keep its current bytes.
5. These sites keep their own hash code, because they are not live JSON contract digests:
   the frozen audit migration `shared/migrations/0020_audit_integrity_chain.py`, raw file and ciphertext checksums,
   and the newline-joined subnet reservation fingerprint.
6. Functions with the names `_require_*`, `_bounded_*`, or `_coerce_*` that do runtime operations get new names.
   Their behavior does not change.

   | Old name | New name | Module |
   | --- | --- | --- |
   | `_bounded_connection` | `_deadline_connection` | `shared/email.py` |
   | `_bounded_probe` | `_output_capped_probe` | `shared/contracts/guest_probe.py` |
   | `_require_capability` | `_provider_with_capability` | `shared/cloud/__init__.py` |
   | `_require_absent_task` | `_verify_task_absent` | `shared/cloud/kubernetes/_runner.py` |
   | `_bounded` | `_diagnostic_text` | `shared/raes/runs.py` |
   | `_required_row` | `_fetch_one_row` | `shared/gcp_native_identity/database_duties.py` |

7. Two checks are not contract parsers, so they get no model.
   The RAES status adapter finds a known intent in a `StrEnum` value map.
   Content delivery preparation keeps its bucket configuration guard inline at its one call site.
8. Wire formats, persisted digests, and database operations do not change.
   The emitted wire formats do not change.
   Some parsers now reject input that they accepted before:
   for example, the range-escape report rejects unknown keys and a non-integer `elapsed_ms`.
   No production code parses an escape report, and `to_dict` output still parses.
   Error message text changes where the Pydantic translation gives a different phrase.

Scope: the acceptance criteria name `_require_*`, `_bounded_*`, and `_coerce_*`.
Validators with other names, for example `_validated_*` and `_require(condition, message)`, stay in `shared/contracts/raes/content_delivery.py`, `shared/contracts/raes/participant_access.py`, and the warm-pool modules.

## Architecture

### Components and interfaces

| Component | Location | Responsibility |
| --- | --- | --- |
| Contract field types | `shared/contracts/model_validation.py` | Closed model configurations, shared annotated field types, `checked_by`, and error translation |
| RAES record field types | `shared/contracts/schemas/_raes_validation.py` | Bounded reference, digest, optional UUID, and JSON size types for RAES sidecar records |
| Contract modules | `shared/contracts/`, `shared/schemas/`, `shared/capacity/`, `shared/verified_identity.py`, `shared/notifications.py`, `shared/cloud/aws/capacity_inventory.py` | One Pydantic model for each closed wire shape, behind the existing public parser |
| Digest entry point | `shared/contracts/operation_envelope.py` | `canonical_payload_digest`, the one shared canonical JSON digest |
| SDK digest | Repository-root `shifter/shifter_adapter_sdk/runtime.py` | Sorted, compact JSON with SHA-256 and the two serialization options |
| Structural tests | `tests/shared/test_contract_validation_inventory.py` | Fail when a validator name or an independent JSON digest returns to `shared` |

### Validation sequence

1. The caller gives a raw object to the public parser.
2. The parser calls the model through the error translation function.
3. Pydantic rejects extra keys, missing keys, wrong types, and constraint failures.
4. Field and model validators apply the semantic rules that a constraint cannot express.
5. On failure, the parser raises the contract exception with a bounded message.
6. On success, the parser returns the existing result type.

### Failure behavior

Validation fails closed.
A Pydantic error never leaves the parser.
The contract exception does not chain the Pydantic error, because that error holds the rejected input.

## Data flow

```mermaid
flowchart LR
  subgraph Untrusted["Untrusted input"]
    Raw[Raw JSON object]
  end
  subgraph Contract["shared.contracts trust boundary"]
    Parser[Public parser]
    Model[Pydantic model]
    Translate[Error translation]
  end
  subgraph Trusted["Trusted consumers"]
    Engine[Engine and provisioner]
    Store[(Persisted record and digest)]
  end
  Raw -- payload --> Parser
  Parser -- payload --> Model
  Model -- validation errors --> Translate
  Translate -- bounded message --> Parser
  Model -- validated fields --> Parser
  Parser -- result --> Engine
  Engine -- canonical JSON --> Digest[canonical_payload_digest]
  Digest -- sha256 digest --> Store
```

The trust boundary is the public parser.
Input before the parser is untrusted.
Output after the parser has a valid shape, but it grants no authority.

## Security

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Contract closure | An extra key carries a secret or a provider value through a parser | `extra="forbid"` on each model | Tests send an extra key and expect the contract exception |
| Type integrity | A boolean or a numeric string passes as an integer | `strict=True` on each model, or on each scalar field of a `CLOSED_MAPPING` model | Tests send `True` and `"1"` to integer fields |
| Error text | A rejected secret value enters a log or a stored diagnostic | Translation uses field locations and authored text only, and suppresses the exception chain | A test sends a secret-shaped value and checks the message and the exception cause |
| Message size | A caller sends many or long unknown keys to make a large error message | Each echoed key name is cut to 64 characters, and a message lists at most 8 names | Tests send 40 long keys and a long mapping key and check the message |
| Persisted digests | A changed serializer breaks replay detection or the audit chain | Each call site keeps its serialization options | Tests compare fixed literal digests for each profile |
| Image imports | A new import pulls Django into the provisioner image | `.importlinter` contract for `shared.contracts` | Import Linter |

Residual risk: Pydantic error locations can name a key that a caller sent.
A key name is not a secret value, and each contract already rejects secret-bearing keys.

## Verification

- Structural tests enforce the two acceptance criteria.
- Fixed literal digest tests prove that each digest profile keeps its bytes.
- The existing contract tests prove that each parser keeps its accepted and rejected inputs.
