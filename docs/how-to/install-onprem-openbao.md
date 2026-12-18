# Install dedicated OpenBao and certificate services

Use this guide to install OpenBao Raft, Shamir recovery custody, JWT roles, and internal PKI on a P02 platform cluster.
This procedure is experimental and provides no qualified deployment support.
It does not activate the application or install runtime secret adapters.
The [technical reference](../technical/dev/onprem-openbao-services.md) defines every setting, release file, and check.

## Prerequisites

- A completed [P02 platform foundation](bootstrap-onprem-foundation.md) at stage `ready`, with its retained `--state` directory.
- Adequate LUKS-backed free space under `/var/lib` on all three platform hosts for OpenBao Raft data and audit logs.
- A public offline root CA bundle (`ca_bundle_ref`) without any private key.
- Three separate private directories with mode `0700` for initial Shamir unseal share custody.
- An approved release directory containing `onprem-release.json`, `onprem-release.sigstore.json`, `openbao-images.tar.zst`, and `openbao-configuration.json`.
- A clean checkout at the release `source_revision` verified through `scripts/bootstrap/verified-deploy.sh`, plus `uv`, OpenSSH, and the release Ansible version.
- Unused host UID `64320` and GID `64320` on all three platform hosts so the host role can reserve `bigrae-openbao` exclusively.

## Prepare inputs and share custody

1. Set `BIGRAE_ONPREM_ROOT` to the absolute operator directory (`0700`):

   ```shell
   export BIGRAE_ONPREM_ROOT=<operator-directory>
   ```

2. Create three separate share-custody directories inside `BIGRAE_ONPREM_ROOT` with mode `0700`.
   Keep them outside `--inputs`, `--release`, and `--state`.
3. Add the `settings.openbao` block to `bigrae.yaml` using the [technical reference](../technical/dev/onprem-openbao-services.md#settings).
4. Validate `bigrae.yaml`:

   ```shell
   uv run --project shifter/installation bigrae-config validate <input-directory>/bigrae.yaml
   ```

## Bootstrap OpenBao and revoke the root token

1. Run the bootstrap mode from the repository root.
   Include `--previous-release-digest` only when `release_manifest_digest` changed after P02:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-openbao \
     --inputs <input-directory> --release <release-directory> --state <state-directory> \
     --share-custody <share-dir-1> --share-custody <share-dir-2> --share-custody <share-dir-3>
   ```

2. Wait for the success message.
3. Move the three `openbao-unseal-share.json` files to separate offline custodians.
4. Retrieve `<state-directory>/openbao-intermediate.csr.pem` for offline root CA signing.

## Activate the signed PKI intermediate

1. Sign `openbao-intermediate.csr.pem` on the offline root CA system as a leaf-issuing CA (`CA:TRUE`, `pathlen:0`).
2. Copy only the public signed certificate chain into a `0600` file inside `BIGRAE_ONPREM_ROOT`.
   Never copy the offline root private key to the operator machine or cluster.
3. Activate PKI and publish the public internal CA ConfigMaps:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-openbao \
     --inputs <input-directory> --release <release-directory> --state <state-directory> \
     --mode activate-pki --signed-intermediate <signed-intermediate-pem>
   ```

## Recover from a sealed start or expired listener certificate

1. After a host reboot, unlock LUKS on each host and supply two Shamir share files to unseal OpenBao:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-openbao \
     --inputs <input-directory> --release <release-directory> --state <state-directory> \
     --mode unseal --unseal-share <share-file-1> --unseal-share <share-file-2>
   ```

2. Renew the OpenBao listener certificate.
   Pass two `--unseal-share` files on a live cluster to preserve quorum; omit them only when all members are already sealed:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-openbao \
     --inputs <input-directory> --release <release-directory> --state <state-directory> \
     --mode renew-listener-tls --unseal-share <share-file-1> --unseal-share <share-file-2>
   ```

## Rotate signing keys and stored secrets

1. After an RKE2 service-account signing-key change, supply two Shamir share files to refresh OpenBao's pinned JWKS public keys:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-openbao \
     --inputs <input-directory> --release <release-directory> --state <state-directory> \
     --mode refresh-jwt-keys --unseal-share <share-file-1> --unseal-share <share-file-2>
   ```

2. Write a private `0600` JSON object and rotate one declared KV version 2 duty secret with consumer Pod adoption verification:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-openbao \
     --inputs <input-directory> --release <release-directory> --state <state-directory> \
     --mode rotate-secret --secret-duty <duty> --secret-name <name> \
     --secret-value-file <secret-json-file> --consumer-pod-selector <label-selector>
   ```

## Interpret a failure

The command prints a value-free reason, prints the last recorded journal stage, and exits `1`.
Do not delete `--state`, overwrite share files, or erase `/var/lib/bigrae/openbao` to force progress.

| Failure subject | Operator action |
| --- | --- |
| Share custody or initialized server | Stop. Reconcile retained Shamir shares before attempting recovery. |
| Journal binding or contract custody | Verify `bigrae.yaml` matches the P02 inventory and pass `--previous-release-digest` if the release changed. |
| Storage capacity or ownership | Free encrypted `/var/lib` space or inspect `/etc/bigrae/openbao-storage-owner.json`. |
| Held rotation | Fix consumer reload first. The previous certificate or KV version remains active while held. |
