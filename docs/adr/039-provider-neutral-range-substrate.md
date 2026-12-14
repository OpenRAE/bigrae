# ADR-039: Provider-neutral range substrate

## Status

Accepted.

## Scope

`range_provisioning`

## Decision

Each root-selected backend bundle selects a provider family, and a provider's
persisted registered range-backend binding selects exactly one provider-neutral
range-substrate adapter exposing four convergent operations -- provision,
destroy, pause, and resume -- over the complete range resource set (networks,
instances, optional NGFW, and remote-access bindings). The port consumes
existing validated RangeSpec or RAES realization intent rather than a new
topology schema, returns closed versioned non-secret resource bindings, uses one
classified error contract and request-scoped idempotency semantics, and is
trusted only after the shared black-box lifecycle/security conformance suite
passes. Task dispatch, backend metadata, public workflow/status, RAES semantic
conformance, and Guacamole credential/session construction remain separate
concerns. AWS Terraform, GCP GCE, and GCP GDC are the initial adapters;
capability and evidence are scoped to the selected adapter and its admitted
resource mix, while Azure is deferred until its adapter passes conformance. Warm
preparation is an internal provision profile and fresh-owner activation is a
separately advertised optional capability; neither weakens the four-operation
core contract or permits ownership transfer without credential and runtime-state
replacement.

## Rules

### ADR-039-R1

The published range-substrate port has exactly four operations: provision,
destroy, pause, and resume. Each operation covers the complete request-owned
resource set -- networks, instances, optional NGFW, and remote-access
readiness/bindings -- and reaches an observed postcondition or returns a
classified failure. Task or Job submission is delivery, not substrate success;
cancel is workflow policy, not a fifth operation.

### ADR-039-R2

Substrate inputs and results are closed and versioned. The port carries existing
validated RequestSpec/RangeSpec or ADR-032 RAES ProvisioningPlan realization
intent plus its immutable digest and must not introduce another
scenario/topology schema, universal placement taxonomy, public status enum,
provider API DTO, event family, repository, validator, or exception hierarchy.
Scenario realization owns internal composition semantics; substrate lifecycle
ownership is limited to provider-safe membership, ownership, state, cleanup, and
logical access bindings. Results contain canonical non-secret bindings and a
versioned adapter-state reference/projection, never raw provider responses or
credential values.

### ADR-039-R3

Operations are request/generation scoped and convergent: same-key/same-intent
provision, repeated destroy, and repeated pause/resume at the target state are
successful no-ops; same-key/different-intent and concurrent conflicting
mutations fail before mutation; timeout/partial outcomes are observed and
reconciled before retry. Destroy distinguishes per-range from shared ownership,
preserves recovery state until absence is observed, and never deletes shared
NGFW/network resources.

### ADR-039-R4

Every adapter maps failures into the shared substrate codes and retry
dispositions (invalid-intent, unsupported-capability, not-found, conflict,
identity-or-policy, prerequisite, rate-limited, transient-provider,
timeout-unknown, partial-failure, adapter-defect). Diagnostics are bounded and
sanitized; raw SDK/Terraform errors, resource inventories, secret
references/values, and provider payloads do not enter API/websocket errors,
events, metrics, or logs.

### ADR-039-R5

Security-sensitive provider assumptions are interface obligations:
least-privilege workload identity; installation/request ownership proof;
protected and serialized state; fail-closed ingress, cross-range, management,
metadata/API, DNS, and egress controls; secret-reference-only
persistence/output; structured argv with no credentials/config blobs; and
existing admission/runtime hardening. Substrate conformance does not override
ADR-030 live-fire backend approval.

### ADR-039-R6

A canonical black-box conformance suite runs unchanged for every adapter and
covers contract/version rejection before mutation, all resource families,
four-operation replay/concurrency/partial-failure behavior, lossless
pause/resume, access readiness, shared-NGFW behavior, ownership/orphan cleanup,
error/redaction/observability, and adapter security probes. Stable maturity
additionally requires disposable real-provider evidence. An adapter missing a
mandatory operation cannot claim full conformance or stable eligibility for a
profile requiring it.

