# Dedicated on-premises deployment design

Status: proposed for issue #3083. Agreement on the complete design is pending.

The maintainer selected dedicated servers on 2026-12-11.
BigRAE supplies one infrastructure stack and manages its software lifecycle.
The customer supplies hardware, power, cabling, addresses, a hostname, and authorized installation access.
Customer Kubernetes, hypervisors, directory services, databases, and storage integrations are outside the first profile.
Air-gapped deployment is outside scope.

This explanation describes a target architecture, not current product support.
The [preflight](on-prem-deployment-preflight-3083.md) records the source assessment.
[ADR-075](../adr/075-dedicated-on-premises-deployment.md) records the proposed decisions and their reasons.
The [delivery plan](on-prem-deployment-delivery-3083.md) separates implementation work from the architecture.

## Deployment topology

The first profile uses three dedicated platform servers and at least one separate range server.
A separate backup server holds encrypted recovery copies.
This footprint provides quorum for platform state without mixing participant guests with trusted application workloads.
It is a proposed minimum topology, not a measured participant-capacity promise.

Platform servers run Ubuntu Server 24.04 LTS and RKE2.
Cilium enforces the application network policies.
Rook manages Ceph block storage and its S3-compatible RADOS Gateway.
Each platform server supplies a dedicated data disk; Ceph keeps three replicas across hosts.
Boot disks and data disks have separate ownership and installation checks.
Capacity planning reserves space for replication, recovery, and service growth.

Range servers run Proxmox VE with KVM and local mirrored ZFS storage.
They are independent hosts in the first profile, not a shared Proxmox cluster.
Each complete range fits on one host.
Additional hosts add placement capacity; live migration and automatic guest failover are outside the first profile.
A failed range host interrupts its ranges and retains their resource reservations until reconciliation establishes their state.

The release manifest pins the exact OS images, RKE2 version, operators, charts, container digests, and Proxmox package versions.
There is no floating `latest` dependency.
One tested version combination defines support; a new combination requires qualification.
Hardware virtualization, supported disks, and sufficient memory are installation prerequisites.
Guest capacity comes from measured host inventory and declared workload demand.

```mermaid
flowchart TB
    Browser[Participant or administrator browser]
    Operator[Authorized installation operator]
    Release[Approved release distribution]
    subgraph Trusted[Trusted platform hardware: three servers]
        Edge[Traefik edge and virtual IP]
        App[Shared BigRAE Helm application and workers]
        Jobs[Isolated provisioner and plugin Jobs]
        Identity[Keycloak and OpenFGA]
        State[PostgreSQL, RabbitMQ, Redis, OpenBao and Ceph]
        Edge --> App
        App --> Identity
        App --> State
        App --> Jobs
    end
    subgraph Range[Separate range hardware]
        API[Proxmox management API]
        Cell[Dedicated range bridges and trusted gateway VM]
        Guests[Participant-controlled KVM guests]
        API --> Cell
        Cell --> Guests
    end
    Backup[Dedicated backup server]
    Browser -->|HTTPS| Edge
    Operator -->|Private management network| Trusted
    Release -->|Verified digests and provenance| Operator
    Jobs -->|Scoped HTTPS management calls| API
    App -->|Authorized SSH or RDP through range gateway| Cell
    State -->|Encrypted recovery copies| Backup
```

The diagram separates physical hosting, operator access, application state, and participant execution.
No range server joins the platform Kubernetes cluster.
No participant workload shares its kernel with the platform.

## Supplied services

