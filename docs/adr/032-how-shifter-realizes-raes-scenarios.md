# ADR-032: How Shifter realizes RAES scenarios

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Shifter realizes RAES by riding the RAES contract end to end, not by shadowing
it. The pinned raes runtime (inside shared.raes) compiles a scenario into an
RAES ProvisioningPlan; realization consumes that plan's authored intent and
resolves concrete infrastructure at the backend. Authored intent is taken
verbatim: the node image comes from the RAES source, sizing from resources, and
os_family selects only the OS realization dialect. Concrete artifacts (image
ids, machine sizes, subnet allocation, provider configuration, secrets) are
resolved at realization time from the authored identity via backend-owned
configuration, mirroring the reference RAES backends. A backend may fast-path a
recognized authored identity or compiled-plan signature to a prebaked artifact
for efficiency, but such recognition is a lookup keyed on authored/compiled
content that must fail loud or fall through -- it must never sniff a scenario
and reshape parsing or the model (the hardcoded-scenario anti-pattern is
prohibited). Because Shifter realizes across a process boundary (the separate
provisioner deployable), the authored provisioning-intent artifact that crosses
the boundary is the serialized RAES ProvisioningPlan itself, read by a
version-gated plain-data consumer whose semantics are tested against released
public RAES accessors without importing the RAES module family. Source-backed
content delivery may accompany dispatch only as a separately validated,
immutable identity binding governed by ADR-032-R3; it is not authored intent or
a second provisioning model. Participant-domain interactive-access intent may
accompany it only as the separately validated, immutable compiled-address
sidecar governed by ADR-032-R10; it never becomes provisioning-plan content or a
participant-runtime capability claim. A consumer may materialize a bounded,
process-local realization projection after validating the envelope, exact
producer version, resource identities, resource types, payload shape, and
topology references; that projection is not an authored contract, persistence
schema, API DTO, or substitute RAES model. Shifter introduces no parallel SDL or
re-modeled provisioning schema. RAES is a deliberate stack commitment: Shifter
depends on the raes PyPI distribution pinned to a released version.

## Rules

### ADR-032-R1

Authored RAES intent is consumed verbatim, never re-derived or guessed. The node
image is taken from the RAES source (name/version), sizing from resources
(ram/cpu), and os_family selects only the OS realization dialect and serves as a
cross-check. Realization must not infer the image from os_family, invent sizing,
or override authored intent with backend heuristics.

### ADR-032-R2

Concrete artifacts (image ids, machine sizes, subnets, provider configuration,
secrets) are resolved at realization time from the authored identity via
backend-owned configuration (the registry/prebake seam), never carried as
authored RAES semantics. A backend may fast-path a recognized authored identity
or compiled-plan signature to a prebaked artifact, but recognition must be keyed
on authored/compiled content, must fail loud or fall through, and must never
reshape parsing or the model. Sniffing a field to hardcode a specific scenario
into a backend is prohibited.

### ADR-032-R3

The only authored provisioning-intent artifact crossing the platform ->
provisioner boundary is the serialized RAES compiled ProvisioningPlan; the
provisioner reads it with a standalone, version-gated plain-data accessor whose
semantics mirror released public RAES accessors (spec.node.source,
spec.node.resources, spec.infrastructure) without importing the RAES module
family. For source-backed content, dispatch may carry a versioned server-owned
delivery binding beside -- never inside -- that plan, limited to the compiled
content resource address, sha256 content digest, normalized content-addressed
object key, and the stored object's exact byte count. The binding contains no
payload bytes, bucket or URL, credential, guest path, command, generated
configuration, or client-controlled locator; it is persisted separately from
range_config and the launch-intent payload, revalidated and joined exactly to
the plan before retrieval or mutation, and is not an authored contract, public
DTO, or second provisioning model. A process-local realization projection may
exist only behind fail-closed consumer validation and only to drive backend
realization. Shifter must not introduce a parallel SDL, a persisted/API
provisioning-intent schema, or a Shifter-owned intermediate contract that
replaces RAES.

### ADR-032-R4