### ADR-039-R7

The installation backend-bundle registry selects the provider family, and
`shared.range_instantiation_policy.RANGE_BACKENDS` plus the persisted
Range.range_backend binding are the sole range-adapter selection seam within a
provider. AWS Terraform, GCP GCE, and GCP GDC are the initial adapters. GCE is
the default approved live-fire GCP backend; GDC remains limited by ADR-030 to
admitted non-user purposes, and its non-lossless pod lifecycle is an explicit
conformance gap. Capability and evidence are scoped to the selected adapter and
its complete admitted resource mix: evidence for GCE must not enable GDC,
evidence for GDC must not enable GCE, and an unsupported mix fails before
mutation. Azure may be added only as another registered bundle/adapter with its
own settings and conformance evidence, without provider branches in domain
workflows or shared public contracts.

### ADR-039-R8

Existing workflow/security/persistence incumbents remain authoritative: Mission
Control/CTF/CMS own auth and audit; ResourceStatus owns public lifecycle state;
installation owns config validation; Engine owns orchestration/state; ADR-025
owns durable events/reconciliation; provider secret stores plus Engine/Mission
Control own remote-access secret resolution and Guacamole; and #478 owns
replacement of the provisioner's direct Django-table integration. Substrate work
must reuse rather than duplicate these layers.

### ADR-039-R9

GCP scenario-declared participant/operator endpoint access uses the existing
platform-to-range VPC peering and existing portal browser-SSH / guacd Guacamole
dialers. Range VMs remain private-only. Logical target/channel declarations and
closed realized range-cell bindings are the authorization and persistence
source; role, OS, scenario id, credential existence, browser input, and
arbitrary host/port values are not. Provisioner management ingress and
participant access ingress remain separate. Kubernetes default-deny plus
access-workload-specific egress and cell-targeted GCE ingress admit only
approved channel ports from dedicated access-workload source identities/ranges;
peering alone grants no access. The GCE source identity is a disjoint VPC-native
access-pod secondary range on an exclusive, required-placement node pool;
missing access CIDR fails closed without falling back to portal, node,
default-pod, or management CIDRs, and existing named firewall rules are
reconciled rather than trusted merely because they exist. Authorization,
READY/member/channel checks run before enqueue and again before credential
resolution/dial, while participant removal, binding removal, pause, and destroy
invalidate pending bootstraps and terminate or boundedly expire established
browser SSH and Guacamole sessions. JSON-auth/bootstrap token expiry alone is
not established-session revocation. RAES-native interactive access reaches this
same closed binding only through the separately validated ADR-032-R10
participant sidecar; participant-local policies are never unioned and the
reserved provisioner-management account/key is never exposed. Recorded by the
architecture preflights for #1349, #1710, and #1711.

### ADR-039-R10

