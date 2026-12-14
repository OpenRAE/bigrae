# ADR-030: Live-fire range creation requires approved instantiation backends

## Status

Accepted.

## Scope

`range_provisioning`

## Decision

Every normal Shifter scenario is live-fire: participants and agents may run
arbitrary commands, exploit services, pivot, and attempt escape. CTF-driven
participant range creation must therefore use an approved live-fire range
instantiation backend whose containment boundary is outside the Kubernetes
management plane. On GCP, the intended live-fire backend is a
cloud-network-isolated range cell built from GCP VM, VPC/subnet, firewall,
service-account, and tag controls. Kubernetes, GKE, and GDC may remain Shifter
platform infrastructure, and Kubernetes systems may appear inside scenario
content when they are isolated within the range cell. Existing Kubernetes/GDC VM
Runtime plumbing, including deterministic VLAN-backed GDC networks, may remain
available for explicitly declared non-user modes such as deterministic BAS,
product demos, image validation, and operator-run validation. It must not be
selected by default, fallback, or CTF participant flow for normal user ranges.
Backend selection must be mediated by an explicit range instantiation policy
control tracked by #1354.

## Rules

### ADR-030-R1

CTF-driven participant range creation must evaluate an explicit range
instantiation policy before selecting a provider/backend. If no policy permits a
backend for the current creation context, selection must fail closed with an
operator-visible error instead of falling back to Kubernetes, GDC VM Runtime,
pods, or any other unapproved backend.

### ADR-030-R2

Kubernetes, GKE, GDC VM Runtime, Kubernetes pods, NetworkAttachmentDefinitions,
and GDC L2 Networks are not approved as the containment boundary for normal
live-fire user ranges. They may be used for the Shifter management plane, for
infrastructure retained for explicitly allowed non-user modes, or as services
inside a range cell, but not as the participant trust boundary for CTF-created
ranges.

### ADR-030-R3

Retained Kubernetes/GDC range plumbing must be selected only by an explicit
non-user instantiation mode such as BAS, product demo, image build validation,
or operator validation. Documentation and runtime errors must name that scope
clearly so deterministic demo infrastructure is not mistaken for the approved
CTF live-fire range backend.

### ADR-030-R4

Normal GCP live-fire ranges must move toward cloud-network-isolated VM range
cells. A range-cell backend must prevent participant access to Kubernetes and
GDC APIs, must not place participant-executable workloads on the platform pod
network, and must enforce isolation with provider network, firewall, identity,
and metadata/API controls.

### ADR-030-R5

A backend is not event-ready until range-side escape validation passes for
cross-range private IP reachability, platform/pod/service/node network
reachability, cloud metadata/API credential exposure, approved management
ingress, and configured internet egress policy.

### ADR-030-R6

Instantiation purpose is closed, trusted workflow authority and must not be
inferred from RangeSource, scenario type or id, user role, deployment tier,
feature flags, or backend selection. In particular, an ordinary Mission Control
demo remains live-fire. Range-backend registration is default-deny: each backend
explicitly enumerates its permitted purposes in the single shared
instantiation-policy mapping, and Kubernetes/GDC may be admitted only by a
dedicated non-user demo/BAS or operator-validation path.

## Enforcement

- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1340`
- `https://github.com/Brad-Edwards/bigrae/issues/1348`
- `https://github.com/Brad-Edwards/bigrae/issues/1354`
- `docs/architecture/gdc-windows-dc-image-build.md`
- [GDC VM Runtime Live-Fire Gate Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gdc-vm-runtime-live-fire-gate-preflight-1348.md)
- [Range Instantiation Policy Control Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-instantiation-policy-control-preflight-1354.md)
- `docs/architecture/range-isolation-model.md`
- [GCP Range-Cell Boundary Controls Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-cell-boundary-controls-preflight-1345.md)
- [Scenario-to-GCP Range-Cell Contract Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/scenario-gcp-range-cell-contract-preflight-1344.md)
- [Normal GCP Scenario Range-Cell Migration Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-normal-scenario-range-cell-migration-preflight-1350.md)
- `shifter/engine/provisioner/range_terraform/runner.py`
- `shifter/engine/provisioner/gdc/networks.py`
- `shifter/engine/provisioner/gdc/vm_runtime/assets.py`
- `docs/architecture/native-ec2-runtime.md`
