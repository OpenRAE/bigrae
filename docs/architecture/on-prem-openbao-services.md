# Dedicated OpenBao and certificate services

This explanation defines the P04 secret and certificate foundation for [issue #3096](https://github.com/OpenRAE/bigrae/issues/3096).
It applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md), the [accepted design](on-prem-deployment-design-3083.md), and the [preflight](on-prem-openbao-preflight-3096.md).
The [platform foundation](on-prem-platform-foundation.md) supplies the three RKE2 hosts, LUKS checks, and network enforcement.
P10 owns runtime application adapters, P11 owns application projections, and P18 owns live qualification.

## Components and contracts

The installation loader owns operator intent through an optional closed `openbao` settings block.
The release manifest pins the OpenBao component, its container image archive, and its reviewed configuration.
The existing deployer runs a release-owned Ansible role and applies closed Kubernetes manifests.
No parallel configuration schema, upstream Helm hook, mutating injector, or runtime capability is introduced.

Three OpenBao Raft members run in the `bigrae-openbao` namespace, with one member on each platform host.
Each member runs as dedicated non-root UID `64320` and GID `64320` (`bigrae-openbao`) under the `restricted` Pod Security Standard.
Host preflight refuses installation if another host account or group owns UID or GID `64320`, and the Ansible role reserves `bigrae-openbao` before creating `0700` storage directories.
OpenBao 2.x removes `mlock` natively, avoiding BoltDB memory-mapped storage hazards without `IPC_LOCK` or ADR-006 privilege exceptions.
Verified host LUKS encryption and encrypted swap protect persistent and paged memory on each platform server.

OpenBao depends on P02 rather than P03, so it cannot depend on Rook or Ceph.
Node-bound local PersistentVolumes mount `/var/lib/bigrae/openbao/data` and `/var/lib/bigrae/openbao/audit` on verified LUKS storage.
Host checks verify available capacity, directory ownership, and member binding before Pods start.
OpenBao leaves the dedicated P03 Ceph data disk untouched and continues operating after P03 consumes that disk.

The StatefulSet uses the `OnDelete` update strategy and strict host anti-affinity.
Automatic rolling updates would leave a restarted Shamir-sealed member unavailable and risk Raft quorum loss.
The deployer serializes member restarts, unseals each member, and verifies three-voter quorum before continuing.
A headless peer Service reaches sealed Pods for unsealing, while the client Service routes only to unsealed members.

## Bootstrap independence and custody

OpenBao starts without Keycloak, CloudNativePG, OpenFGA, Ceph, or its own live PKI engine.
An operator-custody bootstrap listener CA signs OpenBao's listener and Raft peer certificates.
If the listener certificate expires while OpenBao is sealed, the operator renews it directly before unsealing.
The installation offline root CA private key remains outside OpenBao, the cluster, and the input bundle.

Initialization uses three Shamir unseal shares with a two-share threshold.
The command writes each share to a separate confined `0700` custody directory and verifies its digest before recording progress.
No input bundle, Kubernetes Secret, stdout stream, or stage journal holds the unseal threshold or root token.
An interrupted initialization without verified share custody stops for explicit operator recovery instead of re-initializing.

The initial root token stays only in process memory during first bootstrap.
Each member configuration declares a hashed `file` audit device from startup, blocking runtime `/sys/audit` modification.
The bootstrap root verifies active file auditing, configures mounts and policies, revokes any surviving root accessors, and revokes itself.
Post-revocation PKI and KV administration uses a short-lived audience-bound Kubernetes token minted by the operator over authenticated SSH.
That token maps to the `foundation-operator` JWT role, which lacks root, JWT-role, policy-escalation, and audit-disablement rights.
Day-2 JWKS or JWT-role updates require two Shamir shares to mint and immediately revoke a transient recovery root token.

Adding `openbao` settings after P02 uses a narrow authorized journal binding transition.
The transition requires completed P02 contracts and proves that every P02 host, network, and trust field is unchanged.
It preserves the installation identifier, monotonic journal generation, and retained P02 system Pod contracts.
OpenBao state and rotation records live in `openbao-state.json` under the same exclusive operator lock.

