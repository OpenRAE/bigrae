# Install dedicated PostgreSQL services

This guide runs the P05 `onprem-database` command on an admitted dedicated cluster.
Complete P02 foundation, P03 storage, and P04 OpenBao before you run this step.

## Prerequisites

- The `bigrae.yaml` file includes `foundation`, `storage`, `openbao`, and `database` settings.
- The declared `backup_bucket` exists in `settings.storage.buckets`.
- The declared `server_pki_role` and `client_pki_role` exist in `settings.openbao.pki.roles`.
- Verified server and replication client certificates are stored behind confined `file:` references inside `BIGRAE_ONPREM_ROOT`.

## Run the command

```shell
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-database \
  --inputs <input-directory> \
  --release <release-directory> \
  --state <state-directory> \
  --server-cert-ref file:<server-cert-path> \
  --server-key-ref file:<server-key-path> \
  --client-cert-ref file:<client-cert-path> \
  --client-key-ref file:<client-key-path> \
  --backup-credentials-ref file:<backup-credentials-json-path> \
  [--previous-release-digest sha256:<previous-digest>]
```

## Verify the result

Confirm that `database-custody.json` exists with mode `0600` in `<state-directory>`.
Confirm that the journal reached stage `database-ready`.
Check that `dedicated-database-operator-inputs` and `dedicated-database-system-pods` are active in `Deny` mode.
Do not treat unit tests or rendered manifests as production qualification.
P18 owns physical qualification and support activation.
