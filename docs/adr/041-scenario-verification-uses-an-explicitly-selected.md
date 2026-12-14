# ADR-041: Scenario verification uses an explicitly selected installed plugin seam

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Core owns a provider- and scenario-neutral shared scenario-verification contract
and framework, but ships zero scenario adapters, answer material, topology, or
runner implementations. Adapters are loaded only from the fixed
shifter.scenario_verification.adapters entry-point group after deterministic
installed-metadata discovery and explicit distribution/version/entry-point
selection (or a sole unambiguous match). The frozen v1 contract exposes bounded
declarations, explicit runtime prerequisites, an injected transport-neutral
argv-only runner with per-command and whole-run budgets, closed
pass/fail/blocked/error reports, and one versioned redacted report DTO. RAES
demand/supply/realizability, challenge-board readback, provider topology,
persistence, and deployment configuration remain outside the seam.

## Rules

### ADR-041-R1

Core MUST ship zero per-scenario adapters, answer material, provider topology,
or concrete runner implementations. Discovery MUST use only installed metadata
from the fixed shifter.scenario_verification.adapters entry-point group, load
only the explicitly selected distribution/version/entry point or a sole
unambiguous candidate, validate the zero-argument factory and immutable
declaration before execution, and MUST NOT scan files or namespaces, mutate
sys.path, accept arbitrary module paths, auto-install code, or run at service
startup.

### ADR-041-R2

The public verification ABI MUST remain in the shared contracts layer,
import-safe and independent of Django and other platform layers. Its versioned
declarations and report objects are immutable; identifiers, reason codes,
bindings, summaries, callables, API versions, duplicates, and non-empty adapter
selections are validated centrally and ordered deterministically before
execution.

### ADR-041-R3

AdapterContext MUST expose only namespaced non-secret bindings, an injected
runtime-checkable Runner, and deadline/cancellation budgets. Runner execution
accepts an opaque target id, argv sequence, optional stdin, explicit timeout,
and bounded structured result; the contract MUST NOT expose shell strings, broad
environment maps, credentials, provider/cloud objects, backend manifests,
settings, persistence handles, raw evidence, or unbounded output.

### ADR-041-R4

Verification report status is closed to pass, fail, blocked, and error. Adapters
return only pass or fail; blocked is produced only when a declared runtime
prerequisite is unsatisfied; prerequisite-execution, runner, timeout,
cancellation, invalid-result, and adapter faults after selection are error.
Discovery, selection, declaration, and execution-configuration failures occur
before a report and MUST fail closed through bounded safe exceptions mapped to a
non-zero operator exit. Every non-pass report produces a non-zero aggregate
exit, and blocked MUST NOT mask missing coverage, incompatibility, admission
failure, or an exception.

### ADR-041-R5

Human and JSON output MUST render from one immutable versioned report DTO bound
to the exact installed distribution name/version, entry-point name, and declared
plugin id/version, and otherwise contain only allowlisted bounded adapter
identifiers, status/reason codes, durations, counts, and aggregate exit;
plugin-authored declaration text is not a report field. Reports and logs MUST
NOT contain answers or deterministic answer hashes, argv/stdin, command output,
environment values, raw evidence, exception messages/tracebacks, credentials,
internal network details, or provider payloads; equality helpers return a
verdict only.

### ADR-041-R6

The scenario-verification seam MUST NOT duplicate or replace scenario SDL
demand, backend-manifest supply, runtime-target/ingest/realizability admission,
challenge-board or scoring readback, provider topology and transport ownership,
platform lifecycle status, persistence, audit, service APIs, or deployment
configuration. Runtime verification prerequisites are evidence about one run,
not a capability manifest or launchability decision.

### ADR-041-R7

Core CI MUST exercise discovery, selection, contract validation, prerequisite
ordering, all statuses, deadlines/cancellation, exception containment,
deterministic ordering, aggregation, and redaction with synthetic entry points,
declarations, sentinel data, and fake runners. It MUST NOT install or fetch an
external adapter distribution to prove the core contract.

### ADR-041-R8

Tenant organization administrators may install their own immutable digest-pinned
runtime plugins through the tenant UI without operator approval or per-plugin
cloud grants. The independent author SDK defines the isolated runtime protocol
separately from the legacy verification ABI. Plugin code must execute only in
the restricted networkless worker namespace without application or cloud
credentials, using the mandatory gVisor RuntimeClass and a dedicated node pool
selected through a NodeRestriction-protected label. GKE uses managed Sandbox;
EKS installs a checksum-pinned runtime release through nodeadm bootstrap.
Missing runtime support must reject execution without fallback. Installation
compatibility requires current invocation-bound worker evidence; disable, retry
and retirement fence stale completion. Admission validates the immutable Job at
creation while launcher RBAC denies update and patch; controller-owned finalizer
updates remain admissible so TTL and garbage collection can complete deletion.
Registry credentials are encrypted at rest and never returned, audited or
mounted in the worker. Core reauthorizes runtime plans against the original
operation and target bindings; a plan or compatibility probe is not evidence of
guest execution or range readiness. Engine and config consume only explicitly
allowed organization-authority facade symbols. Contract, admission and tenant
authorization tests use synthetic plugins; live qualification and full range
integration remain separately required.

