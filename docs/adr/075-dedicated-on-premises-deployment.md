# ADR-075: Dedicated on-premises deployment

## Status

Accepted for [issue #3083](https://github.com/OpenRAE/bigrae/issues/3083).
The maintainer agreed to the complete dedicated-server design on 2026-12-11.
Implementation and release qualification follow the delivery plan.

## Context

BigRAE currently selects AWS or GCP backend bundles.
The shared Helm application package already separates application hosting from the participant range substrate.
A dedicated on-premises installation needs its own service implementations, identities, guest containment, and operator lifecycle.
The first profile must avoid customer infrastructure integration and air-gap engineering.

## Decision

1. Supply one `onprem` backend with a `dedicated` profile.
   Reuse the installation contract, release deployer, shared Helm chart, provider ports, domain services, and persisted range-backend binding.
   Do not add a parallel configuration framework or lifecycle controller.
2. Install RKE2 and Cilium on three dedicated Ubuntu platform servers.
   Supply Rook/Ceph, CloudNativePG PostgreSQL, RabbitMQ quorum queues, Redis, OpenBao, Keycloak, OpenFGA, and the application.
   Supply Traefik and kube-vip for the edge.
   Exact versions belong to one qualified, digest-pinned release manifest.
3. Run participant guests as KVM VMs on physically separate Proxmox range servers with local mirrored ZFS.
   Keep each complete range on one host with isolated local bridges and a trusted range gateway.
   Enforce access and egress outside participant guests and the gateway.
   Do not admit live-fire ranges until effective containment passes the existing qualification contract.
4. Install and maintain the stack through release-owned Ansible roles and existing deployment conventions.
   Initial host installation uses generated media and explicit disk confirmation.
   Arbitrary BMC, switch, customer cluster, hypervisor, identity, database, and storage integration are outside the first profile.
5. Use Keycloak-native human accounts and distinct service-account clients.
   Preserve ADR-066 principal, scope, credential, policy, and immutable issuer/subject contracts.
   Use OpenBao for scoped secret custody and internal certificate issuance.
   Keep bootstrap recovery material outside the services that depend on it.
6. Keep application state and operational evidence on installation-owned systems.
   A separate backup server accepts encrypted, append-only runtime recovery copies.
   New external data destinations require explicit authorization.
   Internet access for approved release acquisition does not authorize public exposure or guest egress.
7. Deliver the minimum qualified guest capability set explicitly.
   Unsupported apparatus, email-dependent features, cloud-only capabilities, and optional integrations fail admission or remain unavailable.
   There is no implicit cloud fallback or weakened security mode.

## Reasons and alternatives

One supplied stack limits integration combinations and gives the release a reproducible qualification target.
Three platform nodes support quorum services and host-separated state replicas.
The extra hardware and operating burden are explicit costs of that choice.
A smaller non-HA appliance would need a separate profile and recovery decision.

RKE2 retains the existing Kubernetes package and standard enforcement interfaces.
Proxmox supplies a mature KVM management interface on a separate guest boundary.
Putting participant VMs into the application cluster would conflict with ADR-030.
Building a new hypervisor controller or adopting a complete OpenStack cloud would add unnecessary initial scope.

Ceph supplies both persistent volumes and object storage.
RabbitMQ supplies durable queue and event delivery without changing domain message contracts.
Their selected versions still require adapter conformance tests; product names do not prove protocol semantics.
Keycloak and OpenBao provide standard identity and secret services instead of new application authentication or cryptographic systems.

Customer-managed infrastructure and enterprise identity federation remain future extensions through existing service and adapter boundaries.
They do not expand the first support matrix.

## Relationship to existing decisions

ADR-005 and ADR-011 continue to govern provider ports and bundle selection.
Their AWS/GCP-only descriptions are current-source statements, not limits on a future qualified backend.
ADR-025 and ADR-039 retain durable delivery and four-operation lifecycle authority.
ADR-030's prohibition on Kubernetes participant containment remains unchanged.
This design adds an independently qualified KVM substrate outside that boundary.
ADR-066 retains application identity and authorization authority.

This decision supersedes any interpretation that a dedicated on-premises deployment must use cloud-native provider identity or cloud-managed supporting services.
That supersession applies only to `onprem/dedicated`.
GCP-specific ADR-008/070 and AWS-specific ADR-073 remain authoritative for their backends.
Their current operating procedures are not on-premises installation instructions.

ADR-006's unqualified restricted-namespace statement needs an explicit foundation-component amendment before implementation.
The amendment must name exact system identities and required privileges while preserving restricted application and Job namespaces.
This ADR grants no active exception and changes no admission policy.

## Consequences and verification

The installation design needs three platform servers, one or more range servers, and a separate backup server.
A range-host failure interrupts its ranges; automatic guest failover and live migration are outside the first profile.
Platform host-failure tolerance and recovery objectives require measured qualification.
Consistent recovery checkpoints require a maintenance window, including a clean broker stop and preservation of broker node identities.
Physical and hypervisor administrators remain trusted.

The [design](../architecture/on-prem-deployment-design-3083.md) defines architecture, identity, DFDs, threats, controls, and recovery.
The [delivery plan](../architecture/on-prem-deployment-delivery-3083.md) maps each implementation change to one pull request and its dependencies.
No on-premises backend is registered or advertised by this delivery.


The delivery also repairs installer-integrity findings in the existing bootstrap and guest-agent paths.
The maintainer authorized that expanded scope in the same PR.
The existing agent digest field and new immutable version field bind upload validation, operation inputs, signed downloads, and guest execution.
Unverified historical installer records require re-upload rather than an implicit trust migration.
GDC workstation tools require approved pins and checksum verification before installation.
These changes implement the stated integrity control without registering the on-premises backend.

## P01 contract implementation

Issue #3093 registers experimental `onprem/dedicated` settings and release data through the existing installation contract.
It grants no runtime capabilities, lifecycle commands, identity bindings, or qualified support.
The [contract explanation](../architecture/on-prem-installation-contract.md) describes the implemented parsing and denial boundaries.
The documentation coverage registry links its operator validation guide and technical reference.
Frozen backend-contract snapshots and existing infrastructure admission policies remain unchanged.

## P02 foundation design constraints

The [platform foundation preflight](../architecture/on-prem-platform-foundation-preflight-3094.md) applies this decision to issue #3094 before implementation.
It identifies existing contract and deployment helpers, missing platform-network bindings, storage ownership, and effective admission boundaries.
P02 must deliver the scoped ADR-006 amendment with its controls and verification; this preflight grants no active exception.

## P03 storage design constraints

The [storage preflight](../architecture/on-prem-storage-preflight-3095.md) applies this decision to issue #3095 before implementation.
It identifies raw-disk rerun conflicts, closed foundation custody, generated Rook workloads, bootstrap key custody, and native storage verification boundaries.
The [storage explanation](../architecture/on-prem-storage.md) defines the implemented `onprem-storage` service, predecessor journal transition, LUKS/FSID disk custody, Scrypt/AES-GCM offline recovery key envelope, and ADR-006-R6 admission policies.
It grants no application runtime capability or qualified deployment support.

## P04 OpenBao and certificate services

Issue #3096 delivers the three-member OpenBao Raft cluster, Shamir unseal custody, scoped workload JWT roles, internal PKI intermediate lifecycle, token renewal, and overlap-verified rotation.
OpenBao runs under `restricted` Pod Security on verified LUKS-backed local volumes without Ceph, Keycloak, database, or ADR-006 privilege dependencies.
The [OpenBao preflight](../architecture/on-prem-openbao-preflight-3096.md) and [service explanation](../architecture/on-prem-openbao-services.md) define the boundaries and controls.
Runtime backend capabilities and application projections remain closed for P10, P11, and P18.

## P05 dedicated PostgreSQL services

Issue #3097 delivers the typed CloudNativePG installation contract, admission and network policies, TLS 1.3 and `scram-sha-256` verification, and six-category SQL duty separation.
The [PostgreSQL preflight](../architecture/on-prem-database-preflight-3097.md) and [service explanation](../architecture/on-prem-database.md) define the boundaries and operating limits.
Live three-host failover and backup restoration remain unverified until executed on a running cluster.
Runtime backend capabilities and qualified support remain closed for P10, P11, P17, and P18.

## P06 messaging and advisory cache services

Issue #3098 delivers the three-member RabbitMQ quorum-queue cluster and single-endpoint authenticated TLS Redis manifests, settings, release artifacts, one-time private credential custody, and probe contracts.
Both services run under `restricted` Pod Security without ADR-006 privilege exceptions.
Redis preserves Channels database 0 and admission-cache database 1 with password-only authentication compatible with `config/_redis.py`.
The [messaging preflight](../architecture/on-prem-messaging-preflight-3098.md) and [service explanation](../architecture/on-prem-messaging.md) define the boundaries and controls.
Runtime backend capabilities, adapters, and application projections remain closed for P10, P11, and P18.

## P07 dedicated Keycloak identity

Issue #3099 delivers the Keycloak installation stage, exact issuer and subject binding, password and OTP login, service proofs, session checks and client rotation.
Every native Keycloak user must use password and OTP. Temporary CTF users keep their local login and have no Keycloak account.
The dedicated selection has no Cognito or Google fallback.

The [identity architecture](../architecture/on-prem-keycloak.md) defines the boundaries, failure behavior and limits.
Cluster isolation and multiple-host operation remain unverified until executed on a running cluster.
Runtime backend capabilities and qualified support remain closed for P10, P11, P17, and P18.

## P08 RGW storage adapters

Issue #3100 adds one Django-free `RGWObjectStorage` implementation of `ObjectStorage` under `shared.contracts.cloud.onprem.storage`, re-exported by both the application and provisioner packages.
It enforces explicit HTTPS endpoints, a separate signing origin, a verified TLS CA bundle, and explicit credentials.
It binds each request to an exact bucket, operation, and key scope.
It supplies version- and ETag-bound reads, and atomic `IfNoneMatch="*"` creation without retries.
Its errors contain no values, and it redacts credentials.

Runtime backend capabilities remain closed for P10, P11, and P18.
The [RGW preflight](../architecture/on-prem-rgw-preflight-3100.md) and [adapter explanation](../architecture/on-prem-rgw.md) define the boundaries and limits.

## P12 dedicated Proxmox range-host bootstrap

Issue #3104 delivers standalone Proxmox VE host admission, encrypted two-disk ZFS mirror verification, privilege-separated API identities, approved KVM image staging, and preallocated Simple-zone network slots.
The [range-host preflight](../architecture/on-prem-range-host-preflight-3104.md) and [architecture explanation](../architecture/on-prem-range-hosts.md) define the trust boundaries, custody metadata, and API confinement probes.
Guest containment qualification (P13), runtime lifecycle operations (P14), participant access (P15), and qualified deployment support (P18) remain closed.

## Summary

Accepted by the maintainer on 2026-12-11 under issue #3083. Supply one dedicated
RKE2 platform with installation-owned state, identity and secret services,
separate Proxmox/KVM guest hardware, and a dedicated backup server. Reuse
existing backend, release, domain and lifecycle contracts. Implementation
qualification remains pending. No runtime backend, enforcement exception or live
support is introduced.

## Scope

`onprem`

## Rules

## Enforcement

- agent-policy

## Evidence

- `https://github.com/OpenRAE/bigrae/issues/3083`
- `docs/adr/075-dedicated-on-premises-deployment.md`
- `docs/architecture/on-prem-deployment-design-3083.md`
- `docs/architecture/on-prem-deployment-delivery-3083.md`
- `docs/architecture/on-prem-platform-foundation-preflight-3094.md`
- `docs/architecture/on-prem-storage-preflight-3095.md`
- `docs/architecture/on-prem-storage.md`
- `docs/architecture/on-prem-openbao-preflight-3096.md`
- `docs/architecture/on-prem-openbao-services.md`
- `docs/architecture/on-prem-database-preflight-3097.md`
- `docs/architecture/on-prem-database.md`
- `docs/architecture/on-prem-messaging-preflight-3098.md`
- `docs/architecture/on-prem-messaging.md`
- `docs/architecture/on-prem-keycloak.md`
- `docs/architecture/on-prem-range-host-preflight-3104.md`
- `docs/architecture/on-prem-range-hosts.md`
