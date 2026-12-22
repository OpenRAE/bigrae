# Dedicated Ceph storage reference

The `onprem-storage` command installs P03 Rook/Ceph RBD block and RGW object storage on three dedicated platform hosts.
It configures LUKS-encrypted OSDs, three host-separated replicas, msgr2 on-wire encryption, HTTPS-only RGW, pool and bucket quotas, and scoped bucket credentials.
It installs no OpenBao service, application persistence adapter, or application chart.

The backend retains empty runtime capabilities.
Only P18 can open the dedicated support profile after measured qualification.
The [operator guide](../../how-to/install-onprem-storage.md) gives the installation procedure.
The [architecture explanation](../../architecture/on-prem-storage.md) gives the data flows, threats, and controls.

## Command

```shell
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-storage \
  --inputs <input-directory> --release <release-directory> \
  --state <state-directory> [--confirm-disks <deployment-name>]
```

| Argument | Contents |
| --- | --- |
| `--inputs` | `bigrae.yaml` and the private files named by its `file:` references. |
| `--release` | The signed release directory containing foundation probe and storage payloads. |
| `--state` | The private `0700` custody directory created by `onprem-bootstrap`. |
| `--confirm-disks` | Required when any reserved data disk is still raw; must equal `deployment.name`. |

All directory paths must resolve inside `BIGRAE_ONPREM_ROOT` without symbolic links.
Failure output prints only sanitized reason categories and the last recorded journal stage.

## Inputs and release files

`bigrae.yaml` requires `foundation` and `storage` settings plus `secrets.operator_ssh_key` and `secrets.recovery_material`.
`recovery_material` must resolve through `env:` or `file:` to at least 32 characters.
`rgw_hostname` must be a lowercase DNS name distinct from `deployment.domain`.
Each bucket `duty` must be a lowercase DNS-1123 label suffix of 1 to 32 characters without underscores or trailing hyphens.
The RGW leaf certificate must be a non-CA end-entity certificate (`BasicConstraints(ca=False)`) with server authentication `KeyUsage`, `ExtendedKeyUsage`, and key identifier extensions.
Its DNS SANs must include `rgw_hostname`, `rook-ceph-rgw-dedicated-store.rook-ceph.svc`, and `rook-ceph-rgw-dedicated-store.rook-ceph.svc.cluster.local`.

| Release file | Pin | Contents |
| --- | --- | --- |
| `onprem-release.json` | `release_manifest_digest` | Release manifest with `foundation` and `storage` blocks. |
| `onprem-release.sigstore.json` | `release_trust` | Sigstore bundle for the release manifest digest and `source_revision`. |
| `rook-ceph.tgz` | `storage.rook_chart` | Verified `rook-ceph` Helm chart archive matching `components.rook.version`. |
| `storage-images.tar.zst` | `storage.storage_images` | Digest-pinned containerd archive for Rook, Ceph, and RBD CSI sidecars. |
| `storage-configuration.json` | `storage.storage_configuration` | Per-duty image digests (`images`), `operator_values`, and signed `workload_templates`. |

`storage-configuration.json` enumerates only the ten reviewed duties in `STORAGE_DUTIES`.
Every container image reference must carry an immutable `@sha256:` digest.
The deployer forces `currentNamespaceOnly: true`, `disableDeviceHotplug: true`, `enableDiscoveryDaemon: false`, `monitoring.enabled: false`, and RBD-only CSI without snapshotters or sub-operators.

## Custody and admission

Adding `settings.storage` after `onprem-bootstrap` triggers an audited predecessor transition on `journal.json`.
The transition permits changing `secrets.recovery_material` from `prompt` to `file:` or `env:` while adding `settings.storage`.
It checks that all other non-storage configuration fields match the `ready` P02 journal and preserves `installation_id`.
Completed P02 contracts remain untouched under `contracts/`.

| Custody path | Mode | Purpose |
| --- | --- | --- |
| `storage-custody.json` | `0600` | Retains `installation_id`, Ceph `fsid`, per-host OSD/LUKS identities, contract digest, and `storage_ready` completion marker. |
| `storage-contracts/` | `0700` | Content-addressed canonical Pod specifications for `rook-ceph` duties. |
| `storage-recovery.enc` | `0600` | Scrypt (`n=32768, r=8, p=1`) and AES-256-GCM wrapped OSD dm-crypt keys bound to `installation_id` and `fsid`. |

Two fail-closed `ValidatingAdmissionPolicy` objects govern `rook-ceph` under ADR-006-R6:

- `dedicated-storage-operator-inputs` enforces `Deny` across `CREATE`, `UPDATE`, and `DELETE` on `CephCluster`, `CephBlockPool`, `CephObjectStore`, `CephObjectStoreUser` (`maxBuckets: 1`), and Rook `StorageClass` objects.
  It rejects `spec.cephConfig`, authorizes `DELETE` only for `system:masters`, and restricts `rook-ceph-system` to spec-immutable metadata finalizer updates.
  RBAC sanitization strips primary-resource `create` and `delete` verbs from `rook-ceph-global` and all other chart Roles and ClusterRoles.
- `dedicated-storage-system-pods` enforces `Deny` before Rook starts, admitting only contracts derived from the Rook chart and signed `workload_templates`.
- Only `csi-rbdplugin` may use `hostNetwork` and `hostPID`; only `rook-ceph-osd-prepare` and `rook-ceph-osd` may use `hostIPC`.

`rook-ceph` carries `foundation-default-deny` plus DNS, Ceph daemon, `bigrae.io/rgw-consumer: "true"`, and `CiliumNetworkPolicy` entity policies.
`allow-ceph-daemon-mesh` restricts Ceph daemon ingress to `rook-ceph` Pods and the three declared `/32` platform host addresses.
The Cilium policies scope `kube-apiserver` egress (excluding RGW) and host kernel RBD (`3300`, `6800` to `7568`) ingress.
Ceph daemons run on the Cilium WireGuard Pod network with Ceph msgr2 encryption (`ms_mode=secure`).

## Native checks and operating limits

Readiness runs these native checks before recording `ready`:

1. Three monitors in quorum and three `up` and `in` OSDs on distinct CRUSH host buckets.
2. `size: 3` and `min_size: 2` on `dedicated-rbd` and the RGW metadata, index, and data pools.
3. Pool byte quotas matching `block_pool_quota_gib` and `object_pool_quota_gib`, plus ordered `nearfull`, `backfillfull`, and `full` ratios.
4. Active LVM or raw `crypto_LUKS` and `crypt` mapper backing on each reserved disk, plus `storage-recovery.enc` round-trip decryption.
5. RGW HTTPS verification with `ca_bundle_ref`, wrong-CA TLS failure, and closed plaintext port 80.
6. Per-duty bucket versioning (`Enabled`), bucket quotas, anonymous denial, extra-bucket denial (`maxBuckets: 1`), and cross-bucket denial.
7. Positive and negative Pod/CR admission and unlabeled-namespace RGW NetworkPolicy denial probes.

Three platform hosts cannot restore three host-separated copies while one host remains down.
`StorageHealthObservation` sets `degraded_redundancy: true` whenever fewer than three hosts or OSDs are active or any placement group is degraded.
Normal reruns never wipe disks, delete pools, or remove finalizers.
Pre-P12 foundation bindings and authorized P12 range-transition storage-contract readability are preserved; see [Dedicated Proxmox range-host bootstrap](onprem-range-hosts.md).

See also [On-premises messaging services](onprem-messaging.md) for how P06 prepares and commits recoverable storage-contract binding transitions while preserving retained predecessor policy continuity.