| Function | Selected implementation | Ownership and failure behavior |
| --- | --- | --- |
| Host configuration | Ansible roles invoked by the existing release deployer | Explicit inventory, resumable stages, host-key verification, private inputs, and sanitized failures |
| Platform cluster | RKE2 with Cilium | Three control-plane nodes, encrypted Kubernetes secrets, restricted application namespaces, and private API access |
| Edge | Traefik with kube-vip | One supplied virtual IP, TLS, same-origin application, WebSocket support, and restricted administrator endpoints |
| Persistent volumes and objects | Rook/Ceph RBD and RGW | Host-separated replicas, bucket-specific credentials, versioned objects, quotas, and full-storage admission failure |
| Database | PostgreSQL through CloudNativePG | Separate application, provisioner, policy, identity, migration, and backup duties; verified TLS |
| Durable messaging | RabbitMQ quorum queues | Persistent messages, publisher confirmation, explicit acknowledgements, retry, and dead-letter queues |
| Cache and channels | Redis | TLS and authentication; advisory delivery only; loss cannot become lifecycle truth |
| Human authentication | Installation-owned Keycloak | Native users and administrator MFA; no customer federation in the first profile |
| Application authorization | Existing OpenFGA package and pinned model | Existing Principal, Account, ResourceScope, credential ceiling, and unavailable-policy denial |
| Secrets and internal certificates | OpenBao with integrated Raft storage and PKI | Scoped workload reads, leased credentials, rotation, audit, and manual recovery-key custody |
| Runtime and guest images | Distribution registry for local caching; Ceph for guest artifacts | Digest verification, approved image inventory, and no executable installation authorized by pack content |
| Range virtualization | Proxmox VE KVM | Persisted host/VM/disk/network identity, bounded placement, exact cleanup, pause, and resume |
| Backup | Dedicated Ubuntu server with restic and restricted rest-server | Encrypted, append-only runtime writes; separate retention administrator and restore credentials |
| Health and operations | Existing application health, Prometheus and Alertmanager | Local metrics and alerts, bounded structured logs, private diagnostics, and storage/expiry alarms |

Operator-installed system components need privileges that application workloads must never receive.
The foundation policy identifies exact infrastructure namespaces, service accounts, digests, permissions, and host mounts.
Cilium, Rook, CSI, and virtual-IP components receive only those documented privileges.
The application, provisioner, plugin, and preparation boundaries retain their existing restrictions.
ADR-006 needs a scoped infrastructure amendment before those components ship.
A general namespace exemption or disabled admission policy is not the design.

## Installation and ownership

The backend identifier is `onprem`; its initial profile is `dedicated`.
The existing installation registry and closed settings contract own that selection.
Validated settings identify hosts, disk serials, address pools, virtual IPs, DNS names, trust references, and capacity limits.
Settings contain secret references, not credentials.
Generated runtime configuration binds each process to implemented capabilities without AWS or Google fallbacks.

The release deployer extends the existing install, update, doctor, and destroy conventions.
Proposed on-premises subcommands are design targets, not available commands.
The operator uses generated Ubuntu and supported Debian installation media for initial host installation.
Range-host Debian installation establishes encrypted boot storage before the pinned Proxmox packages are installed.
The standard Proxmox ISO is not assumed to encrypt the host boot volume.

The first profile does not automate arbitrary BMC products or switch firmware.
Ansible configures the installed hosts and establishes the pinned foundation.
Every destructive disk operation needs exact host/disk confirmation from the operator.

A deployment identifier and host fingerprints bind inventory, ownership records, and a private installation journal.
An operator-owned lock serializes installation changes before cluster state exists.
Later changes also acquire the deployment lease and compare the retained journal generation.
A copied input bundle cannot authorize changes to another installation.
The journal and secret references remain recoverable outside the cluster.

Bootstrap order is hosts, cluster, storage, OpenBao, database, identity, messaging, policy activation, and application admission.
OpenBao starts from operator-held recovery material and local bootstrap TLS trust.
Its unseal keys do not depend on Keycloak, its own secret engine, or the database that it protects.
The bootstrap root token is revoked after scoped identities and recovery access are verified.
OpenBao PKI uses an installation intermediate beneath an operator-held offline root.
Trust bundles reach Python, Java, PostgreSQL, Redis, RabbitMQ, registry, and hypervisor clients.

The public edge uses an operator-supplied certificate or an explicitly enabled ACME flow.
Private deployments do not require public exposure or public DNS publication.
The customer supplies the hostname mapping and approved network segments.
The installer checks those prerequisites instead of integrating with arbitrary network-management systems.

## Identity and authority

Human login uses Keycloak Authorization Code flow with PKCE, state, nonce, and exact redirect addresses.
The existing verified-identity boundary validates signature, issuer, audience, subject, and required assurance facts.
The immutable issuer/subject pair binds one application principal.
An email address, Keycloak group, or infrastructure role cannot grant application permissions.