Shifter depends on the exact released PyPI pair raes==12.0.0 and
raes-env-packs==7.2.3. Neither contract may use a range, git ref, non-released
build, or alternate name. New realization accepts only raes-provisioning-plan-v2
with producer 12.0.0. Cleanup alone may read the previous exact
raes-provisioning-plan-v2 / 11.0.1, raes-provisioning-plan-v2 / 10.7.2,
raes-provisioning-plan-v2 / 10.6.0, raes-provisioning-plan-v2 / 10.2.0 and
raes-provisioning-plan-v2 / 3.5.0 pairs with the same v2 checks, and the exact
raes-provisioning-plan-v1 / 2.0.0 pair through an isolated view preserving
resource and secret identities, without rewriting persisted bytes or allowing
old producers for new realization. The RAES module family is imported only
within shared.raes (ADR-024, ADR-031-R1); the engine, provisioner, and other
layers consume the serialized plan as plain data without importing it.

### ADR-032-R5

A node that declares no RAES source still requires a boot OS; the backend
supplies a base OS image resolved from backend-owned configuration keyed on
os_family. This base-OS default for a source-LESS node is legitimate backend
policy and is the only sanctioned use of os_family to select an image; it is
distinct from and does not license inferring an image from os_family for an
authored source (ADR-032-R1), and it must fail loud when no base image is
registered for the os_family.

### ADR-032-R6

RAES composition capability claims form an honest, fail-closed realizability
ledger, not an inventory of fields the backend parses or preserves. A content,
account, or feature term may be declared only when every plan shape admitted by
that public capability has a genuine guest effect backed by cross-boundary
evidence; creating only a parent/destination, writing a marker or descriptor,
retaining a projection field, echoing authored intent, submitting an
asynchronous bootstrap, or observing command/VM success is not realization.
Every admitted guest-local composition item must have its claimed state read
back on every concrete target instance before apply returns, operation
success/runtime-snapshot evidence is emitted, or the range becomes READY;
directory-scoped accounts and SPNs instead require one readback from the
declared authoritative directory under the domain realization contract and must
not be duplicated per member VM. Sanitized snapshot evidence may identify a
verified item only by compiled resource address, composition resource type, and
a bounded verified status; it must not carry authored values, target instances,
guest output, provider detail, or secrets, and plan-derived entries may be
emitted only after exact guest-check coverage succeeds. Coarse capabilities stay
narrowed when the public contract cannot distinguish a genuinely realized
variant from an unsupported one. Materialized account features must also be
revalidated through the canonical RAES extractor against an evidence-backed
realization envelope independent of the manifest declaration before dispatch. A
removed term is re-declared only with its genuine realization and conformance
evidence; realization remains driven only by authored/compiled content, never
scenario-sniffed.

### ADR-032-R7

The serialized ProvisioningPlan transport must select and validate supported
contract and exact producer versions before payload access or realization. The
separate plain-data consumer distinguishes absent optional fields from present
malformed fields and must reject missing required values, wrong resource/domain
combinations, unknown resource types, malformed payloads, duplicate identities,
duplicate aliases, dangling node/network/composition references, domain-topology
carriers outside Shifter's supported profiles, and unsupported domain-scoped
account terms before any cloud, Terraform, SSH, SSM, or guest mutation. The full
canonical compiled resource address is the neutral logical-name fallback and
stable identity; provider-safe conversion remains backend policy. Shared
admission must invoke the public RAES domain-topology diagnostics against the
provisioner's explicitly declared supported_domain_profiles, including the
current runtime snapshot for incremental apply. Compatibility tests must use
released public RAES accessors, public compiler/conformance fixtures, and
Shifter-owned serialized fixtures generated by the exact pin; private
reference-backend helpers are not a compatibility contract.

### ADR-032-R8

RAES Node.services entries are authored layer-4 transport exposure intent, not
informational labels, guest service installation, participant authorization, or
an override of authored ACLs. The GCE realization must validate the compiled
spec.node.services payload again at the separate provisioner trust boundary and
realize supported TCP/UDP ports as deterministic per-node-tag ingress policy
sourced only from concrete CIDRs declared by networks in that same compiled
range. It must never widen a service to 0.0.0.0/0, platform/portal/operator
CIDRs, or another range by default. The existing management-plane allow remains
higher precedence than authored ACLs; authored ACLs remain higher precedence
than service-derived allows. Unsupported or malformed service shapes and any
priority/source scope that cannot be represented without widening must fail
before cloud mutation. The projection is process-local realization data only; it
must not become a second SDL, persisted schema, API DTO, setting, or
participant-access contract.

