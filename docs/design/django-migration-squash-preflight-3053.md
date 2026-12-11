# Django migration squash boundaries

This explanation covers [issue #3053](https://github.com/OpenRAE/bigrae/issues/3053).
The source baseline is `57e0cf6c99a477160100f72dfcc373bb9b6a8d27`.
It records design constraints before implementation, not a delivery plan or tenant qualification.

Use Django's `squashmigrations` and `replaces` within the existing application migration packages.
Keep the original migrations during the compatibility release.
Preserve both Django model state and the database's operational contract.
No new schema framework, migration runner, configuration switch, or exception hierarchy is needed.

## Compatibility boundary and missing evidence

The issue requires maintainer confirmation of every live tenant's applied migrations before eliding data operations.
That evidence was not available during this review.
A source branch head, recent release, or successful deployment does not establish a tenant's complete applied migration set.
Record the confirmed per-app migration state and supported restore/upgrade floor before choosing operations to omit.
Keep tenant identifiers and database evidence in the approved private operating record.

Distinguish three supported paths:

| Starting state | Required behavior |
| --- | --- |
| Empty database | Django selects the replacements and creates the current schema, required reference data, SQL routines, triggers, and privileges. |
| All migrations in a replacement already applied | Django recognizes the replacement without executing its operations. Only migration-recorder bookkeeping is expected from the squash itself. |
| Partially applied replaced history | Django falls back to retained original migrations, completes their conversions and safety checks, then records replacement completion. |

Django 6.0.8 is pinned in the platform lockfile and installed in this worktree.
Its migration loader selects a replacement only when all or none of its replaced migrations are applied.
Its executor records completed replacements, including when no application migration operations remain.
Keep those standard semantics; do not edit `django_migrations`, use `--fake`, or bypass consistency checks to force acceptance.
The historical audit-rehome migration's recorder cleanup is not a general precedent for editing migration history.

Older backups and offline tenants need an explicit support decision.
Keeping original files does not alone prove that a new graph supports every historical state.
Original-file deletion and conversion of replacements into ordinary migrations belong to a later release after confirmed adoption.
That cleanup also needs dependency, callable-import, requirement-traceability, and ADR-evidence updates.

## Whole-graph boundaries

The actual first-party graph has 456 migration files, rather than the issue's older count of 450.
`MigrationLoader(None)` loads it successfully, with one leaf per first-party app and no existing replacements.
The baseline leaves are:

| App | Files | Leaf |
| --- | ---: | --- |
| `engine` | 138 | `0130_merge_20261210_1850` |
| `ctf` | 100 | `0094_ctfevent_submission_history_visible` |
| `cms` | 86 | `0082_experiment_snapshot` |
| `mission_control` | 46 | `0047_remote_authority_guards` |
| `shared` | 35 | `0034_delete_raesparticipantruntimerecord` |
| `workspaces` | 28 | `0027_invitation_removal_fence` |
| `management` | 23 | `0023_retire_model_access_scopes` |

Use graph ancestry and full migration names, including merge branches, rather than numeric filename intervals.
Several apps have two migrations with the same numeric prefix.
Preserve external `auth`, `contenttypes`, session, and Knox dependencies and the swappable user-model dependency.
Third-party migrations remain owned by their packages.

There is no simple app ordering for whole-history squashes.
For example, `engine.0001_initial` depends on `mission_control.0034_cleanup_moved_models`.
Later, `mission_control.0035_move_models_to_engine` depends on `engine.0001_initial`.
Collapsing both complete histories would turn that valid ordering into a cycle.
CMS, CTF, management, shared, and workspaces also have dependencies in both directions across their histories.

Choose replacement ranges at graph boundaries; allow multiple short sections or the issue's documented history-retention exception.
Do not remove a dependency merely to make the loader accept a cycle.

Ordering also includes `run_before`, not only `dependencies`.
CMS `0039_backfill_workspace_bindings` must check ownership divergence before Engine `0041` writes bindings.
Preserve that ordering on original and replacement paths, including after eventual original-file cleanup.
Preserve transaction boundaries when consolidating operations; longer transactions can hold locks beyond the original migration boundary.

`SeparateDatabaseAndState` encodes real table ownership transfers:

- `engine.0001` adopts `mission_control_range`; it does not create that table.
- `management.0001` adopts the profile and activity tables created by Mission Control.
- CMS migrations move and later retire the legacy NGFW table.
- `shared.0006_rehome_audit_log` creates or adopts the audit table outside its state-only `CreateModel` operation.

Removing a state-only operation or an apparently obsolete source model can remove the only physical table creator.
Conversely, replacing an adoption with ordinary `CreateModel` can create a table twice.
Preserve physical table, column, index, constraint, sequence, and foreign-key identities independently of Python app ownership.
Keep content-type and permission relationships intact on upgrades.

## Classify effects, not operation names

`RunPython` is also used for DDL, role creation, and required initialization.
`RunSQL` and nested database operations need the same review.
The following incumbents identify effects that a clean installation must retain:

| Concern | Canonical sources and obligations |
| --- | --- |
| Reference data | CMS `0005`, `0016`, `0018`, and `0030`; management `0002` and `0004`. Preserve current operating-system, catalog-type, credential-type, and group values. Historical dotted schema names may require later slug conversion even without pre-existing tenant rows. |
| Physical schema adoption | Engine `0001` and `0003`; management `0001`; Mission Control `0032` and `0035`; CMS `0008`, `0015`, and `0017`; shared `0006`. Review state operations and database operations separately. |
| Database role lifecycle | Mission Control `0006`, `0011`, `0041` and later grant/revocation migrations. Preserve role creation, memberships, default privileges, and the final narrow effective grants, not an earlier broader grant set. |
| Subnet coordination | Engine `0046`, `0064`, `0072`, `0083`, and `0084`. Preserve final routine bodies, signatures, SQLSTATEs, operation-generation checks, and repaired ordering of grants after role creation. |
| Audit integrity | Shared `0006`, `0020`, and `0029`. Preserve the audit table, chain head, append-only/head guards, sequence grants, deployment scope, and current append profile. Do not recalculate existing evidence or downgrade the profile. |
| Principal and credential immutability | Management `0016`, `0018`, `0020`, and `0021`; shared `0028`; Mission Control `0047`. Preserve provider, service admission, session, credential, and remote-authority guards, including SQLite guard replacement around column changes. |
| Runtime and artifact custody | Engine guard migrations from `0092` through `0124`; CMS `0060`, `0064`, `0073`, and `0076`. Preserve launch, preparation, plugin, VPN, inventory, cancellation, device, worker, project, upload, named-file, and experiment controls. |
| CTF workflow fences | CTF `0061`, `0075`, and `0076`. Preserve retired-writer fencing and immutable launch/authority intent. A legacy-transition precondition and installation of its permanent trigger are separate effects. |
| Secret conversions | CMS `0028`, `0029`, `0065`; Mission Control `0045`; Engine `0114`. Omission requires confirmed upgrade coverage. Retained old-history paths still need their encryption support and keys. |

These are source anchors, not an exhaustive permission to discard unlisted operations.
Review every operation in each selected replacement range against its final effects and historical prerequisites.
An empty-table conversion can disappear from the new-install path only if it supplies no required defaults, seeds, guards, or physical schema effects.
The old-history path must still perform needed conversions and fail on unsettled or ambiguous legacy state.
Do not mark all `RunPython` operations `elidable=True` or alter applied originals to simplify the optimizer.
Do not move historical conversions into startup hooks, `AppConfig.ready`, model saves, or deployment shell scripts.

## Cross-cutting layers

Paths in this section are relative to `shifter/shifter_platform/` unless stated otherwise.

| Layer | Reuse and required outcome |
| --- | --- |
| Migration parsing and state | Django `MigrationLoader`, `MigrationExecutor`, `MigrationWriter`, and `MigrationOptimizer` remain authoritative. Generated callable-porting warnings need resolution. The final state must match current models without generating compensating model changes. |
| Historical ORM and boundaries | Use the historical `apps.get_model` registry and the schema editor's database alias for migration work. Preserve serialized fields, defaults, managers, and callable import paths. Do not import current domain models or services into frozen conversions. `.importlinter` and `scripts/check_layer_imports` still apply; Engine's module-level import rule includes migrations. |
| Authorization and SQL policy | Preserve database checks and triggers even where service validation already checks the same rule. Test denial through bulk/raw writes and effective runtime privileges. Subnet `SECURITY DEFINER` routines retain their owner, fixed search path, qualified objects, bound/quoted SQL, and revocation of `PUBLIC` execution. |
| Deployment identity and duties | The repository-root `shifter/installation/gcp_migrations.py::render_migration_job` and `scripts/bootstrap/gcp_control_plane.py::run_gcp_database_migrations` own the one-off GCP migrator. Preserve owner/runtime separation, the digest-selected image, Job deadlines, private egress, and migration-before-rollout ordering. |
| Duty reconciliation | `shared/gcp_native_identity/database_duties.py` and `shared/aws_database_duties.py` own provider login reconciliation. Keep `reconcile_gcp_database_duties` and the AWS counterpart; do not duplicate them in a squash or treat GCP-only success as AWS compatibility. Test roles and privileges before and after the normal reconciliation boundary. |
| Config and environment shapes | Keep `config/_database_settings.py`, `config/_runtime_env.py`, `config/_env_manifest.py`, and `config/env-manifest.json` authoritative. Installation `settings_gcp.py`, `runtime_inventory_gcp.py`, and the bootstrap renderer keep existing closed shapes and required secret references. No new environment binding is needed. |
| Authentication transport | GCP's migration owner uses the existing password-secret hydration and optional local Cloud SQL proxy. The runtime's `cloud-sql-proxy` selector instead requires loopback, a normalized GSA user, no password, and skipped migrations. AWS runtime IAM/TLS selection also remains distinct from the migration owner. Do not switch duty or settings mode to make tests pass. |
| Secret and audit bindings | `entrypoint.sh` hydrates the database bundle's `host`, `port`, `dbname`, `username`, and `password`, plus the application encryption key. `shared.field_encryption` owns Fernet and `enc:v1:` semantics. Its fields serialize as plain Django fields, so historical ORM writes do not automatically prove encryption. `shared.deployment.resolve_audit_deployment_scope` keeps stable scope validation. |
| Host and process exposure | Preserve secret references in workload configuration and in-process hydration. Never put passwords, tokens, encryption keys, connection URLs, or tenant rows in process arguments, shell tracing, generated migration literals, or public evidence. Keep database restores in an approved isolated environment. |
| Failures and observability | Use Django's migration exceptions and existing authored precondition failures. Preserve meaningful SQLSTATE mappings such as `shared.subnet_coordination`. Use `shared.log_sanitize` and `config/_posture.py` for bounded non-secret context; string sanitization alone does not remove secrets. Keep raw SQL errors and row values out of product status and the `shared.api.errors` envelope. |

The duty commands validate PostgreSQL, the selected provider, and owner authentication before reconciliation.
Reuse `shared.gcp_native_identity.validate_native_identity` and `shared.aws_database_duties.parse_iam_users` for their existing closed workload/login maps.
Preserve their sanitized `CommandError` handling instead of exposing driver exceptions.
The migration Job's `SHIFTER_IDENTITY_MAINTENANCE` setting bypasses final runtime-readiness checking only; it does not authorize another database duty.

Migration failures are deployment failures, not new HTTP response types.
No controller, DTO, API schema, repository abstraction, or service exception family is required.
The normal deployment also reconciles duties and seeds artifacts; isolate those existing effects from the claim that squash recognition changes no application data.
RB015 remains the operating procedure, including one migrator and no migration execution from web or worker pods.
Applied migration state does not establish activation of the identity or communication cutovers.
Preserve their durable state and explicit recovery services; a squash must not activate them or infer successful completion.

## Verification obligations

Use existing `MigrationExecutor` patterns in `tests/workspaces/test_backfill_migration_schema.py` and `tests/shared/test_audit_integrity_migration.py`.
Their historical registries and restoration of graph leaves are useful incumbents.
Tests that target a replaced internal node may need the original graph explicitly; file retention alone does not keep every historical test target selectable.
Keep that selection in the test harness, not a production `MIGRATION_MODULES` override.

Compatibility evidence needs a genuinely migrated original-history database, not faked recorder rows or a model-created schema.
Compare its populated upgrade against the same starting state.
Allow replacement recorder entries, while preserving application rows, IDs, relationships, ciphertext, audit digests/head, schema, routines, triggers, and privileges.
Check that a second migration run has no application effects.
Cover empty, fully applied, and representative supported partial histories across interacting apps.
Fresh-install evidence must show replacement nodes were used without a reused pytest database hiding the selected path.

Model-state equality and `makemigrations --check --dry-run` are necessary but do not inspect stored SQL functions, triggers, or grants.
Compare physical schema and routine definitions, and prove effective privilege denials under runtime logins.
Include SQLite trigger behavior and real PostgreSQL behavior.
Preserve the PostgreSQL 16 lane, its non-skipping marker checks, and the existing Docker-backed subnet migration proof.
`tests/shared/test_audit_integrity_postgres.py`, `tests/shared/test_credential_db_guards.py`, and the authorization database-duty integration tests cover current controls.
Retain domain custody and communication-fence coverage when removing historical conversion tests.

The nine test modules listed in the issue are candidates, not an automatic deletion list.
For example, the audit migration test also proves sequence grants, and the authority-plan migration test proves a pending-upgrade refusal.
Delete only evidence for conversions outside the confirmed supported floor, with retained invariants covered on the replacement path.
Do not delete live service, current guard, encryption, or workflow tests because their names contain “migration” or “cutover”.

Update requirement `TESTS` links and ADR evidence when their actual test target is removed.
Examples include `CTF-008`, `PLAT-2011`, and the ADR registry's audit-integrity evidence.
Do not retarget a historical backfill claim to a test that proves only fresh schema creation.

The existing quality owners remain `.github/workflows/_quality.yml`, `.github/quality-path-filters.yaml`, `.pre-commit-config.yaml`, and the root `Makefile`.
Keep `tests/cms/test_models_no_migration_drift.py`, migration drift, import rules, and the full ADR guard.
Workflow changes require the existing workflow/ADR checks; avoid changing CI merely to remove an expensive historical target.
Use the [testing reference](../dev/testing.md) for lane ownership.
Measure migration execution and fresh database setup separately from file count and graph-loading overhead.
Do not promise a speedup from an unoptimized squash that still executes the same operations.

## Extensibility and non-goals

The extension points are explicit per-app replacement ranges and Django's existing dependencies.
New migrations append after the chosen leaf; future cleanup can remove old files without editing a shared baseline generator.
Retained migration-local functions or existing underscore helper modules must remain importable for both paths.
For example, Engine `0108` imports `0107`, while CMS guard migrations use `_upload_custody_guards`.
Resolve generated references before later cleanup; do not introduce a mutable runtime helper for frozen historical behavior.
Use existing backend selection through the schema editor, rather than a new provider switch or parallel SQL policy.

This issue does not redesign models, rename tables, change authorization, rotate keys, repair tenant data, activate cutovers, or retire third-party migrations.
It does not change application APIs, tenant scoping, provisioning, or deployment hosting.
It does not authorize live database access, a tenant rollout, backup transfer, or removal of original migration files in this release.
Retain existing irreversible-operation semantics; application rollback is not permission to reverse security cutovers or audit evidence.
No new ADR is needed: this note applies existing persistence, service-boundary, audit, identity, and deployment decisions.
The governing registry entries include ADR-001, ADR-043, ADR-045, ADR-046, ADR-066, ADR-070, and ADR-073.

## Review evidence

The issue body and comments were read through Ground Control for the canonical repository.
The migration packages, installed Django loader/executor/squash writer, deployment runner, config/secret bindings, guards, tests, and traceability references were inspected.
A read-only `MigrationLoader(None)` check loaded the baseline graph and its 154-model state.
No migrations were generated or applied, and no application code or historical tests were changed.
Tenant migration floors, production restores, replacement graph validity, and actual speed gains remain implementation or operating evidence.