Bootstrap creates one exact Keycloak user and records its returned immutable identity before application activation.
The existing identity-cutover services establish its application administrator authority and pinned OpenFGA store/model.
There is no email-based administrator discovery or fallback superuser bypass.
Administrator MFA is required before normal admission opens.
Local temporary CTF users retain their existing origin marker and event authority.

Session rechecks use a least-privilege Keycloak client to verify account enablement and the admitted identity.
Logout, account disablement, and binding changes revoke the affected sessions through existing application controls.
Provider unavailability denies identity-sensitive admission instead of preserving unlimited cached access.
The implementation must preserve existing recheck deadlines and publish measured revocation bounds.

Service principals use dedicated Keycloak service-account clients and short-lived audience-bound access tokens.
Application admission still requires an exact registered issuer/subject/audience tuple and the existing credential ceiling.
Client credentials reside in OpenBao and rotate with overlapping verification followed by old-credential revocation.
A Kubernetes service account is infrastructure identity, not automatic application authority.
OpenBao JWT authentication uses an explicitly projected, audience-bound workload token and verified cluster trust.
That token grants no Kubernetes API access; normal application pods retain API-token automount denial.

Only the existing dedicated launcher can create provisioner Jobs and their input Secrets.

Operator infrastructure accounts, Keycloak administration, application administration, backup administration, and recovery-key custody remain separate duties.
Hypervisor runtime tokens have privilege separation and no host-shell or installation authority.
The foundation preallocates bounded Simple-zone network slots and denies runtime host-network mutation.
Runtime credentials can use only deployment-owned VM pools, storage, and network slots.
Slot release requires baseline readback after guest, gateway, and firewall cleanup.
Exhausted slots fail placement instead of requesting broader host permissions.

Foundation changes use a separate operator identity.
The gateway authority endpoint uses its own admitted service principal.

Email-dependent invitations and magic-link workflows are unavailable in the first profile unless a later approved mail capability is installed.
Native account creation, administrator MFA, password recovery by an authorized administrator, and temporary CTF accounts do not require customer SMTP integration.
The UI must report unavailable email features explicitly.

## Guest containment and networking

The first profile is IPv4-only.
Unsupported address families fail configuration checks; guest IPv6 cannot bypass host enforcement.
Separate network interfaces or VLANs carry operator management, platform services, participant ingress, and range transit.
Routing between these segments is denied unless the deployment declares a required flow.

Each range has unnumbered, host-local Proxmox Simple-zone bridges with no physical uplink.
Multiple guest subnets remain within that range's host allocation.
A trusted gateway VM supplies the approved access, management, and optional internet paths.
Participant guests never receive a management-network interface or hypervisor credentials.
The host firewall enforces the gateway's transit permissions outside the gateway VM.
Compromising that gateway cannot authorize a peer-range or platform connection.

The selected Proxmox firewall implementation must enforce the rendered VM and forwarded-traffic rules.
The installer verifies the active engine and effective rules; an accepted configuration file is insufficient.
MAC/IP spoofing, VLAN tags, IPv6, link-local traffic, and gateway compromise belong in the escape tests.
Proxmox documentation distinguishes its firewall engines; rules ignored by an engine cannot satisfy admission.

Gateway ingress admits only approved provisioner management and application-authorized SSH/RDP channels.
Gateway egress denies management, Kubernetes, service, node, hypervisor, backup, peer-range, and infrastructure API destinations.
Explicit DNS and internet policy follow the existing range-egress contract.
Optional web access uses the allowed public-address complement and preserves the internal-address deny inventory.
Participants receive no direct Proxmox console, API, or host-shell path.

The native lifecycle adapter consumes existing validated RAES intent and persists exact provider identities.
Pause stops guest execution while preserving required disks and networks; resume verifies their ownership before starting guests.
An interrupted request is reconciled from observed identities and generation fences.
Destroy removes only resources owned by the admitted operation.
Unknown absence preserves cleanup records, credentials needed for recovery, and capacity reservations.

The initial capability set covers qualified Linux/Windows VMs, container hosts inside VMs, guest networking, SSH/RDP, and the four lifecycle operations.
NGFW images, GPU placement, cloud-native resources, participant VPN, external model services, and cross-host ranges require separate capability qualification.
Unsupported apparatus fails admission before resources are allocated.
Private pack adapters remain in their owning repositories and use the public SDK.

## Data flows and stores

