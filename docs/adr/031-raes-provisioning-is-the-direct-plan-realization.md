# ADR-031: RAES provisioning is the direct plan realization path

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

A compiled RAES ProvisioningPlan produced by the exact PyPI-pinned runtime
inside shared.raes is serialized and realized directly by the engine/provisioner
through accessors that mirror the reference RAES backends. Shifter introduces no
parallel SDL, re-modeled provisioning schema, feature flag, or alternate RAES
path. The RAES-owned conformance suite is the primary oracle.

## Rules

### ADR-031-R1

The RAES module family supplied by the raes distribution (raes, raes_contracts,
raes_runtime, raes_processor, raes_conformance, and raes_backend_protocols) may
be imported only within shared.raes. The cms, engine, mission_control, ctf,
management, engine provisioner, and standalone preparation worker must consume
RAES realization through the serialized RAES ProvisioningPlan and shared seams,
never by importing those modules. Enforced by an import-linter forbidden
contract and the ADR guard in CI.

### ADR-031-R2

RAES catalog launchability, dispatch, engine consumption, and provisioner
realization are one direct current path. They must not be gated by a retired
selector or accompanied by an additive old-contract branch.

### ADR-031-R3

RAES realization consumes the compiled RAES ProvisioningPlan directly; Shifter
must not introduce a parallel SDL or a re-modeled provisioning schema (see
ADR-032). The Shifter RAES RuntimeTarget backend must pass the RAES-owned
conformance suite: the provisioning-only fixture gate (run_fixture_suite) and a
live target probe (run_target_conformance) that requires a non-empty
changed_addresses set and at least one PROVISIONING snapshot entry. Conformance
verdict logic must not be reimplemented in Shifter.

### ADR-031-R4

RAES backend diagnostics and operation evidence must be bounded, single-line,
and free of backend realization detail (no terraform, ssm, ami-, cidr, subnet,
secret, password, credential, or token substrings). Image ids, machine sizes,
subnet allocation, provider configuration, and secrets are backend-owned
realization and must not surface as authored RAES semantics or as evidence.
Restricted tenant trial archives are a separate custody boundary (ADR-031-R7);
they do not widen operational sidecar, diagnostic, audit or public projection
allowlists.

### ADR-031-R5

The RAES launch service reuses the existing ownership, active-range, audit, CMS
Request, RangeInstance, status-event, and Mission Control boundaries. The
backend manifest declares only terms genuinely realized. Provisional snapshots
echo exact authored concern values required by the runtime non-approximation
gate, and account-feature realization remains evidence-backed and free of
authored values in diagnostics.

### ADR-031-R6

The #1310/#1311 hard cut makes the RAES package-source registry the only
scenario catalog and launch authority. The public create_range seam always
dispatches a conformance-passed, digest-bound RAES package; no catalog selector,
native-provisioning flag, legacy YAML/DB authoring path, CyberScript fallback,
or same-schema rollback branch exists. Provision, status, and teardown select
from persisted validated RAES range state. Private packs are installed
independently through the tenant ingestion boundary; cloud qualification remains
separately required.

### ADR-031-R7

Tenant trial archive intake (#2740) uses the existing ObjectStorage abstraction
and an explicitly configured approved tenant destination. CMS owns authorized
custody and receipt metadata; portable run/evidence and sealed inventory
contracts remain upstream-owned behind shared.raes. Preserve original records
and declared evidence, including failed/partial attempts and honest loss
disclosures, with scenario credentials and source content preserved unchanged.
Publish a durable collection receipt atomically only after all declared present
bytes are verified at the destination. Tenant-scoped identity plus identical
bytes is idempotent; changed committed bytes conflict. A collection receipt
permits disposal of the worker evidence copy, not trial success, range
readiness, resource reuse or cloud cleanup. Retention and incomplete-transfer
recovery are explicit and independent of pack removal and operational sidecar
expiry. No legacy experiments runtime, duplicate scientific schema, automatic
upload destination or new storage service is introduced. Boundary and
provider-precondition caveats:
docs/architecture/experiments-trial-archive-intake-boundary-2740.md.

### ADR-031-R8

Pack experiment admission (#2742) consumes released env-packs experiment loading
and RAES trial compilation, validation, instantiation and schedule/isolation
contracts behind shared.raes. CMS owns tenant-authorized immutable scientific
inputs and minimal fenced entry/attempt persistence; scientific identities,
selections and allocation never depend on placement, reload or claim retries.
Native credentials, approved archive destination/retention, supported
apparatus/participant configuration, finite study bounds and trusted
configurable concurrency limits remain independent admission gates. Serial is
the default without upstream isolation proof; a ceiling is not live capacity,
provider quota or execution permission. Reuse existing scoped authority,
database immutability guards, claim/lease patterns, safe errors/audit and
archive custody; no legacy experiments runtime, duplicate scientific
schema/enumerator, silent study reduction/partitioning or remote executor is
introduced. Replacement design and implementation documentation obligations:
docs/architecture/experiment-admission-boundary-2742.md.

## Enforcement

- ci
- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1262`
- `https://github.com/Brad-Edwards/bigrae/issues/1264`
- `https://github.com/Brad-Edwards/bigrae/issues/1563`
- [ACES RuntimeTarget and Backend Manifest Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-runtime-target-backend-manifest-preflight-1233.md)
- [ACES Backend Manifest Realizability Ledger Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-backend-manifest-realizability-preflight-1563.md)
- [ACES Account Credential Realization Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-account-credentials-preflight-1560.md)
- `docs/architecture/experiments-trial-archive-intake-boundary-2740.md`
- `docs/architecture/experiment-admission-boundary-2742.md`
- `docs/architecture/experiment-admission-design-2742.md`
- `docs/technical/shifter_platform/experiment-admission.md`
- `docs/how-to/admit-pack-experiments.md`
- `shifter/shifter_platform/cms/migrations/0076_experiment_input_guards.py`
- `shifter/shifter_platform/cms/services/_experiment_batches.py`
- `shifter/shifter_platform/shared/raes/experiment_admission.py`
- `shifter/shifter_platform/tests/cms/test_experiment_admission_postgres.py`
- `.importlinter`
- `shifter/shifter_platform/shared/raes/domain_topology.py`
- `shifter/shifter_platform/shared/raes/runtime_target.py`
- `shifter/shifter_platform/shared/raes/dispatch_port.py`
- `shifter/shifter_platform/shared/raes/package_loader.py`
- `shifter/shifter_platform/cms/services/_raes_range_create.py`
- `shifter/shifter_platform/cms/scenarios/registry.py`
- `shifter/shifter_platform/config/_raes_settings.py`
- `shifter/shifter_platform/tests/shared/raes/test_backend_conformance_gate.py`