## Authentication, PKI, and rotation

Workload authentication uses OpenBao's JWT engine with projected, short-lived service-account tokens and a dedicated audience.
The token audience grants no Kubernetes API or application authority, and default API token automount stays disabled.
Because P02 disables anonymous Kubernetes API access, the operator fetches RKE2 JWKS public keys over authenticated SSH.
OpenBao validates signatures locally against those pinned PEM keys and the exact cluster issuer without `TokenReview` RBAC.

Each workload JWT role binds one exact issuer, dedicated audience, namespace, and non-default service account.
Bootstrap creates a dedicated zero-secret `openbao-auth-probe` service account inside `bigrae-openbao` so JWT login and denial checks succeed before downstream workload namespaces exist.
Scoped policies permit only declared KV version 2 duty reads, declared PKI role issuance, and self-token renewal.
Because local JWT checks do not query `TokenReview`, deleted-Pod tokens remain cryptographically valid until JWT expiry.
Short token lifetimes, bounded `token_max_ttl` renewal ceilings, and explicit accessor or signing-key revocation bound that window.

OpenBao generates its internal PKI intermediate private key inside the `pki_int` engine and exports only the CSR.
The offline root signs the intermediate CSR externally, and the deployer verifies the chain against `ca_bundle_ref` before import.
PKI roles restrict DNS names, trusted IPv4 SANs, usages, and leaf lifetimes below the remaining issuer validity.
Public CA bundles publish only `ca.crt` certificates to ConfigMaps, while private keys stay in `0400` Secrets.

## Data flow and rotation state diagrams

```mermaid
flowchart LR
    subgraph Custody[Operator and offline custody boundary]
        Op[Installation operator]
        Shares[(Three separated Shamir share directories)]
        RootCA[Offline root CA custodian]
        State[(Locked journal, listener CA and OpenBao state)]
    end
    subgraph Cluster[Trusted RKE2 platform boundary]
        API[RKE2 API and JWKS endpoint]
        Bao[Three OpenBao Raft members in bigrae-openbao]
        Disk[(LUKS local Raft data and file audit PVs)]
        Trust[(Public CA ConfigMap and TLS Secrets)]
        Client[Declared platform service Pod]
    end
    Op -->|F1: verified release, host checks and private SSH stdin| Bao
    Bao -->|F2: initial Shamir shares written once| Shares
    Op -->|F3: threshold unseal shares over verified TLS| Bao
    Op -->|F4: exclusive lock, generation and safe digests| State
    API -->|F5: authenticated issuer and JWKS public keys| Op
    Op -->|F6: pinned PEM verification keys and closed roles| Bao
    Bao -->|F7: unsigned intermediate CSR| RootCA
    RootCA -->|F8: signed intermediate certificate chain| Op
    Op -->|F9: verified intermediate and CRL configuration| Bao
    Bao -->|F10: encrypted Raft log and hashed file audit| Disk
    Op -->|F11: overlapping public CA bundle and rotated TLS Secret| Trust
    Client -->|F12: custom-audience JWT login, renewal and scoped read| Bao
    Trust -->|F13: mounted public CA trust and service TLS material| Client
```

Text alternative: the operator authenticates to the RKE2 hosts and locks local state.
The operator initializes OpenBao into three separate share directories and unseals the three Raft members over bootstrap listener TLS.
The operator reads RKE2 JWKS keys from the API server and configures OpenBao JWT roles.
Only the unsigned intermediate CSR and signed certificate cross the offline root boundary.
Public CA bundles publish separately from private TLS Secrets.
Declared service Pods authenticate with custom-audience JWTs while Raft data and hashed audit records persist on LUKS-backed local volumes.

```mermaid
stateDiagram-v2
    [*] --> Active
    Active --> Publishing: Record pre-write KV intent before CAS commit
    Publishing --> Published: Commit candidate or reconcile interrupted write
    Active --> Published: Issue candidate certificate and retain previous material
    Published --> Adopted: Verify consumer uptake or real TLS handshake with new serial
    Published --> Held: Consumer readback fails or rollout interrupts
    Held --> Adopted: Resume readback after consumer reload
    Adopted --> Retired: Revoke old certificate serial or destroy old KV version
    Retired --> Active: Record active generation and verify old-material denial
```