```mermaid
flowchart LR
    subgraph Outside[Browser and operator boundary]
        U[Human browser]
        O[Installation operator]
    end
    subgraph Platform[Trusted platform boundary]
        K[Keycloak]
        P[Portal and domain services]
        F[OpenFGA]
        D[(PostgreSQL: identity, intents, results, operations and audit)]
        Q[(RabbitMQ: durable deliveries)]
        B[(OpenBao: secrets and certificates)]
        S[(Ceph: uploads, images and retained evidence)]
        L[Dedicated launcher]
        J[Provisioner Job]
        G[Authorized access gateway]
    end
    subgraph Hypervisor[Range management boundary]
        H[Proxmox API and host enforcement]
        R[Trusted range gateway]
    end
    subgraph Untrusted[Participant execution boundary]
        V[Guest VMs]
    end
    T[(Separate encrypted backup store)]
    U -->|F1: HTTPS authentication| K
    K -->|F2: verified identity evidence| P
    U -->|F3: session, CSRF and requested action| P
    P -->|F4: scoped permission decision| F
    P -->|F5: atomic intent and audit| D
    D -->|F6: committed outbox records| P
    P -->|F7: confirmed durable messages| Q
    D -->|F8: leased SQL launch intent and immutable input| L
    L -->|F9: pinned Job and Secret-backed input| J
    B -->|F10: scoped credentials and TLS material| J
    J -->|F11: owner-bound provider effects and readback| H
    H -->|F12: isolated VM and network realization| V
    J -->|F13: append-only SQL operation result inbox| D
    D -->|F14: leased results for transactional Engine application| P
    U -->|F15: authorized session request| G
    P -->|F16: current target and channel authority| G
    G -->|F17: approved channel| R
    R -->|F18: range-bound SSH or RDP| V
    P -->|F19: version-bound objects and scoped URLs| S
    O -->|F20: verified release and private installation input| H
    D -->|F21: coordinated encrypted recovery copies| T
    S -->|F22: versioned encrypted object recovery copies| T
    B -->|F23: encrypted Raft recovery snapshots| T
```

The Engine result applier commits generation-checked state and notification outbox records in the same SQL transaction.
F6 and F7 deliver those committed notifications through the broker.
Launch retry, result application, and event delivery retain separate workers and failure boundaries under ADR-043.
F20 also configures the platform foundation through private operator access.
Identity, policy, journal, and certificate backups join the same recorded recovery set.

The browser may reach a dedicated RGW upload hostname with an exact-object signed URL.
Its CORS policy names only the application origin and required methods.
Application CSP retains same-origin displayed content; a signed upload URL grants no catalog permission.

RabbitMQ adapts the existing queue and event ports with bounded receive handles and explicit acknowledgement after handler success.
Consumers keep their native connection/channel delivery ownership until acknowledgement or requeue.
Disconnects invalidate old handles and cause redelivery; an old handle cannot acknowledge a new delivery.
SQL intent, inbox, and outbox records remain authoritative across broker recovery.

Ceph adapters preserve byte limits, exact version/ETag checks, and create-only destination writes.
An S3-compatible label does not prove these semantics.
Where server-side copy cannot enforce both preconditions, use a bounded version-bound download followed by an atomic create-only PUT.
A preliminary existence check followed by an unconditional write is forbidden.
The pinned RGW version must pass concurrent overwrite and destination-race tests before backend admission opens.
If it cannot, the profile remains unavailable until a reviewed storage decision resolves the gap.

## Security controls and evidence

