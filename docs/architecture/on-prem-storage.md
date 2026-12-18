# Dedicated Ceph storage

This explanation defines the P03 storage service for [issue #3095](https://github.com/OpenRAE/bigrae/issues/3095).
It applies the [accepted design](on-prem-deployment-design-3083.md), [ADR-075](../adr/075-dedicated-on-premises-deployment.md), and the [storage preflight](on-prem-storage-preflight-3095.md).
It builds on the [platform foundation](on-prem-platform-foundation.md).
P18 remains the qualification boundary.

## Components and authority

The installation loader owns typed storage intent in `settings.storage`.
The release manifest owns the Rook chart archive, the storage image archive, and the reviewed storage workload configuration.
The existing deployer runs `onprem-storage` against the three admitted platform hosts.
Rook owns Ceph daemon reconciliation, and Ceph CSI owns RBD block provisioning and node attachment.
No second installer, lifecycle controller, or application persistence adapter is added in P03.

Each platform host supplies one reserved raw data disk, identified by its serial number and physical ancestry.
Initial preparation requires explicit operator disk confirmation for the named deployment.
Rook formats each reserved disk as an LVM-backed LUKS2 BlueStore OSD (`encryptedDevice: "true"`).
The deployer records the Ceph cluster FSID, OSD UUIDs, and LUKS UUIDs in private operator custody.
It also exports the OSD encryption keys from the monitor store into an AES-256-GCM recovery file.
Foundation and storage reruns verify this retained disk ownership and allow `/var/lib/kubelet` kernel RBD mounts.

Adding `settings.storage` to a completed P02 configuration uses an explicit predecessor journal transition.
The transition allows changing `secrets.recovery_material` from `prompt` to `file:` or `env:` while adding `settings.storage`.
It verifies that every other non-storage configuration field and retained P02 contract is unchanged.
It preserves the installation identifier, monotonic journal generation, and foundation contracts.
Completed P02 contracts remain untouched; storage contracts use a separate content-addressed custody record.

Ceph monitors, managers, OSDs, and RADOS Gateways run on the WireGuard-encrypted Cilium Pod network.
Ceph messenger v2 on-wire encryption (`requireMsgr2: true`) is also enabled across daemons and kernel RBD clients.
The RBD pool and all RGW metadata and data pools require three host-separated replicas (`size: 3`, `min_size: 2`).
StorageClasses and `CephObjectStore` retain pools, volumes, and buckets on resource deletion.
Unused CephFS, NFS, device discovery, dashboard exposure, toolbox Pods, and secondary CSI operators stay disabled.

## Trust and data flows

```mermaid
flowchart LR
    Operator[Authorized operator]
    Release[Signed release artifacts]
    subgraph Local[Operator custody boundary]
        Deployer[Installation loader and storage deployer]
        Journal[(Locked journal and storage custody)]
        Recovery[(Encrypted OSD key recovery envelope)]
    end
    subgraph Cluster[Trusted platform cluster boundary]
        InputPolicy[CR and StorageClass admission policy]
        PodPolicy[Exact storage Pod admission policy]
        Rook[Rook operator and RBD CSI]
        Ceph[(Three host-separated encrypted OSDs and MONs)]
        RGW[HTTPS RADOS Gateway]
        Secrets[(TLS and per-bucket credential Secrets)]
    end
    Operator -->|Validated settings, TLS material, and disk confirmation| Deployer
    Release -->|Verified chart, images, and workload configuration| Deployer
    Deployer -->|Predecessor check, FSID, and contract digests| Journal
    Deployer -->|Scrypt and AES-256-GCM wrapped LUKS keys| Recovery
    Deployer -->|Constrained Ceph CRs and Retain StorageClasses| InputPolicy
    InputPolicy -->|Admitted storage intent| Rook
    Rook -->|Release-bound controller Pods| PodPolicy
    PodPolicy -->|Admitted daemons and preparation Jobs| Ceph
    Deployer -->|Verified CA bundle and server TLS Secret| Secrets
    Secrets -->|Mounted TLS chain and scoped user keys| RGW
    RGW -->|Three-replica versioned objects and quotas| Ceph
```

The diagram separates operator custody, recovery custody, Kubernetes admission, and Ceph daemon execution.
P03 precedes P04 OpenBao, so bootstrap TLS certificates and recovery custody do not depend on OpenBao.
Application workloads and participant guests receive no storage administration or Ceph master credentials.
P08 owns the application and provisioner RGW adapters.

## Security controls and failure behavior

| Threat or boundary | Control | Required evidence |
| --- | --- | --- |
| Wrong, boot, or foreign disk formatted | Serial, ancestry, non-boot, signature, explicit disk confirmation, and retained LUKS/FSID checks | Refusal tests before host effects and rerun preservation tests |
| Journal or contract replacement | Verified foundation-predecessor transition and separate content-addressed storage contract custody | Drift, foreign-binding, and relearning refusal tests |
| Privileged storage workload escape | Scoped ADR-006-R6 policy in `rook-ceph` checking controller caller and canonical Pod specifications | Real API-server positive and tampered Pod denial tests |
| Malicious CR or StorageClass mutation | Fail-closed CEL policy enforcing pinned image, explicit disks, encryption, three replicas, HTTPS, and Retain | Real API-server CR and StorageClass mutation denial tests |
| Plaintext storage or RGW traffic | Cilium WireGuard, Ceph msgr2 encryption (`ms_mode=secure`), HTTPS-only RGW, and verified CA/SAN chains | Wrong-CA failure, plaintext port refusal, and positive HTTPS readback |
| Cross-bucket or anonymous object access | Distinct RGW user per bucket duty, `maxBuckets: 1`, private bucket ACLs, and versioning | Anonymous denial, cross-bucket denial, and versioned own-bucket readback |
| Cluster or MON loss strands encrypted disks | Independent `storage-recovery.enc` envelope encrypted with `secrets.recovery_material` | Key envelope decryption and OSD LUKS mapping verification |
| Undeclared cluster network access | `rook-ceph` default-deny NetworkPolicy plus Cilium entity rules for `kube-apiserver` and host kernel RBD | Positive consumer access and denied unlabeled Pod probes |
| Disk or quota exhaustion corrupts data | Ordered `nearfull`, `backfillfull`, and `full` ratios plus pool and bucket quotas | Write refusal at limit, intact existing data, and recovery after cleanup |
| Single platform host outage | Three MONs, two MGRs, two RGWs, and three host-separated OSD replicas with `min_size: 2` | Live RBD and RGW read/write across one-host loss and recovery |

Readiness remains closed until OSD encryption, three-host CRUSH placement, pool quotas, RGW TLS, scoped bucket checks, and admission probes pass.
Replication is not backup; P17 owns off-cluster encrypted recovery checkpoints.
Bucket credentials are infrastructure transport secrets, not application authorization principals.

## Policy and ADR scope

ADR-006-R6 extends system-workload admission to `rook-ceph` without changing P02's `kube-system` and `bigrae-system` policy.
Only `csi-rbdplugin` uses `hostNetwork` and `hostPID`, and only OSD preparation and daemon Pods use `hostIPC`.
`dedicated-storage-operator-inputs` enforces `Deny` across `CREATE`, `UPDATE`, and `DELETE` on `CephCluster`, `CephBlockPool`, `CephObjectStore`, `CephObjectStoreUser`, and Rook `StorageClass` objects.
It authorizes `DELETE` only for `system:masters` and limits `rook-ceph-system` to specification-immutable `UPDATE` calls (`spec` equal to `oldObject.spec`).
RBAC sanitization also strips primary-resource `create` and `delete` verbs from `rook-ceph-global` and all other chart Roles and ClusterRoles.

`dedicated-storage-system-pods` enforces `Deny` through server-side apply before the Rook operator starts.
Every phased policy publication records its content-addressed contract digest so resumed runs verify retained predecessors and reject unrecorded live drift.

Every storage Pod contract comes from the verified Rook chart and signed `workload_templates` in `storage-configuration.json`.
The deployer never uses `Audit` mode and never promotes live cluster Pod specifications into custody.
It admits `rook-ceph` Pods only for expected Kubernetes controller callers and retained canonical Pod specifications.
It also permits metadata-only garbage-collector finalizer updates without Pod specification changes.
`GEN-002` anchors these executable admission gates and their real API-server tests.
Application, jobs, plugin, and acquisition namespaces remain `restricted` with default-deny NetworkPolicies.

## Operating limits

Three platform hosts cannot restore three host-separated replicas while one host is down.
A single-host outage leaves affected placement groups active and degraded with two copies until the host returns or is replaced.
The health observation reports degraded redundancy explicitly and does not claim full three-copy protection during host absence.

Pool quotas, bucket quotas, and OSD full ratios protect cluster stability; they are not atomic application upload reservations.
Cold host restarts require host LUKS unlock before RKE2 and Ceph OSDs can start.
Normal reruns and failed installations never trigger disk cleanup, pool deletion, or finalizer removal.
Local virtual-machine and API-server evidence proves functional behavior only; P18 owns physical hardware qualification.

## Service-backed verification

The opt-in test `scripts/bootstrap/tests/test_onprem_storage_live_acceptance.py` keeps destructive fault checks separate from routine installation.
Functional verification ran on three LUKS2-encrypted Ubuntu 24.04 KVM hosts running RKE2, Cilium WireGuard, Rook 1.16.4, and Ceph 19.2.2:

- Both `dedicated-storage-system-pods` and `dedicated-storage-operator-inputs` enforced `Deny` from virgin startup before `rook-ceph-operator` started (`585.8s` initial install) and across idempotent storage (`234.3s`) and foundation (`287.1s`) reruns.
- Three host-separated MONs and three LVM-backed LUKS2 OSDs reached `HEALTH_OK` with `size: 3` and `min_size: 2`.
- Offline `storage-recovery.enc` decrypted all three OSD dm-crypt keys after transitioning `secrets.recovery_material` from `prompt` to `file:`.
- RGW served HTTPS on port `8443`, rejected untrusted CAs, kept port `80` closed, and enforced `403` on anonymous and cross-bucket requests. `rook-ceph` NetworkPolicies also blocked non-storage Pod connections to monitor port `3300`.
- Abrupt one-host power-off (`virsh destroy`) set `degraded_redundancy: true` (`2/3` quorum and OSDs) while RGW writes and RBD remount succeeded.
- Host power-on restored `HEALTH_OK` (`3/3` quorum and OSDs) with intact pre-outage and during-outage RBD and versioned RGW data.
- Bucket quota exhaustion (`403 QuotaExceeded`) and Ceph `OSD_FULL` refused new RGW `PUT` requests and blocked direct RBD writes (`WRITE_BLOCKED_BY_OSD_FULL`). Existing reads remained intact, and the cluster returned to `HEALTH_OK` after ratio restoration and cleanup.

These KVM tests stubbed P16 release signature verification and used an unattended test LUKS root keyfile.
Physical hardware, switch topology, and production performance remain closed until P18 qualification.
