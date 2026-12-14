# ADR-045: Risk Register is removed and durable audit logging belongs to shared

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

The Risk Register product is removed completely. Its Django app, data model,
routes, templates, SPA workspace, navigation, permissions, token scopes,
settings, MCP tools, and feature documentation are not retained under aliases,
flags, compatibility endpoints, or a new API major. The cross-cutting audit
capability that other platform domains already use is rehomed to shared: shared
owns the durable model and table, writer, archive command, read-only admin,
health state, and staff-session-only read API. Upgrade migration preserves
existing audit rows while deleting the retired product tables; clean installs
create only the shared audit table.

## Rules

### ADR-045-R1

No Risk Register runtime surface remains. Code, configuration, schemas, scopes,
routes, navigation, templates, frontend modules, MCP registrations, and product
documentation must not expose or alias the removed feature.

### ADR-045-R2

The durable audit store, writer, archive command, health state, read-only admin,
and read API are owned by shared. Feature code emits through shared.audit and
must not depend on a retired-app compatibility facade.

### ADR-045-R3

The audit read API is list/retrieve only and requires a staff or superuser
Django session. API tokens have no audit-read scope, and denied reads are
audited.

### ADR-045-R4

Database upgrades rename the existing audit table in place and preserve all
audit rows; clean installs create the shared audit table directly. Retired
product tables are dropped and no compatibility views or aliases are created.

### ADR-045-R5

Every shared audit row belongs to one deployment-bound, versioned SHA-256 chain
allocated under a database-owned transactional head. New events pass the shared
bounded JSON and secret-minimization validator; opaque targets retain
entity_ref. PostgreSQL rejects committed evidence mutation, constrains head
advances to a matching append, and denies portal_runtime direct update/delete.
Deployment surfaces render a stable audit scope, and long-lived GCP workloads
use a database principal distinct from the schema owner exposed only to the
one-off migrator. Verification fails closed without repair. Export is
deterministic and cannot delete hot rows until an independently verified
write-once checkpoint exists.

## Enforcement

- agent-policy
- pre-commit
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1374`
- [Feature removal and audit rehome—issue 1374](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/risk-register-removal-preflight-1374.md)
- `docs/architecture/audit-system-architecture.md`
- [Audit tamper detection preflight (#327)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/audit-tamper-detection-preflight-327.md)
- `shifter/shifter_platform/shared/models.py`
- `shifter/shifter_platform/shared/audit`
- `shifter/shifter_platform/shared/audit_adapter.py`
- `shifter/shifter_platform/shared/management/commands/audit_verify.py`
- `shifter/shifter_platform/shared/api/audit.py`
- `shifter/shifter_platform/shared/migrations/0006_rehome_audit_log.py`
- `shifter/shifter_platform/shared/migrations/0020_audit_integrity_chain.py`
- `platform/terraform/gcp/modules/portal/cloud-sql/main.tf`
- `platform/terraform/gcp/modules/portal/iam/main.tf`
- `scripts/bootstrap/gcp_control_plane.py`
- `shifter/shifter_platform/openapi/v1.retirements.json`
- `shifter/shifter_platform/tests/shared/test_removed_feature_surface.py`
- `shifter/shifter_platform/tests/shared/test_audit_migration.py`
- `shifter/shifter_platform/tests/shared/test_audit_policy.py`
- `shifter/shifter_platform/tests/shared/test_audit_store.py`
- `shifter/shifter_platform/tests/shared/test_audit_integrity.py`
- `shifter/shifter_platform/tests/shared/test_audit_integrity_postgres.py`