### ADR-032-R9

RAES feature bindings use an honest, shape-aware realization ledger.
Package/baked services require package presence plus enabled/running in-guest
verification before READY; source-backed artifact/configuration bytes reuse the
immutable content-addressed delivery channel and independent in-guest digest
readback. Delivery streams the payload with constant provisioner memory
(download to a temporary file while hashing, transfer to the guest in chunks
over the authenticated channel) and imposes no fixed payload-size policy cap;
the only bounds are the stored object's exact size and the destination's free
space, checked before transfer. Unsupported feature types or values fail through
the common validate/apply path before dispatch. A versioned server-owned
delivery binding may identify a compiled content-placement or feature-binding by
resource type plus resource address and bounded payload kind, but remains
byte-free and separate from the serialized RAES plan. Feature types must not be
modeled as content/account capabilities, features must not masquerade in a
legacy content_address, and the backend must not execute pack-supplied commands
or installer hooks.

### ADR-032-R10

RAES agents.interactive_access remains participant-domain intent and MUST NOT be
injected into the serialized ProvisioningPlan, RaesPlan, provisioning node
payloads, backend capability manifest, or redacted runtime snapshot. shared.raes
may lower only the released compiler's typed ParticipantBehaviorRuntime
interactive-access projection into a versioned, bounded, non-secret sidecar of
resolved compiled node address, closed channel, and resolved compiled account
address. The sidecar is persisted separately from range_config, carried through
the generation-fenced RAES operation input, and joined fail-closed to the
separately parsed provisioning nodes/accounts before any provider or secret
mutation. Shifter continues to claim no RAES participant_runtime capability.
Because current product authorization has no trusted Shifter-actor to
RAES-participant mapping, participant-local binding sets may be used only when
they are invariant across compiled participant behaviors; they MUST NOT be
unioned, guessed from role/name/team, or selected by an endpoint request. Each
current binding requires an explicit enabled local account on the same
single-instance target, a channel-compatible existing account credential
strategy, and exact declaration-to-result equality; omitted/default accounts,
domain accounts, count fan-out/implicit #0 selection, and exposure of the
reserved provisioner-management account/key fail closed. The bounded realized
member/access projection travels only in the authoritative terminal-ready
operation result and is atomically persisted with READY, while credential values
remain confined to guest installation and the existing terminal/Guacamole
connection boundary.

### ADR-032-R11

GCP projects used by native cloud IAM and Secret Manager intent require an
installation-authorized operator registration. Engine owns immutable encrypted
baseline references and exclusive range leases; provider inventory stays in the
existing private object store and never enters the reference-only operation
envelope. An immutable lease retains the original organization, range/request,
provisioning operation, plan digest, provider project identity, object
bucket/generation and baseline digest. Only admitted launch or preparation
acceptance allocates projects; input projection is read-only. Preparation
admission, reservation, full future cleanup-envelope validation and planned
state commit atomically, with rollback on acceptance failure. Retry and cleanup
retain original projections. Unreleased custody blocks owner and scope moves.
SQL prevents simultaneous unreleased uses, custody rewrites and deletion of
active uses. Release requires the current applied native destroy receipt,
verified absence with no residuals, and exact independent baseline restoration
proof for that original lease. Range terminal status, cancellation, missing
Jobs, timeouts or actor revocation never release custody. Authored cloud intent
remains native RAES plan payload and literal referenced Content; unsupported
intent must fail before effects. The worker admits nonempty identity-authority
and platform-application inventories only after full native cloud preflight.
Cloud-only nodes retain native identity without extra VMs; generated data-only
Terraform uses the pinned provider and encrypted lease-scoped state, with
independent inventory and payload readback before completion and exact baseline
restoration before custody release. Registration excludes image-owning projects
from every validated keyed image profile, including machine images, before
provider inventory. Registration grants no portal or adapter cloud IAM
authority.

## Interface contract

