# Dedicated PostgreSQL reference

The `onprem-database` command installs P05 CloudNativePG PostgreSQL services on an admitted dedicated cluster.
It enforces three host-separated instances, retained `dedicated-ceph-block` data and WAL volumes, disabled superuser access, TLS 1.3, `scram-sha-256`, and six separated duty categories.

The backend retains empty runtime capabilities.
Only P18 opens the dedicated support profile after measured qualification.
The [operator guide](../../how-to/install-onprem-database.md) gives the installation steps.
The [architecture explanation](../../architecture/on-prem-database.md) gives the data flows, threats, and controls.

## Command

```shell
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-database \
  --inputs <input-directory> --release <release-directory> --state <state-directory> \
  --server-cert-ref <ref> --server-key-ref <ref> \
  --client-cert-ref <ref> --client-key-ref <ref> \
  --backup-credentials-ref <ref> [--workload-credentials-ref <ref>] \
  [--previous-release-digest <sha256:digest>]
```

All directory paths must resolve inside `BIGRAE_ONPREM_ROOT` without symbolic links.
Deployed operator and PostgreSQL images come only from the digest-verified `database-configuration.json` release artifact.
Failure output prints only sanitized reason categories and the last recorded journal stage.

## Custody and admission

| Custody path | Mode | Purpose |
| --- | --- | --- |
| `database-custody.json` | `0600` | Retains `installation_id`, `cluster_name`, certificate serials, `backup_bucket`, and contract digest without secrets. |

Two fail-closed `ValidatingAdmissionPolicy` objects govern `cnpg-system` and `bigrae-database`:

- `dedicated-database-operator-inputs` enforces `Deny` on `Cluster`, `ScheduledBackup`, and `Backup` objects.
  It requires 3 instances, `enableSuperuserAccess: false`, digest-pinned image, `dedicated-ceph-block` data and WAL storage, user-provided TLS secrets, declared `postgresql.synchronous.number`, and HTTPS backup targeting the declared bucket.
- `dedicated-database-system-pods` enforces `Deny` against `hostNetwork`, `hostPID`, `hostIPC`, `hostPath`, mutable images, and non-restricted containers.

Both namespaces carry `foundation-default-deny` and explicit DNS egress.
`bigrae-database` admits TCP `5432`, `8000`, and `9187` intra-cluster, TCP `5432` from `bigrae.io/db-client: "true"` namespaces, and TCP `8443` egress to `rook-ceph`.

## Identity database duties

The `keycloak_migrator` login acts as the owner role of the identity database.
The `keycloak_runtime` login can read and change rows, but it cannot change the schema.
The [Keycloak identity command](onprem-keycloak.md) uses these two duties.
A database run after an OpenBao run accepts the canonical binding of the same configuration.

## Operating limits

P05 does not activate runtime adapters, install Keycloak or OpenFGA, or deliver P17 off-cluster disaster recovery.
Live three-host failover, backup restoration, and effective-privilege execution remain unverified until executed on a running cluster.
