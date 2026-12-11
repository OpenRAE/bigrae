# Dedicated on-premises delivery plan

Status: accepted design and implementation backlog for issue #3083.
The maintainer agreed to the complete design on 2026-12-11.

This plan delivers the [dedicated design](on-prem-deployment-design-3083.md).
Each row is one implementation pull request, not an epic or tracking issue.
Each local planning reference links to its implementation issue in the On Prem milestone.
Dependencies are recorded through the GitHub issue blocking API.
The table does not substitute for those API relationships.
All 58 blocking relationships and milestone membership were verified on 2026-12-11.

## Pull-request boundaries

| Ref | One-PR outcome | Acceptance evidence | Blocked by |
| --- | --- | --- | --- |
| P01 ([#3093](https://github.com/OpenRAE/bigrae/issues/3093)) | Publish the closed `onprem/dedicated` installation settings, capability contract, version manifest, and synthetic inventory | Schema, secret classification, published-contract parity, unsupported capability, and sanitized diagnostics tests | #3083 (accepted ADR-075) |
| P02 ([#3094](https://github.com/OpenRAE/bigrae/issues/3094)) | Bootstrap the three Ubuntu/RKE2 platform hosts with Cilium, kube-vip, encrypted host storage, and explicit system-component policies | Repeatable install; host/disk mismatch refusal; real admission, restricted application namespaces, and network-policy tests; scoped ADR-006 amendment | P01 ([#3093](https://github.com/OpenRAE/bigrae/issues/3093)) |
| P03 ([#3095](https://github.com/OpenRAE/bigrae/issues/3095)) | Install Rook/Ceph block and RGW object services with host-separated replication, encryption, quotas, and credentials | One-host failure, recovery, full-disk behavior, TLS, scoped bucket access, and replication readback | P02 ([#3094](https://github.com/OpenRAE/bigrae/issues/3094)) |
| P04 ([#3096](https://github.com/OpenRAE/bigrae/issues/3096)) | Install OpenBao with offline recovery, scoped JWT roles, PKI, renewal, and secret rotation | Sealed-start recovery; no bootstrap dependency cycle; expired/wrong-role denial; root-token revocation; certificate overlap | P02 ([#3094](https://github.com/OpenRAE/bigrae/issues/3094)) |
| P05 ([#3097](https://github.com/OpenRAE/bigrae/issues/3097)) | Install CloudNativePG and separate database duties for application, provisioner, policy, identity, migration, and recovery | Verified TLS, cross-duty denial, failover, backup readiness, and migration-only privilege tests | P03, P04 |
| P06 ([#3098](https://github.com/OpenRAE/bigrae/issues/3098)) | Install RabbitMQ quorum queues and authenticated TLS Redis | Quorum loss/recovery, confirmed publication, persistence, quotas, dead letters, and advisory cache failure | P03, P04 |
| P07 ([#3099](https://github.com/OpenRAE/bigrae/issues/3099)) | Install Keycloak and implement native human login, service proofs, bootstrap, session rechecks, and revocation | Exact issuer/subject binding, MFA, denied group-derived grants, audience substitution, client rotation, and no Cognito/Google fallback | P04, P05 |
| P08 ([#3100](https://github.com/OpenRAE/bigrae/issues/3100)) | Implement RGW storage adapters for application and provisioner ports | Bounded version-bound reads, signed URLs, exact-object rights, atomic destination creation, overwrite races, and credential redaction | P01, P03, P04 |
| P09 ([#3101](https://github.com/OpenRAE/bigrae/issues/3101)) | Implement RabbitMQ queue/event adapters through the existing ports | Crash/ack/confirmation boundaries, reconnect with stale receipts, redelivery, poison messages, generation fences, and outbox recovery | P01, P06 |
| P10 ([#3102](https://github.com/OpenRAE/bigrae/issues/3102)) | Implement OpenBao secret/config and PostgreSQL authentication bindings across runtime entrypoints and process-role projections | Scoped create/read/rotate/delete where required; lease handling; no secret values in argv/logs/ConfigMaps; no provider fallback | P01, P04, P05; existing #2872 |
| P11 ([#3103](https://github.com/OpenRAE/bigrae/issues/3103)) | Render the dedicated application Helm profile with exact launcher/admission/environment parity and installed OpenFGA | Valid/tampered Jobs against the actual API server; RBAC, TLS, identity activation, runtime inventory, CSP, and explicit unavailable email features | P05, P06, P07, P08, P09, P10 |
| P12 ([#3104](https://github.com/OpenRAE/bigrae/issues/3104)) | Bootstrap standalone Proxmox hosts, encrypted boot storage, ZFS, trusted API identities, image inventory, and preallocated network slots | Host-key/CA checks, separated API-token privileges, host placement bounds, approved image provenance, and no guest host-shell authority | P01, P04 |
| P13 ([#3105](https://github.com/OpenRAE/bigrae/issues/3105)) | Realize range-local bridges, trusted gateways, and externally enforced deny/access/egress policy | Two-range root-guest and gateway-compromise escape tests; effective firewall-engine readback; spoofing and IPv6 denial | P12 ([#3104](https://github.com/OpenRAE/bigrae/issues/3104)) |
| P14 ([#3106](https://github.com/OpenRAE/bigrae/issues/3106)) | Implement the Proxmox range adapter and capacity inventory for provision/destroy/pause/resume | Existing RAES intent, complete-resource convergence, immutable provider identity, interrupted requests, cleanup uncertainty, and reservation retention | P10, P12, P13 |
| P15 ([#3107](https://github.com/OpenRAE/bigrae/issues/3107)) | Bind existing SSH/RDP and remote-access authorization to range gateways | Current owner/generation/channel checks, admitted gateway service proof, target isolation, revocation, and no direct hypervisor console | P07, P11, P14 |
| P16 ([#3108](https://github.com/OpenRAE/bigrae/issues/3108)) | Extend release packaging and the existing deployer with on-prem install/update/doctor/destroy orchestration | Exact manifest/provenance, private inputs, installation lock/journal, interrupted-stage recovery, saved ownership, image readback, and retained-data teardown | P02, P03, P04, P05, P06, P07, P11, P12 |
| P17 ([#3109](https://github.com/OpenRAE/bigrae/issues/3109)) | Deliver the backup server, coordinated maintenance checkpoints, complete broker recovery, restore/reconciliation, local monitoring, and alarms | Runtime append-only denial of retention deletion, offline-key restore, old-state/retained-guest reconciliation, expiry/storage alerts, and measured recovery objectives | P03, P04, P05, P06, P07, P14, P16 |
| P18 ([#3110](https://github.com/OpenRAE/bigrae/issues/3110)) | Qualify and publish the dedicated profile with operator procedures and the measured support matrix | Clean release install, full Linux/Windows lifecycle, two-range containment, platform host failure, interrupted update, restore, and teardown | P08, P09, P10, P11, P13, P14, P15, P16, P17 |

P01 must not advertise unimplemented runtime capabilities.
P11 remains unavailable for normal admission until its complete dependency set is installed and verified.
P18 records real qualification and opens support; unit tests or a rendered chart cannot do so.
A failed qualification changes the implementation before support opens.

Existing #2872 routes provisioner secrets and provider selection through their owning ports.
Issue #2872 is in On Prem and blocks P10 through the GitHub blocking API.
Keep its refactor behavior unchanged; add the on-prem implementation in P10.
Other open cloud cleanup, optional model-access, and participant-mechanism issues do not become mandatory merely because their names appear nearby.
The design requires no tracking, umbrella, or milestone-management issue.

## Design-change verification

Issue #3083 was planned as Path D: prose and static architecture decisions.
The security review found an additional executable installer-integrity obligation.
The maintainer authorized that repair in the same PR on 2026-12-11.
Its Path C work adds retained installer versions, digest checks, and pinned bootstrap-tool inputs with regression tests.
It adds no on-premises provider, new architecture enforcement layer, or requirement UID.
The prose changes remain Path D.

Review every criterion against the complete accepted design and the maintainer's dedicated-server choice.
Run Vale and the existing STE wrapper on explicit changed Markdown paths.
Review Diataxis purpose, terminology, technical meaning, headings, links, and diagram descriptions separately.
Run `python3 scripts/adr_guard/adr_guard.py --all --level ci`.
Reconcile ADR-075, the registry, architecture navigation, and the current support boundary after review findings.
The implementation PRs run their relevant native checks under the existing repository rules.

## Contradiction and supersession audit

| Existing authority or guidance | Disposition for this design |
| --- | --- |
| ADR-005/011: root-selected backend and provider seams | Extend with the accepted on-prem bundle; preserve their architecture |
| ADR-006: every namespace uses restricted Pod Security | Add a narrowly defined system-component amendment in P02; preserve application/Job enforcement |
| ADR-025: native lifecycle events and durability | Preserve SQL ownership and outbox/inbox semantics; implement the RabbitMQ port |
| ADR-030: no Kubernetes participant boundary | Preserve; participant KVM runs on separate hardware |
| ADR-039: one persisted substrate and four convergent operations | Preserve; qualify the Proxmox adapter over the full resource set |
| ADR-066: native identity and OpenFGA | Preserve domain authority; replace only provider-specific authentication and credential bindings for this bundle |
| ADR-008/070: GCP security and deployment | Keep GCP scope; their cloud services are not on-prem prerequisites |
| ADR-073: AWS security and deployment | Keep AWS scope; reuse release conventions without AWS service requirements |
| Current architecture handbook and deployment compatibility | Link the accepted design target and state that source support still contains only AWS/GCP |
| Root-configured bundle guidance | Add the accepted design profile separately from the supported-backend table; retire the stale local-backend issue reference |
| GDC provisioning and cloud containment evidence | Preserve their validation-only and backend-specific limits; they supply no Proxmox qualification |
| Operator and contributor cloud guides; maintained hidden cloud workflows | Keep their provider-specific procedures; do not advertise them as on-prem instructions |
| Documentation coverage manifest and published interfaces | Add operator and technical references as accepted design coverage; publish executable commands only with their implementation |

This is scoped supersession, not deletion of valid AWS/GCP decisions or historical evidence.
The accepted on-prem decision supersedes cloud-only assumptions where they were stated as universal installation requirements.
Current enforcement remains unchanged until its implementation pull requests land.