User-held client VPN is an ADR-039 remote-access specialization, not a fifth
operation, browser-workspace transport, or scenario-authored service. Only a
trusted product launch path may mint the closed capability beside scenario
intent; product provenance and ownership stay at the product/CMS boundary, while
the capability binds one authoritative participant-access target and an enforced
server-owned access deadline. CMS persists one lease for every new CTF and
Mission Control range: the current deadline is the sole automatic-cleanup
authority and the immutable generation ceiling bounds certificate `notAfter`.
CTF derives both from event cleanup. Mission Control uses one typed,
server-owned lease policy: the deployment-configured 30/30/365 default is the
fallback, an audited runtime tenant policy may replace it, and every matching
persisted Django RBAC-group policy composes restrictively beneath the tenant
(see ADR-011-R9 and the #2169 preflight). Durations resolve inside the
cold-create or warm-claim transaction and are snapshotted per generation; the
tenant/group extension-admission switch is live. Owners extend only through the
existing empty-body action and the generation's server-selected increment, never
beyond its immutable maximum; HTTP callers cannot select a deadline, increment,
maximum, group, or switch. The DB-authoritative reconciler locks due rows and
reuses canonical system-attributed destroy and existing product projections
rather than a CTF- or Mission-Control-specific cleanup workflow. Any future
product must supply the same enforced lease semantics or introduce an explicitly
versioned renewal/revocation lifecycle; caller-supplied, silently expiring, and
unbounded deadlines are prohibited, and topology alone never activates a VPN. On
GCE a required profile terminates on the deployment's shared participant OpenVPN
pool (#2480), never on a per-range gateway or the user-controlled target: a
regional, autoscaled managed instance group of hardened VMs outside the GKE
cluster, in its own subnet of the range VPC, behind one external passthrough
load balancer whose only listener is mutual-TLS OpenVPN on UDP/1194. The pool is
sized from the shared-service capacity profile with a spare server and CPU
headroom so one server loss or a scale-up wave does not saturate the rest. The
portal authorizes every connection: the pool server presents the verified
certificate common name over an exact-audience Google identity token, and the
portal admits it only while the range is READY for that owner and generation
before the access deadline, keeps one active session per range in PostgreSQL (a
newer connection supersedes the older), and returns only the authoritative
member target and its declared participant ports. The server confines each
client with its own nftables allowance to that target and those ports, pushes
only that host route, never enables client-to-client, and cannot reach the pool,
the metadata server, or any other range address. Sessions renew every 15 seconds
against a 60-second lease; destroy, pause, owner change, the deadline, or a
newer session ends a live tunnel within one heartbeat, and a server that cannot
confirm its sessions with the portal disconnects every client after 90 seconds
(fail closed). Each OpenVPN range admits the pool subnet only to its target node
and declared ports, and provision creates one owner/generation-scoped profile
secret reference. EC2 launches receive no OpenVPN capability until #2481 moves
AWS to the same pool model and retires the legacy per-range gateway Terraform
(request-owned NLB with the audited UDP/1194 CIDR exception). Download resolves
the existing secret after product ownership/state checks; pause disables access,
resume restores the current generation, and destroy deletes all generation
material. Because a downloaded credential cannot be recalled from a former
owner, in-place reassignment is refused while a VPN binding exists; recovery for
a new owner must destroy the old generation and provision a new one before
readiness. The tenant CA and the pool tls-crypt key live in an issuer secret
only the provisioner can read; the provisioner signs one client certificate per
generation whose notAfter is the generation deadline, and profiles pin the pool
server name with verify-x509-name. The pool identity reads only its own server
secret and the release record, which only the deploy job writes after the
exact-digest scan and provenance check; servers run that image by digest.
Private keys are generated outside Terraform and never enter its state.
Profile/private-key/CA signing values are prohibited from public contracts,
Django/adapter/Terraform state, events, task payloads, environment, argv, logs,
metrics, and errors. Every live-fire adapter eligible for an enabled product
profile must pass the same real-client handshake, isolation, lifecycle,
secret-deletion, and capacity conformance before advertising the capability; no
product or SPA provider branch may compensate for a missing adapter capability.

### ADR-039-R11

Warm pooling is an optional range-warm-activation/v1 adapter capability beside
the four-operation substrate. Existing provision may accept a trusted
warm-prepared profile only when the exact backend/resource mix advertises that
capability; its postcondition is a system-owned quarantined generation with the
validated immutable realization ready but no participant credential, access
binding, session, or reachable participant path. Atomic claim is an Engine/CMS
database allocation transition above the adapter and commits before provider
I/O. Activate consumes the unchanged compatibility/realization digests, expected
state generation, and an Engine-minted owner/workspace/product projection; owner
identity is prohibited from HTTP, environment, and argv. Success requires
rotation/removal of every pre-claim guest/provider/access identity, fresh
claimant bindings, negative residue checks, isolation, and observed readiness.
Miss, race, disabled policy, and unsupported capability preserve the existing
cold-provision path; a claimed or suspect generation is never re-offered and is
removed only through canonical destroy. Compatibility uses immutable
backend/partition/placement, purpose/product/access posture, RAES package/plan,
resolved image/artifact bindings, and other realization inputs, never mutable
aliases or caller keys. Because legacy RangeSpec embeds user_id, it remains
cold-only until a versioned ownership-neutral intent exists; persisted intent
must not be mutated or contradicted to make reassignment appear valid. The CTF
recovery-spare policy remains a separate event-recovery workflow even if both
use shared low-level claim, capacity, lifecycle, audit, or adapter primitives.

## Interface contract

```json
{
  "kind": "range-substrate/v1",
  "operations": [
    "provision",
    "destroy",
    "pause",
    "resume"
  ],
  "optional_capabilities": {
    "warm_activation": {
      "kind": "range-warm-activation/v1",
      "provision_profile": "warm-prepared",
      "operations": [
        "activate"
      ],
      "unsupported_code": "unsupported-capability"
    }
  },
  "resources": [
    "network",
    "instance",
    "ngfw",
    "remote-access"
  ],
  "conformance": {
    "shared_black_box_suite": true,
    "real_provider_promotion_evidence": true
  },
  "adapters": {
    "initial": [
      "aws-terraform",
      "gcp-gce",
      "gcp-gdc"
    ],
    "deferred": [
      "azure"
    ]
  },
  "issue_references": {
    "283": {
      "disposition": "out-of-scope"
    },
    "478": {
      "operations": [
        "provision",
        "destroy",
        "pause",
        "resume"
      ]
    },
    "265": {
      "disposition": "out-of-scope"
    },
    "277": {
      "disposition": "out-of-scope"
    }
  }
}
```

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1322`
- `https://github.com/Brad-Edwards/bigrae/issues/1695`
- `https://github.com/Brad-Edwards/bigrae/issues/1696`
- `https://github.com/Brad-Edwards/bigrae/issues/28`
- `https://github.com/Brad-Edwards/bigrae/issues/2169`
- `docs/architecture/provider-neutral-range-substrate.md`
- [Range warm-pool architecture preflight (#28)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-warm-pool-preflight-28.md)
- [Runtime Mission Control lease policy preflight (#2169)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/runtime-mission-control-lease-policy-preflight-2169.md)
- [CTF OpenVPN Participant Access Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-openvpn-participant-access-preflight-1695.md)
- [Non-CTF OpenVPN Range Access Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/non-ctf-openvpn-range-access-preflight-1696.md)
- `docs/architecture/branch-routing-provider-coupling-inventory.md`
- `docs/architecture/root-configured-backend-bundles.md`
- `docs/architecture/range-isolation-model.md`
- [VM Guest Credential Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/vm-guest-credential-preflight-762.md)
- [Range Event Delivery Preflight (#476)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-event-delivery-preflight-476.md)
- [GCP Range-Cell Backend Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-cell-backend-preflight-1341.md)
- [GCP Range-Cell Boundary Controls Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-cell-boundary-controls-preflight-1345.md)
- [Scenario-to-GCP Range-Cell Contract Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/scenario-gcp-range-cell-contract-preflight-1344.md)
- [GCP Scenario Endpoint Access Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-scenario-endpoint-access-preflight-1349.md)
- [RAES Interactive Access on GCP Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-interactive-access-gcp-preflight-1710.md)
- [GCP Access-Workload Ingress Preflight (#1711)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-access-workload-ingress-preflight-1711.md)
- `shifter/installation/contract.py`
- `shifter/installation/registry.py`
- `shifter/shifter_platform/engine/ecs.py`
- `shifter/shifter_platform/engine/services/_range_lifecycle/compatibility.py`
- `shifter/shifter_platform/engine/services/_range_lifecycle/pause_resume.py`
- `shifter/engine/provisioner/range_terraform/runner.py`
- `shifter/engine/provisioner/range_ops.py`
- `shifter/engine/provisioner/db/status.py`
- `shifter/engine/provisioner/utils/log_redact.py`
