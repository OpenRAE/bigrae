# ADR-034: Uniform content-ingestion contract

## Status

Accepted.

## Scope

`repository`

## Decision

Content ingestion is one uniform, source-agnostic, entitlement-blind contract.
The pack is the universal unit and no ingestion origin is a privileged path.
Repo pack identity is bound to the canonical RAES associated-artifact digest at
registration and verified again before native launch. Artifact satisfaction
preserves the RAES exact, constrained, open, and absent author postures; the
backend chooses a realization only where the authored requirement permits it and
the selected backend declares support. Exact artifacts, existing backend
artifacts, upstream-published pack candidates, dynamic composition, and
explicitly permitted materialization specifications are possible mechanisms
rather than an exhaustive pull-or-bake choice. Acquisition transport,
satisfaction mechanism, and realization timing remain separate. Packs may carry
no images or parameterized experiment runs. Ingestion validates realizability
against the backend manifest and surfaces non-realizability to the author
without creating loopholes. An upstream-published artifact may be authoritative,
an allowed candidate, or an optimization; it is not inherently a cache or
rebuildable substitute.

## Rules

### ADR-034-R1

Registering a pack is a single source-agnostic, entitlement-blind operation;
packs from any origin (upstream-published, private, or self-authored) use the
identical import path and no ingestion origin is a privileged path.

### ADR-034-R2

Artifact satisfaction preserves RAES author intent: exact artifacts must be
honored, constrained requirements admit only conforming candidates, open
concerns may be delegated only to a capable backend, and absence is not an
implicit artifact request. Exact artifacts, existing backend inventory,
pack-published candidates, dynamic composition, and explicitly permitted
materialization specifications are possible mechanisms, not a closed
pull-or-bake menu. Acquisition transport and realization timing are independent.
Packs may carry zero images and may define parameterized experiment runs.

### ADR-034-R3

Ingestion validates realizability against the backend manifest and does not
create loopholes; non-realizable packs are flagged and surfaced to the author.

### ADR-034-R4

The portable RAES artifact requirement is semantic authority. An
upstream-published artifact may be the exact required artifact, an allowed
candidate, or an optimization over a reproducible path; it is not inherently a
cache, substitute, or rebuildable output. Entitlement for restricted or
privately distributed content is resolved at acquisition, outside the platform;
the platform contains no entitlement system. Platform-owned recipe acquisition
under ADR-034-R11 fetches only publicly available packages without credentials
and is not an entitlement system: the license relationship stays with the
deploying organization, and Shifter never republishes acquired bytes in an
image, pack, or registry.

### ADR-034-R5

A repo package_ref identifies a containment-checked pack root. Registration
validates the upstream pack contract and binds the advertised package_digest to
the exact canonical RAES associated-artifact inventory and bytes; native launch
verifies that persisted digest again before SDL resolution, parsing, planning,
or dispatch. Repo pack staging is immutable, and an object-backed pack becomes
launchable only after its resolver provides equivalent bounded extraction,
containment, immutable-object identity, contract validation, and digest
guarantees.

### ADR-034-R6

Source-backed RAES content is resolved and deterministically materialized only
while the containing pack is immutable, containment-checked, contract-validated,
and digest-verified. Every source must bind explicitly to pack-associated input
and a supported materialization format, except that a feature artifact source
with no pack projection entry may instead bind to a backend-owned artifact
acquired under ADR-034-R11; path/name/extension sniffing, filesystem-order
selection, and package-supplied executable code are prohibited. Materialized
bytes use the existing provider-neutral object-storage boundary under a
normalized content-addressed key, and only the immutable delivery identity
permitted by ADR-032-R3 crosses to the provisioner; Shifter does not add a
standalone artifact store or let guests access object storage.

### ADR-034-R7