| Threat and boundary | Required control | Verification |
| --- | --- | --- |
| Participant reaches another trust domain | KVM boundary, separate hardware, host-enforced deny inventory, isolated bridges | Two simultaneous ranges; root guest and compromised gateway probes across IPv4/IPv6 and protocol families |
| Stolen workload credential expands authority | Distinct OpenBao roles, database duties, Keycloak clients, scoped Proxmox tokens, and application admission | Cross-role denial tests; revocation, rotation, expiration, and issuer/audience substitution tests |
| Malformed operation launches arbitrary code | Existing closed parsers, immutable generation, pinned image, launcher RBAC and validating admission | Real API-server valid/tampered Job tests and parser/adversarial contract tests |
| Upload changes after validation | Version-bound reads, byte limits, atomic destination creation, and exact custody | Concurrent replacement, duplicate finalization, oversized transfer, and missing-identity tests |
| Message duplication or broker loss corrupts lifecycle | SQL outbox/inbox, publisher confirmation, acknowledgement after handler, generation fences | Crash before/after commit, lost confirmation, redelivery, poison message, and broker rebuild tests |
| Backup theft or infrastructure loss exposes state | Disk encryption, verified TLS, encrypted recovery sets, separate retention authority, offline keys | Stolen-disk access denial, backup credential scope, clean-host restore, and key-loss exercises |
| Compromised release or installer changes hosts | Exact digests, existing provenance verification, host identity, saved plans, exclusive lease, and private inputs | Wrong signer/digest/host refusal, concurrent installer refusal, interrupted-stage recovery, and redaction checks |
| Privileged foundation component escapes scope | Explicit infrastructure identity and mount inventory; restricted application namespaces | Effective RBAC/admission tests and review of every privileged system workload |

Hardware administrators and the hypervisor remain trusted.
Hypervisor vulnerabilities and a common-site failure remain residual risks.
Separate guest hardware limits their effect on the application kernel but cannot eliminate hardware or physical threats.
The design makes no certification, measured performance, availability SLA, or live containment claim.

## Failure, recovery, and updates

Loss of policy or identity verification closes affected admission.
Loss of OpenBao blocks secret-dependent work; existing processes cannot bypass expired leases or service revocation.
SQL unavailability blocks authoritative mutation; RabbitMQ unavailability retains undelivered SQL outbox records.
Storage exhaustion blocks new uploads and provisioning before unsafe partial allocation.
New work stops when capacity or host identity cannot be verified.

Platform services distribute replicas across the three platform hosts.
A single host outage is the qualification target, not an accepted result until fault tests pass.
Guacamole session affinity and replica limits retain the current chart contract.
An interrupted remote session is reauthorized rather than assumed recoverable from another replica.
The single initial range host has no automatic guest failover.

Recovery copies include SQL, OpenFGA tuples/model bindings, Keycloak identity, OpenBao snapshots, object versions, installation journals, and ownership state.
Recovery sets also retain RabbitMQ definitions, message data, exact broker node names, and deployment configuration.
An exported broker definition does not back up queued messages.

Scheduled recovery checkpoints use a maintenance window and pause admission, publishers, consumers, and infrastructure mutations.
The checkpoint waits for admitted operations to settle; a timeout fails the checkpoint and raises an alert.
It takes a native PostgreSQL backup, an etcd snapshot, an OpenBao Raft snapshot, and a version-bound object inventory.
Broker message copies follow a clean cluster stop and preserve node identities, including dead-letter queues.
The completed manifest binds every store, key reference, release version, and journal generation before writes resume.

Recovery keys are held separately from encrypted backups.
The backup server accepts append-only runtime writes; retention pruning uses a separate offline administrative credential.
A runtime compromise must not authorize deletion of all recovery generations.

The first recovery targets are a 24-hour recovery point and restoration within eight working hours after replacement hardware is ready.
These are acceptance targets that qualification must measure.
Active range memory is not backed up; disposable guests are rebuilt only after ownership reconciliation and retained-data decisions.
Restore closes admission, restores the matched recovery set, checks keys and policy, reconciles actual guests, and then opens admission.
Restoring older SQL never authorizes blind recreation or deletion of surviving hypervisor resources.

Updates verify the complete pinned release, establish a recovery point, acquire the installation lease, and follow dependency order.
Service compatibility and database migration direction determine rollback eligibility.
A Helm rollback does not reverse database, identity, policy, host-package, or hypervisor changes.
Full removal requires an explicit installation confirmation and verified range cleanup.
Customer data, backups, recovery keys, and retained foundation resources need separate deletion decisions.

## Runtime projections and admission

The dedicated profile extends the existing task profile and process-role environment inventories together.
It supplies registry authentication, internal CA files, and narrowly scoped workload-token projections through exact named inputs.
Current provisioner admission does not yet admit those shapes.
P11 must update the renderer and admission policy in one change, with valid and tampered API-server tests.
Additional arbitrary mounts, mutable images, sidecars, or unbounded environment values remain denied.
The application entrypoint and provisioner entrypoint must both reject missing native on-prem bindings.

