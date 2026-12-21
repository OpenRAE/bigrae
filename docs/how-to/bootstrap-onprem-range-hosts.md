# Bootstrap dedicated Proxmox range hosts

Use this guide to run the release-gated `onprem-range` bootstrap command for standalone Debian/Proxmox VE range hosts.
This procedure covers host admission, encrypted mirrored ZFS verification, privilege-separated API identities, approved image staging, and Simple-zone network-slot preallocation.

Only P18 opens qualified deployment support after live-host verification passes.

## Prerequisites

- A dedicated on-premises `bigrae.yaml` with `settings.range_hosts`, two distinct mirror disk serials per host, paired `range_transit_address` and `range_interface` bindings, and pinned `ssh_host_key_sha256` fingerprints.
- A signed release directory containing `onprem-release.json`, `onprem-release.sigstore.json`, `range-os.iso`, `proxmox-packages.tar.gz`, `range-host-configuration.json`, each `images/<image_id>.<format>`, and its matching `images/<image_id>.<format>.sigstore.json` provenance bundle.
- Private `BIGRAE_ONPREM_ROOT` directory containing the inputs, release, and state custody paths.
- Independent operator custody for `zfs_unlock_key_ref` outside OpenBao.
- An explicit Debian/Proxmox installation performed outside this command using the verified release media, pinned Proxmox packages, and LUKS-encrypted root and `/etc/pve` (`/var/lib/pve-cluster`) storage before running Ansible host configuration.

## Commands

Run the initial bootstrap with explicit destructive disk confirmation matching `deployment.name`:

```bash
export BIGRAE_ONPREM_ROOT=/secure/onprem
python3 scripts/bootstrap/deploy.py onprem-range \
  --inputs "$BIGRAE_ONPREM_ROOT/inputs" \
  --release "$BIGRAE_ONPREM_ROOT/release" \
  --state "$BIGRAE_ONPREM_ROOT/state" \
  --mode bootstrap \
  --confirm-disks "<deployment-name>"
```

Run a read-only admission and custody verification without modifying hosts:

```bash
python3 scripts/bootstrap/deploy.py onprem-range \
  --inputs "$BIGRAE_ONPREM_ROOT/inputs" \
  --release "$BIGRAE_ONPREM_ROOT/release" \
  --state "$BIGRAE_ONPREM_ROOT/state" \
  --mode verify
```

Import approved, provenance-verified guest images into the declared template storage:

```bash
python3 scripts/bootstrap/deploy.py onprem-range \
  --inputs "$BIGRAE_ONPREM_ROOT/inputs" \
  --release "$BIGRAE_ONPREM_ROOT/release" \
  --state "$BIGRAE_ONPREM_ROOT/state" \
  --mode import-images
```

When extending an existing P02, P03, or P04 foundation journal, pass `--previous-release-digest` so the lock preserves `installation_id` and completed platform contracts.

## Limits and verification

- The command does not qualify guest containment (P13), runtime lifecycle operations (P14), or participant access (P15).
- Verify live reboot/unlock, ZFS mirror health, API ACL denial probes, and persistent SDN baselines on real hardware before relying on a host.
- See the [range-host architecture](../architecture/on-prem-range-hosts.md) and [technical reference](../technical/dev/onprem-range-hosts.md) for contract and custody details.