Text alternative: KV secret rotation records `Publishing` before the remote CAS write and reconciles an interrupted commit into `Published`.
Certificate rotation moves directly from `Active` to `Published`, keeping old and new material valid during overlap.
It advances to `Adopted` only after consumer readback or a verified TLS handshake confirms the new material, otherwise waiting in `Held` without revoking active credentials.
From `Adopted`, it revokes or destroys the previous material in `Retired` and verifies denial before returning to `Active`.

## Security controls and verification

| Threat and boundary | Control | Required verification |
| --- | --- | --- |
| Bootstrap deadlock after power loss or expiry | Local LUKS PVs, manual Shamir unseal, and independent bootstrap listener CA | Sealed-start restart, expired and sealed listener TLS renewal, and unseal recovery tests |
| Untracked checkout code or shared host UID | Pre-import stdlib isolation, `verified-deploy.sh` pre-exec gate, and dedicated UID and GID `64320` | Untracked `json.py` rejection, verification of each release-gated command and its help, `BIGRAE_SOURCE_REVISION` refusal, and foreign UID preflight denial tests |
| Root token persistence or descendant revocation | In-memory bootstrap root, `revoke-self`, and JWT-minted `foundation-operator` access | Post-revocation root `403` denial and surviving operator and workload JWT tests |
| Complete unseal or offline-root capture | Three distinct `0700` share directories, external root signing, and value-free journal | Refusal of shared custody paths, root private-key input rejection, and file-mode checks |
| Stolen or forged workload JWT expands access | Local RKE2 JWKS PEM verification, dedicated audience, exact subject, and duty-scoped ACLs | Expired, wrong-issuer, wrong-audience, wrong-role, sibling-path, and policy-edit denial tests |
| Premature credential revocation breaks consumers | Three-phase publish, consumer readback or TLS handshake check, then retirement | Overlapping CA TLS handshakes, failed-adoption hold, interrupted resume, and CRL or KV-destroy denial tests |
| Secret exposure in process arguments or errors | Stdin JSON relay, `ProcessRunner` sensitivity, no token helper, and value-free errors | Sentinel checks across argv, env, ConfigMaps, audit logs, stderr, and tracebacks |
| Unaudited operations or disk exhaustion | Mandatory `file` audit before auth use, LUKS capacity checks, and bounded KV versions | Fail-closed audit-sink write failure test and low-capacity host refusal test |
| Pod privilege escalation or lateral traffic | Restricted `bigrae-openbao` namespace, default-deny policy, and post-revocation client ingress | Real `kube-apiserver` restricted admission, Conftest policy checks, and network rules |

## Policy and decision alignment

ADR-006 needs no amendment because every OpenBao Pod meets the `restricted` Pod Security Standard.
`scripts/bootstrap/onprem_policy.py` keeps its closed P02 system-duty inventory unchanged.
ADR-075 gains the P04 design and implementation record without activating `onprem` runtime capabilities.
`GEN-002` traces the real `kube-apiserver` restricted admission check and the pinned OpenBao live integration gate in `.github/workflows/_python-tests.yml`.
`shifter/shifter_platform/shared/cloud/sensitive_env.py` remains untouched until P10 and P11 reconcile runtime projections together; P04 projects workload tokens only as files.

## Operating limits

Physical administrators, kernel integrity, and offline share and root-CA custodians remain trusted.
Cold-start recovery requires manual LUKS unlock and two operator-supplied Shamir shares; unattended unseal is not provided.
JWT revocation before token expiry requires signing-key rotation or token-accessor revocation because `TokenReview` is intentionally absent.
Certificate revocation relies on CRL distribution and bounded leaf lifetimes; consumers must reload trust and CRLs in their owning deliveries.
Live OpenBao process tests and real API-server admission tests prove service and policy mechanics, not three-host physical qualification.
Only P18 opens the dedicated support profile after full hardware qualification.