The registry cache copies exact verified artifacts and their provenance before workload rollout.
Initial foundation images come from approved upstream release locations before the local cache exists.
Node registry credentials and CA trust are installed through the foundation's private configuration path.
Private pack images retain administrator-authorized acquisition and isolated execution.
A registry outage may delay new pulls; it cannot redirect a workload to an unverified public image.

An installation supplies internal DNS resolution and approved upstream time sources.
The first profile uses static IPv4 addresses and kube-vip ARP mode on the declared platform segment.
The switch must permit the documented virtual-IP announcements; BGP integration is outside the first profile.
No internet-facing telemetry, mail, model service, or customer data export is enabled by default.

Host disks use LUKS on Ubuntu and encrypted ZFS datasets on Proxmox.
Cold-start recovery can require operator key entry; unattended recovery after complete power loss is not promised.
OpenBao uses three Shamir shares with a two-share unseal threshold.
Recovery copies and offline root keys have separate custodians from runtime credentials.

## References and applicability

These official references inform the proposed selections; the release must use its matching versioned documentation.

- [RKE2 production hardening](https://docs.rke2.io/security/hardening_guide)
- [RKE2 quorum topology](https://docs.rke2.io/install/ha)
- [Rook storage prerequisites](https://rook.io/docs/rook/latest-release/Getting-Started/Prerequisites/prerequisites/)
- [Ceph RGW object operations](https://docs.ceph.com/en/tentacle/radosgw/s3/objectops/)
- [RabbitMQ quorum queues](https://www.rabbitmq.com/docs/quorum-queues)
- [RabbitMQ message recovery constraints](https://www.rabbitmq.com/docs/backup)
- [CloudNativePG security](https://cloudnative-pg.io/docs/current/security/)
- [Keycloak OpenID Connect interfaces](https://www.keycloak.org/securing-apps/oidc-layers)
- [OpenBao recovery seal](https://openbao.org/docs/concepts/seal/)
- [OpenBao PKI](https://openbao.org/docs/secrets/pki/)
- [OpenBao workload JWT verification](https://openbao.org/docs/auth/jwt/)
- [Rest-server append-only mode](https://github.com/restic/rest-server#append-only-mode)
- [Distribution registry](https://distribution.github.io/distribution/)
- [Kube-vip network modes](https://kube-vip.io/docs/installation/static/)
- [Proxmox installation and hardware](https://pve.proxmox.com/pve-docs/chapter-pve-installation.html)
- [Proxmox Simple zones](https://pve.proxmox.com/pve-docs/chapter-pvesdn.html)
- [Proxmox firewall engines](https://pve.proxmox.com/pve-docs/chapter-pve-firewall.html)
- [Proxmox privilege-separated API tokens](https://pve.proxmox.com/pve-docs/chapter-pveum.html)

Proxmox documentation was retrieved directly from its official site when the browser reader could not open it.
The source review used baseline `57e0cf6c99a477160100f72dfcc373bb9b6a8d27`.
No selected service has been installed, contacted with customer credentials, or used to receive project material.

## Installer integrity repair in this delivery

The maintainer authorized the review repair in this PR on 2026-12-11.
This expands the design delivery without implementing the proposed on-premises backend.

Upload finalization hashes bounded, identity-bound staged bytes and verifies the installed copy against that digest.
The catalog retains the installed immutable provider version and the existing SHA-256 field.
The existing operation contract carries both values to the provisioner.
Both download-signing paths bind the retained version; missing identity cannot mint an installer download.

AWS object-version reads have an object-scoped permission separate from bucket listing.
The GCS signer includes the retained generation explicitly in the signed URL.

Linux and Windows verify the digest after download and immediately before privileged execution.
Private staging directories prevent unprivileged replacement between steps, and certificate checks remain enabled.
Historical installers without retained identity require a new verified upload; no migration silently trusts current object bytes.

GDC validation bootstrap requires an exact signed-repository Docker package version and approved kubectl and bmctl SHA-256 values.
Mutable convenience scripts and moving kubectl release selection are removed.
The operator supplies pins from an approved inventory before bootstrap effects begin.
The command verifies downloaded or staged binaries before installation and verifies the installed package version.
These repairs preserve the SQL authority, service, and cloud-provider boundaries described above.