```json
{
  "kind": "raes-plan-accessor-boundary/v1",
  "transport": {
    "input": "serialized-raes-provisioning-plan",
    "owner": "shifter",
    "producer": "shared.raes",
    "consumer": "standalone-provisioner-plain-data-reader",
    "provisioner_imports_raes": false,
    "competing_projection": false
  },
  "ownership": {
    "semantics": "raes",
    "producer_validation": "shared.raes",
    "serialization": "shared.raes.runtime_target",
    "cross_process_validation": "shifter.engine.provisioner.realization.plan",
    "payload_access": "standalone-versioned-reader",
    "backend_policy": "shifter-provider-realization"
  },
  "failure_policy": {
    "compatibility_selection": "before-payload-access",
    "missing_required": "reject-before-provider-mutation",
    "malformed_present": "reject-before-provider-mutation",
    "wrong_resource_or_domain": "reject-before-provider-mutation",
    "unsupported_version": "reject-before-provider-mutation",
    "unresolved_reference": "reject-before-provider-mutation",
    "missing_optional": "absent-only-when-contract-declares-optional"
  },
  "naming": {
    "neutral_fallback": "full-canonical-planned-address",
    "provider_safe_conversion": "backend-naming-boundary",
    "stable_identity": "compiled-resource-address"
  },
  "compatibility": {
    "typed_oracle": "released-public-plannedresource-accessors",
    "accessor_first_release": "raes-3.3.0",
    "wire_oracle": "public-compiler-conformance-and-exact-pin-serialized-fixtures",
    "private_backend_helpers": false,
    "exact_pin_required": true
  },
  "delivery": {
    "decision_issue": 1937,
    "implementation_issue": 2082,
    "behavior_change_in_decision_issue": false
  }
}
```

## Enforcement

- ci
- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1264`
- `https://github.com/Brad-Edwards/bigrae/issues/1562`
- `https://github.com/Brad-Edwards/bigrae/issues/1563`
- `https://github.com/Brad-Edwards/bigrae/issues/1564`
- `https://github.com/Brad-Edwards/bigrae/issues/1565`
- `https://github.com/Brad-Edwards/bigrae/issues/1569`
- `https://github.com/Brad-Edwards/bigrae/issues/1606`
- `https://github.com/Brad-Edwards/bigrae/issues/1710`
- `https://github.com/Brad-Edwards/bigrae/issues/1710`
- `https://github.com/Brad-Edwards/bigrae/issues/1937`
- `https://github.com/OpenRAE/rae/issues/713`
- `https://github.com/OpenRAE/rae/pull/1041`
- [ACES RuntimeTarget and Backend Manifest Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-runtime-target-backend-manifest-preflight-1233.md)
- [ACES Provisioning Plan Transport Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-provisioning-plan-transport-preflight-1522.md)
- [RAES ProvisioningPlan accessor boundary decision (#1937)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-provisioning-plan-accessor-boundary-preflight-1937.md)
- [ACES Backend Manifest Realizability Ledger Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-backend-manifest-realizability-preflight-1563.md)
- [ACES Source-Backed Content Delivery Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-source-content-delivery-preflight-1564.md)
- [ACES Feature Artifact Delivery Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-feature-artifact-delivery-preflight-1565.md)
- [ACES Composition Realization Verification Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-composition-realization-verification-preflight-1569.md)
- [ACES Authored Service Reachability Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-service-reachability-preflight-1562.md)
- [ACES Account Credential Realization Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-account-credentials-preflight-1560.md)
- [ACES Domain-Topology Expressivity Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aces-domain-topology-preflight-1606.md)
- [RAES Interactive Access on GCP Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-interactive-access-gcp-preflight-1710.md)
- `.importlinter`
- `docs/requirements/GEN-002/requirement.md`
- `scripts/adr_guard/_guard/checks/adr_registry.py`
- `scripts/adr_guard/tests/test_adr_guard.py`
- `shifter/shifter_platform/pyproject.toml`
- `shifter/shifter_platform/shared/raes/domain_topology.py`
- `shifter/shifter_platform/shared/raes/runtime_target.py`
- `docs/architecture/native-ec2-runtime.md`
- [RAES Feature-Artifact Acquisition Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-feature-artifact-acquisition-preflight-2463.md)
- `docs/architecture/registered-gcp-range-projects-2716.md`
- `shifter/shifter_platform/shared/gcp_range_projects.py`
- `shifter/shifter_platform/engine/models/_gcp_range_projects.py`
- `shifter/shifter_platform/engine/migrations/0120_registered_gcp_range_projects.py`
- `shifter/shifter_platform/tests/engine/services/test_gcp_range_projects.py`
