# Bootstrap a dedicated platform foundation

Use this guide to install the RKE2 platform foundation on three dedicated platform hosts.
The foundation is experimental and has no qualified support.
It does not install the application or its stateful services.
The [technical reference](../technical/dev/onprem-platform-foundation.md) defines every input and check.

## Prerequisites

- Three hosts that meet the [host prerequisites](../technical/dev/onprem-platform-foundation.md#host-prerequisites).
- Ubuntu installed with LUKS encryption before this procedure. The command does not encrypt a disk.
- A raw, unused data disk on each host. Keep it for the later storage installation.
- An approved foundation release directory with a valid signature.
- A source checkout at the release `source_revision`, without local changes.
- `uv`, OpenSSH, and the release Ansible version on the operator machine.
- Network access from the operator machine to the management addresses.

## Prepare the inputs

1. Create an operator directory for the bootstrap with mode `0700`.
   Put the input, release, and state directories in it.
2. Set `BIGRAE_ONPREM_ROOT` to the absolute path of the operator directory:

   ```shell
   export BIGRAE_ONPREM_ROOT=<operator-directory>
   ```

3. Create a private input directory with mode `0700`.
4. Write `bigrae.yaml` in the input directory. Use the [contract reference](../technical/dev/onprem-installation-contract.md).
5. Add the `foundation` record and the `platform_address` and `platform_interface` of each platform host.
6. Put the SSH private key in the input directory with mode `0600`.
7. Set `secrets.operator_ssh_key` to `file:<relative-key-path>`.
8. Validate the file:

   ```shell
   uv run --project shifter/installation bigrae-config validate <input-directory>/bigrae.yaml
   ```

9. Create an empty state directory with mode `0700` on storage that only you can read.

## Run the bootstrap

1. Run the command from the repository root:

   ```shell
   uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-bootstrap \
     --inputs <input-directory> --release <release-directory> --state <state-directory>
   ```

2. Wait for the success message.
3. Copy the state directory to independent private recovery storage.

## Run the bootstrap again

Run the same command with the same inputs and state directory.
The command checks the installed state against the retained state.
After [dedicated Ceph storage](install-onprem-storage.md) is installed, reruns verify the retained encrypted OSD disk custody.
It does not replace the cluster or its token.
A changed `bigrae.yaml` or release causes a refusal.

## Interpret a failure

The command prints a reason and exits `1`.
When the state directory has a journal, the command also prints the last recorded stage.
Readiness stays closed.
Do not delete the state directory.
Do not wipe a disk or remove RKE2 to make the command continue.

| Message subject | Action |
| --- | --- |
| Lock or custody | Make sure that no other bootstrap runs. Make sure that the state directory belongs to you, with mode `0700`. |
| Release or signature | Get the approved release again. Do not change the manifest digest. |
| SSH identity | Compare the host key fingerprint with `ssh_host_key_sha256`. |
| Host identity, disk, or encryption | Correct the host or the inventory. The command does not change disks. |
| Ownership or retained cluster | Stop. Make a separate recovery decision. |
| Admission or network policy | Keep the cluster closed and examine the cluster events. |