### ADR-041-R9

Runtime guest values MUST be closed references to an original guest binding's
private address or verified participant SSH public key, resolved by core after
realization and delivered only to the action as bounded JSON data. The worker
cannot select arbitrary output fields, cloud coordinates, secrets or management
keys. Participant key references require a declared SSH endpoint before cloud
mutation and the public key from verified authored-account installation; there
is no management-key fallback. The complete plan set and every realized value
MUST validate before the first guest action. AWS and GCP lifecycle acceptance
are independent and both required for extraction; local plan tests do not
establish live parity.

### ADR-041-R10

Core image workflows and quality jobs must not build, seed, validate, or publish
private scenario images or execute private pack tests. Pack-owned content, image
recipes, private scripts, and their behavioral tests live in the owning
repository. Shared base-image and domain-controller build tools remain generic,
require explicit domain/content inputs, and retain first-boot, reboot,
credential-cleanup, encryption and protected-ref checks. Private source must be
preserved with a hash inventory before removal; history rewriting is not part of
extraction.

### ADR-041-R11

Named adapter file inputs use the incumbent CMS scoped upload, immutable-copy,
quota, soft-delete and cleanup boundaries. Required names and digest/size
descriptors are closed SDK contracts; empty additions preserve retained manifest
and invocation identities. CMS authorizes actual file custody and pins exact
versions before dispatch, retaining admitted range uses through destruction.
File material is bounded to 512 KiB total and 16 declared inputs, verified
against installed object identity and SHA-256, and supplied only through an
immutable invocation-owned read-only file Secret. Metadata and operation pins
remain byte-free. A file selection grants no platform credential, provider
permission, network access, arbitrary mount or application-process code
execution. Missing, changed, unauthorized or undeclared inputs fail closed.
Native custody constraints, rendered admission-policy tests and synthetic
SDK/lifecycle tests enforce the channel; no live tenant effect is needed to test
it.

### ADR-041-R12

An explicitly installed runtime adapter may opt into bounded pre-provisioning
scalar selections for declared concerns. Core preserves the original plan and
resource identities, validates every replacement against all original authority
and public RAES constraints, and refuses exact, closed, missing, ambiguous,
unresolved or nonconforming authority before effects. Workers receive only
declared inputs and an invocation-scoped derived result key, never the
application key or provider credentials. Preparation responses are encrypted
before stdout, reauthorized and validated in core, and encrypted at rest using
existing field encryption. The existing range binding retains one immutable
accepted preparation, committed with the planned invocation under the range
mutex. Retries and teardown use the original retained selection; cancellation
before acceptance carries an explicit pre-effect absence proof. SDK models, SQL
custody guards, synthetic lifecycle tests and rendered admission-policy tests
enforce this channel without weakening worker isolation or deploying a tenant.
Acceptance must validate the full future destroy envelope against its existing
transport limit. Prepared teardown reuses the original immutable operation
input; pre-effect absence needs no mutable image or guest-material projection.

## Enforcement

- agent-policy
- ci

## Evidence

- `docs/architecture/scenario-verification-plugin-seam-adr.md`
- `docs/technical/shifter_platform/scenario-verification.md`
- `shifter/shifter_adapter_sdk/verification`
- `docs/architecture/external-scenario-runtime-design.md`
- `docs/architecture/named-file-assets-2719.md`
- `shifter/shifter_adapter_sdk/runtime.py`
- `shifter/shifter_platform/engine/services/_runtime_plugin/installation.py`
- `shifter/shifter_platform/engine/services/_runtime_plugin/controller.py`
- `shifter/shifter_platform/shared/cloud/runtime_plugins.py`
- `platform/charts/shifter/templates/runtime-plugins.yaml`
- `platform/terraform/modules/portal/eks/runtime_plugins.tf`
- `platform/terraform/modules/portal/eks/runtime-plugins-userdata.tftpl`
- `platform/terraform/gcp/modules/portal/gke/runtime-plugins.tf`
- `shifter/shifter_platform/tests/cms/test_runtime_plugins.py`
- `shifter/shifter_platform/tests/shared/cloud/test_runtime_plugin_policy.py`
- `shifter/shifter_adapter_sdk/tests`
- `.github/quality-path-filters.yaml`
- `.github/workflows/_quality.yml`
- `docs/architecture/adapter-pre-provisioning-2718.md`
- `shifter/shifter_platform/engine/services/_runtime_plugin/cleanup.py`
