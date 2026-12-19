# Install dedicated RabbitMQ and Redis services

This guide runs the P06 `onprem-messaging` command for an existing `onprem/dedicated` foundation.
It requires completed P02 foundation, P03 storage, and P04 OpenBao installations.

## Prerequisites

- The operator checkout matches `source_revision` in the signed `onprem-release.json`.
- `inputs/bigrae.yaml` declares `foundation`, `storage`, `openbao`, and `messaging` settings.
- `release/` contains `onprem-release.json`, `onprem-release.sigstore.json`, `rabbitmq-images.tar.zst`, `redis-images.tar.zst`, and `messaging-configuration.json`.
- `state/` holds the completed P02/P03/P04 journal, `storage-custody.json`, and `openbao-state.json`.

## Run the installation

Use the release-gated launcher so the checkout revision and untracked files are checked before execution:

```bash
scripts/bootstrap/verified-deploy.sh onprem-messaging \
  --inputs /secure/onprem/inputs \
  --release /secure/onprem/release \
  --state /secure/onprem/state \
  --storage-class dedicated-ceph-block
```

The command verifies the release digests, transitions the predecessor journal binding, creates one-time `0600` credentials if absent, and renders restricted Kubernetes manifests.
Reruns reuse existing winning credentials and never regenerate cookies or passwords.

## Limits

This command does not activate runtime adapters in `shifter_platform/` (P09, #3101), application chart projections (P11), or backup recovery (P17).
Only P18 opens the dedicated support profile after live hardware qualification.