Source-backed RAES feature artifacts reuse the uniform pack trust and delivery
machinery without becoming content placements. A versioned discriminated
projection binds feature type plus source name/version to an inventory-covered
deterministic payload and bounded data-only install policy; content and feature
entries keep distinct match semantics while sharing containment, size, digest,
content-addressed storage, authenticated guest transport, and readback.
Filename/extension inference, ambiguous wildcard resolution,
contributor-supplied executable installers/probes, and a parallel feature
artifact store are prohibited. The ADR-034-R11 acquired-artifact inventory is
not a parallel store: it records backend-owned artifacts whose bytes use the
same content-addressed storage, delivery binding, authenticated guest transport,
and readback.

### ADR-034-R8

Shifter must evaluate artifact satisfiability before provisioning and report
whether failure is due to an unavailable exact artifact, unsatisfied
constraints, unsupported open realization, missing locked input, unavailable
candidate, or unsupported backend mechanism. Long-running VM-image construction
never starts on the provisioning critical path; bounded backend composition may
occur during realization only when RAES author intent permits it and the backend
declares and evidences that capability.

### ADR-034-R9

Optional in-tenant artifact preparation (#1583) uses explicit upstream
permission and exact materialization profile/specification/input identity, a
separately authorized preparation operation and isolated worker, independent
output verification, and fenced admission into the existing backend inventory
before normal launch. Shifter maintains the adapters and concrete build material
needed by its supported scenarios. Built-in and private adapters use one
versioned preparation/admission interface; authorized private-pack ingestion and
administrator-controlled adapter installation remain possible after setup
without a Shifter release, platform rebuild or upstream publication. A pack
dependency grants neither executable installation nor tenant authority. Tenant
registration binds immutable manifest/adapter/image versions, backend/profile
support, input/output/verifier contracts and explicit grants; each operation
pins those identities. Upgrade, disable and retirement preserve exact-version
in-flight execution, provenance and bounded cleanup; cancellation or emergency
revocation fences admission. Runtime capability/admission projections remain
validated and tenant-confined under ADR-054; private extensions never widen the
provisioner identity or command policy or become public discovery metadata.
Existing admitted supply is reused without a worker; missing inventory, absent
concerns and exact/non-buildable artifacts never imply build permission. This
preparation boundary does not relax R6/R7's prohibition on executable
content/feature-delivery hooks and does not own publication, promotion,
replication or distribution (ADR-053).

### ADR-034-R10

Tenant organization admins may install and update content packs through the
tenant UI and session API. Uploads reuse uniform registration and canonical
validation, with bounded containment-checked extraction before immutable object
storage. Ownership is a Shifter sidecar separate from portable pack identity:
organization membership gates catalog reads, organization-admin authority gates
mutation, and launch binds the owning organization to the workspace. Staff
status alone never overrides tenant ownership. Revision updates require the
current digest, preserve previous objects and immutable range inputs, and
require adapter rebinding when the digest changes. Content upload never installs
executable adapters or grants provider authority.

### ADR-034-R11

A source-backed feature artifact with no matching pack projection entry may be
satisfied by a backend-owned artifact (RAES mechanism backend-owned-artifact, or
exact-artifact for an exact requirement; acquisition pull; timing
backend-preparation) that Shifter acquires with a platform-owned recipe. A
recipe is reviewed platform code mapping one known source name to an upstream
location, an integrity check, and an extraction rule; unknown source names fail,
and generic URL fetch, pack- or scenario-supplied recipes, and credentialed
upstream sources are prohibited. RAES semantics choose the version: exact is
honored exactly, constrained admits only a conforming version, and an
unspecified version with an open scope resolves deterministically to a
platform-configured default per source (never latest-at-fetch-time); the
resolved version is recorded in the range binding and evidence, and declared
permitted_routes are honored. Acquired bytes are verified against the upstream
integrity, stored under the existing provider-neutral content-addressed delivery
key, and recorded in an Engine-owned platform inventory row, beside the backend
image inventory (source name, resolved version, platform, object key, sha256,
byte count, upstream reference and integrity, state, attempt timestamps). Packs
and scenarios declare such software by name and version only and never bundle
its bytes.

### ADR-034-R12

Recipe acquisition runs before ranges need it and never needs an operator step:
registering or updating a pack triggers acquisition for its declared feature
sources, and deploy bootstrap does the same for registered packs. A request
first reuses a ready inventory row whose object is present with a matching
digest and downloads nothing; otherwise the first requester claims the row and
starts exactly one dedicated, isolated acquisition Job, and concurrent
requesters wait on that attempt rather than downloading again. Materialization
requires every declared feature to resolve to a ready artifact; a launch waits a
bounded time for an in-flight attempt, and an artifact that cannot be acquired
fails that range's materialization before any cloud mutation. Failure is per
range and never sticky: one range failing does not fail other ranges stamped
from the same scenario, and a later request starts a fresh attempt after a
bounded backoff.

### ADR-034-R13

Tenant pack removal is an organization-admin CMS service over organization-owned
registrations only; organization-less packs remain operator-managed. Refuse
non-terminal ranges, non-terminal events, pending or running launch schedules
and active operator warm-pool buckets that reference the catalog id, using
owner-domain projections through a fail-closed port. Every reference writer
takes the CMS admission fence (a share lock on the pack row) in the transaction
that commits the reference; removal takes the row without waiting. Hard-delete
the catalog row and its overlays; history keeps scalar identities, audit records
and runtime plugin pins, and only current pack selections are removed through
Engine. Record every uploaded archive in a pack-owned inventory, commit strict
request audit and the captured exact keys before destructive I/O, keep failed
cleanup retryable by a reconciler on the bucket-owning identity, and report
completion only after every captured live object is absent and completion audit
is durable. The pack bucket expires noncurrent generations through its lifecycle
rule. Never purge an organization prefix, infer ownership from a digest, or
conflate content uninstall with adapter retirement or shared artifact garbage
collection; acquired artifacts are shared retained supply. Unverified cloud
cleanup of a terminal range is not a pack reference, because teardown uses the
immutable compiled plan and retained pin.

## Enforcement

- agent-policy

## Evidence

- `docs/architecture/uniform-content-ingestion-contract.md`
- [Uniform Content Ingestion Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/uniform-content-ingestion-preflight-1578.md)
- [Shifter-owned environment pack consolidation: architecture preflight (#2550)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/environment-pack-consolidation-preflight-2550.md)
- [RAES Artifact-Requirement Resolution Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-artifact-requirement-resolution-preflight-1580.md)
- [RAES In-Tenant Artifact Preparation Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-in-tenant-artifact-preparation-preflight-1583.md)
- `docs/architecture/raes-in-tenant-artifact-preparation-design-1583.md`
- `docs/ops/artifact-preparation.md`
- `shifter/shifter_platform/shared/cloud/preparation_policy.py`
- `shifter/shifter_platform/tests/shared/cloud/test_preparation_installation_readback.py`
- `shifter/shifter_platform/tests/engine/services/test_preparation_controller.py`
- `shifter/packer/preparation/QUALIFICATION.md`
- [ACES Source-Backed Content Delivery Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-source-content-delivery-preflight-1564.md)
- [ACES Feature Artifact Delivery Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-feature-artifact-delivery-preflight-1565.md)
- `docs/architecture/product-development-surfaces.md`
- `docs/ops/content-ingestion.md`
- `docs/adr/index.yaml`
- `shifter/shifter_platform/cms/services/_tenant_pack_upload.py`
- `shifter/shifter_platform/tests/cms/test_tenant_pack_upload.py`
- [RAES Feature-Artifact Acquisition Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-feature-artifact-acquisition-preflight-2463.md)
- [Tenant pack removal architecture preflight (#2520)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/tenant-pack-removal-preflight-2520.md)
- `shifter/shifter_platform/cms/services/_tenant_pack_removal.py`
- `shifter/shifter_platform/cms/services/_pack_fence.py`
- `shifter/shifter_platform/cms/services/_pack_references.py`
- `shifter/shifter_platform/shared/pack_references.py`
- `shifter/shifter_platform/tests/cms/test_tenant_pack_removal.py`
- `shifter/shifter_platform/tests/cms/test_tenant_pack_removal_postgres.py`
