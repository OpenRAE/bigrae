# Install dedicated Ceph storage

Use this guide to install Rook/Ceph block and RADOS Gateway object storage on an existing dedicated platform foundation.
The storage service is experimental and has no qualified support.
It does not install OpenBao, databases, identity services, or the application.
The [technical reference](../technical/dev/onprem-storage.md) defines every input, check, and custody file.

## Prerequisites

- Three platform hosts bootstrapped with the [platform foundation guide](bootstrap-onprem-foundation.md).
- One raw, unused reserved data disk on each platform host matching `data_disk_serial`.
- An approved storage release directory with a valid signature and complete storage payloads.
- A source checkout at the release `source_revision`, without local changes.
- `uv`, OpenSSH, and `helm` on the operator machine.
- An installation CA bundle and a server TLS certificate and private key for the RGW endpoint.
- Offline recovery secret material of at least 32 characters for OSD encryption key wrapping.

## Prepare the inputs

1. Use the same `0700` operator root directory from the foundation bootstrap:

   ```shell
   export BIGRAE_ONPREM_ROOT=<operator-directory>
   ```

2. Put the CA bundle, RGW certificate chain, RGW private key, and recovery key in the input directory with mode `0600`.
3. Include both `settings.storage.rgw_hostname` and `rook-ceph-rgw-dedicated-store.rook-ceph.svc` (plus `.cluster.local`) in the RGW certificate DNS SANs.
4. Add `settings.storage` to `bigrae.yaml` and change `secrets.recovery_material` from `prompt` to a `file:` or `env:` reference.
   Keep all other foundation settings in `bigrae.yaml` unchanged so the predecessor journal check passes.
5. Validate `bigrae.yaml`:

   ```shell
   uv run --project shifter/installation bigrae-config validate <input-directory>/bigrae.yaml
   ```

## Run the storage installation

1. Run the command with `--confirm-disks` set to `deployment.name` for initial disk preparation:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-storage \
     --inputs <input-directory> --release <release-directory> \
     --state <state-directory> --confirm-disks <deployment-name>
   ```

2. Wait for the success message.
3. Copy the updated state directory, including `storage-custody.json` and `storage-recovery.enc`, to separate private recovery storage.
4. Keep the `secrets.recovery_material` secret in separate custodian custody from the state directory.

## Run the command again

Run `onprem-storage` without `--confirm-disks` when all three reserved disks are already recorded in `storage-custody.json`.
If an initial run stops after confirming disks, rerun with `--confirm-disks <deployment-name>` to finish recording remaining hosts.
The command verifies retained LUKS UUIDs, the Ceph FSID, workload contracts, replication, TLS, and bucket quotas.
It never wipes an owned or foreign disk and never relearns changed workload contracts.
Foundation reruns with `onprem-bootstrap` also accept the retained encrypted OSD disks.

## Interpret a failure

The command prints a value-free reason and the last recorded stage, then exits `1`.
Readiness stays closed.
Do not delete `state`, wipe a disk, or remove Kubernetes finalizers to force convergence.

| Message subject | Action |
| --- | --- |
| Disk confirmation or disk mismatch | Verify `data_disk_serial`, retained `storage-custody.json`, and `--confirm-disks`. |
| Predecessor journal or contract drift | Do not edit non-storage inputs or live cluster workloads; make a separate recovery decision. |
| RGW TLS or CA bundle | Check certificate validity, key match, CA signature, and required external and internal DNS SANs. |
| Replication, quorum, or degraded state | Restore all three platform hosts before expecting three-copy redundancy or readiness. |
| Bucket quota or admission probe | Inspect `rook-ceph` events while keeping admission and default-deny policies active. |
