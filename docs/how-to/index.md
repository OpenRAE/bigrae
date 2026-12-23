# How-to guides

Use these guides when you know the task you need to complete.
For a learning exercise, use [Launch your first range](../getting-started/quickstart.md).

## Getting started

Use [feature guides](../features/index.md) for range, terminal, account, and event tasks.
Use the [scenario catalog](../scenarios/index.md) to select installed content or upload an approved pack.

## Advanced setups

- [Admit pack experiments](admit-pack-experiments.md): retain approved scientific inputs without dispatch.
- [Run experiment batches](run-experiment-batches.md): run admitted trials on disposable workers.
- [Manage the RAES image registry](manage-raes-image-registry.md): register, list, or disable provider image mappings.
- [Retain trial archives](retain-trial-archives.md): collect and retrieve original evidence in approved custody.

These tasks require the stated administrator authority and an operator-prepared environment.
Their management commands do not create a supported installation path from a normal user's computer.

## Deployment and recovery

Operators own these procedures:

- [Install on Google Cloud](../getting-started/install-gcp.md).
- [Validate a dedicated installation contract](validate-onprem-contract.md): local checks without deployment support.
- [Bootstrap a dedicated platform foundation](bootstrap-onprem-foundation.md): experimental RKE2 foundation on three hosts.
- [Install dedicated Ceph storage](install-onprem-storage.md): experimental Rook/Ceph block and RGW object storage.
- [Install dedicated OpenBao and certificate services](install-onprem-openbao.md): experimental Raft, Shamir custody, JWT roles, and internal PKI.
- [Install dedicated PostgreSQL services](install-onprem-database.md): experimental CloudNativePG cluster and separated database duties.
- [Install dedicated RabbitMQ and Redis services](install-onprem-messaging.md): experimental quorum queues and authenticated TLS Redis.
- [Install dedicated Keycloak identity](install-onprem-keycloak.md): experimental native login, service clients, first administrator, and client rotation.
- [Bootstrap dedicated Proxmox range hosts](bootstrap-onprem-range-hosts.md): experimental host admission, encrypted ZFS mirrors, scoped API identities, and Simple-zone slots.
- [Register GCP range projects](register-gcp-range-projects.md).
- [Set up an NGFW demo](ngfw-demo.md).
- [BigRAE rename cutover](bigrae-rename-cutover.md).
- [Operations runbooks](../runbooks/index.md).

A migration or backend source page is not proof of current published-release support.

## Troubleshooting

Use [user troubleshooting](troubleshooting.md) for account, range, upload, and terminal failures.
Use the operator runbooks for infrastructure or provider recovery.

## Disposable workers

[Qualify disposable VM workers](disposable-workers.md) describes operator qualification and exact-worker recovery.

## Reference and explanation

Find exact contracts in the [technical reference](../technical/shifter_platform/index.md).
Read [key concepts](../getting-started/concepts.md) for the relationships between platform objects.
