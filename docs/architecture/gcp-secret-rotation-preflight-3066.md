# GCP deployment secret rotation preflight (#3066)

## Status and scope

This explanation records design constraints for [issue #3066](https://github.com/OpenRAE/bigrae/issues/3066).
The source baseline is `87a36a1a6`. It does not establish implementation or live qualification.
No runtime code, cloud resources, or deployment inputs change through this record.

The issue covers deploy-time intervals, defaults, portal changes, immediate rotation, and continued consumer operation.
A new Secret Manager version alone does not satisfy credential rotation.
Success requires changing the credential at its authority, consumer adoption, and retirement of the old credential.

The acceptance wording needs explicit treatment of immutable encryption material, externally managed credentials, and bootstrap records.
Do not silently exclude these classes or claim that metadata changes rotate them.
Unsupported operations must remain explicit until a safe strategy exists or the owner approves a scope change.

## Ownership and reuse

Keep deployment policy, runtime policy overrides, and observed credential state distinct.
Reuse the provider-neutral policy, CMS administration service, persistence, API, and portal surface from #3032.
At this baseline, `shared/cloud/secret_rotation.py` and `cms/services/secret_rotation.py` are absent.
The #3032 thread describes these artifacts, but its latest review still identifies blocking findings.
Reconcile against the accepted source before implementation; discussion is not a delivered dependency.
Do not build a parallel GCP settings model, controller, exception hierarchy, or rotation UI.

CMS owns rotation administration and durable operation state.
The cloud boundary owns provider calls and translates provider errors.
Engine owns realized range and guest changes through its public services.
The composition root selects the installed backend through `shared/cloud/__init__.py` and the installation registry.
Follow `.importlinter` and ADR-001; shared contracts must not import domain models or services.

The existing `GCPSecretsStore` implementation lives in `shared/contracts/cloud/gcp/secrets.py`.
`shared/cloud/gcp/secrets.py` is a compatibility export, not a second implementation.
Reuse its resource-name and sanitized-error conventions without conflating secret retrieval with credential lifecycle orchestration.
A rotation capability belongs at the #3032 adapter seam, rather than expanding every secret-store consumer's duties.

## Inventory and credential boundaries

Inventory enabled deployment resources, bootstrap-created material, and external references before declaring acceptance complete.
Use canonical resource outputs, not project-wide secret discovery or suffix-derived authority.
The following inventory identifies distinct strategies, not interchangeable random-string generators.

| Source and class | Required boundary |
| --- | --- |
| `platform/terraform/gcp/modules/portal/secrets/main.tf`: `app` | Rotate Django signing material with staged/current/previous overlap. Preserve `field_encryption_key` byte-for-byte. |
| Same module: `db`, `db-provisioner`, `db-migration`, `guacamole-db` | Confirm active authentication mode first. Coordinate actual SQL users, grants, secret versions, pools, and consumers for password credentials. |
| Same module: `redis` | The payload copies provider AUTH material and a CA certificate. It is not an independently generated password. |
| Same module: `guacamole-json-auth` | Portal and Guacamole must use compatible keys throughout adoption. A generic rolling restart does not prove compatibility. |
| Same module: `dc-domain-password` | Changing the template leaves live controllers unchanged. Preserve per-range custody and coordinate guest changes through Engine. |
| `platform-core/main.tf`: optional email secret | An unseeded container cannot rotate an external sender's API key. Provider issuance and revocation authority must be explicit. |
| `scripts/bootstrap/gcp_policy.py`: OpenFGA runtime, admin, and CA bundles | Treat server/client credentials, trust roots, certificates, and tokens as distinct fields. Preserve separate runtime/admin identities and TLS overlap. |
| `scripts/bootstrap/gcp_install.py`: initial operator password | The secret is bootstrap material, not proof that the active identity password changed. Use the identity owner's password lifecycle. |
| `platform/terraform/gcp/modules/vpn-pool/main.tf`: issuer, server, release | Issuer/server material needs PKI renewal and trust overlap. The release record is deployment metadata, not a rotatable credential. |
| External static references and dynamic range secrets | Preserve external ownership and the dedicated dynamic-secret project boundary. Do not enumerate or rotate these through deployment-secret administration. |

Current `installation/settings_gcp.py` requires native Cloud SQL IAM authentication and OpenFGA.
`scripts/gcp/render_runtime_env.py` clears legacy password references on the native path.
Do not reintroduce password authentication merely to make legacy SQL bundles appear rotatable.
Inspect native identity outputs, migration duties, and OpenFGA bootstrap alongside legacy Terraform resources.
Dormant resources and active consumers are different inventories; expose applicability accurately.

`shared/field_encryption.py` uses one Fernet key with no decryption-key ring or data migration.
Replacing that key makes existing encrypted fields unreadable.
A default of `never` is necessary for this field under the current contract, not a completed encryption-key rotation feature.
Independent encryption-key rotation requires an approved data migration and recovery design.

Google documents Secret Manager schedules as Pub/Sub notifications, not credential changes:
[rotation schedules](https://docs.cloud.google.com/secret-manager/docs/secret-rotation).
The schedule needs an authenticated subscriber and a working rotation executor.
Grant the Secret Manager service agent publication only on the intended topic.
Bound delivery retries and route exhausted work through the existing queue failure-handling conventions.
Reuse existing queue/worker and deployment mechanisms where they satisfy the required privilege boundary.
Do not add Cloud Run or another hosting service merely because an example uses it.

Google's [Memorystore AUTH procedure](https://docs.cloud.google.com/memorystore/docs/redis/manage-redis-auth)
disables AUTH, enables it, retrieves the new string, and reconnects clients.
It does not provide the AWS ElastiCache dual-token rotation contract.
Never implement this as a silent authentication downgrade or promise uninterrupted consumer service.
This class needs an approved security and availability decision before claiming the issue's full outcome.

## Policy, persistence, and operation semantics

Use one closed, bounded policy schema across installation inputs and runtime administration.
Keep provider-independent interval validation in the #3032 shared contract.
Reject booleans, fractional values, unknown secret keys, unknown fields, and oversized input.
Define units once; represent `never` explicitly, without overloading zero or omission.
Validate provider constraints at the GCP boundary without copying the entire policy validator.
Google schedules require a period of at least one hour and an initial time at least five minutes ahead.

Proposed defaults are 30 days for supported signing/password/token strategies and 90 days for Redis only after an approved strategy exists.
Use `never` for immutable encryption material; metadata and externally owned resources need explicit applicability, not fake rotation defaults.
Confirm defaults against the final #3032 contract and each credential authority before delivery.
Do not equate GCP certificate lifetimes with generic password intervals.

Deployment settings provide the baseline; explicit portal overrides survive redeployment.
Reset removes an override and restores the current baseline.
Keep declared, effective, and observed policy visible, including drift and unsupported capabilities.

Terraform owns resource creation and initial seeding; the rotation owner controls subsequent credential generations.
Define this handoff for both SQL passwords and Secret Manager versions.
A broad `ignore_changes` must not conceal unauthorized drift or reset credentials on the next apply.
Terraform `sensitive` hides display only; seed values remain sensitive state.

Use the #3032 durable reservation and revision model, following `cms/services/_range_lease_policy_support.py` transaction and revision patterns.
Persist logical secret identity, operation identity, expected generation, intended interval, phase, and safe outcome; never persist credential payloads there.
Serialize schedule edits, scheduled executions, and immediate requests against the same credential.
A schedule notification is not an operation lock or a completion receipt.

Authenticate the notification source and validate event type, project, secret binding, and generation before dispatch.
Never let a message choose arbitrary resource paths, strategy code, or execution credentials.
Ignore unrelated Secret Manager events; avoid version-publication loops.

Use database constraints and transactions for reservations; avoid holding transactions across slow cloud calls.

Retries must recover after authority update, version publication, promotion, or process restart without generating a second credential.
Retain operation identity when completion precedes the first observation.

Both scheduled and immediate rotation must use the same strategy and consumer-adoption gate.
`never` disables future automatic work; immediate rotation must preserve that setting.
Handle duplicate delivery, stale notifications after disabling, delayed provider readback, failure, and interrupted adoption.

Do not clear a reservation merely because one observation differs from its intent.
Do not allow another rotation to evict a generation still used by a running consumer.
Use observed versions and consumer evidence, including scheduled rotations; elapsed time alone is insufficient proof.
Keep retry limits, timeout classification, stalled-operation visibility, and recovery explicit.

Rotation must not remove its own recovery path.
Database credential changes can interrupt the store containing operation state; OpenFGA changes can interrupt authorization.
Retain bounded, separately authorized recovery access and test these dependency failures.
Do not undo a promotion blindly when the authority or consumers have already advanced.

## Cross-cutting gates

Paths below are relative to the repository root unless identified as platform paths.
Platform paths are under `shifter/shifter_platform/`.

| Layer and canonical incumbent | Required treatment |
| --- | --- |
| Installation: `installation/settings_gcp.py`, `settings_gcp_deploy.py`, `schema.py`, `render.py` under `shifter/` | Extend closed settings and their existing projections. Reject unknown inputs; transport only policy and references. |
| Deploy bridge: `scripts/bootstrap/gcp_inputs.py`, `gcp_terraform.py`, `scripts/gcp/render_runtime_env.py` | Preserve command-owned precedence, retired-input checks, project validation, and exact reference shapes. Wire root variables through platform-core to resource modules. |
| Runtime contracts: `shifter/installation/runtime_inventory_gcp.py`, `publication.py`, `published_contract/`; platform `config/env-manifest.json` | Update exact environment inventories and generated publication through their established generator. Keep new non-secret policy/bindings correctly classified. |
| HTTP input: platform `shared/api/strict_json.py`, `closed_serializer.py`; `config/api_administer_leases.py` | Reuse closed parsing, strict integer checks, bounded serializers, revision conflicts, and authored status mappings. Do not copy the lease controller wholesale. |
| Authentication and authorization: platform `shared/api/principals.py`, `shared/credentials`, `shared/authorization`; ADR-066 | Reuse the accepted #3032 installation action. Check current credential authority inside services and again at execution. Staff flags and UI visibility are insufficient. Preserve session CSRF and credential-channel restrictions. |
| Provider authority: `platform/terraform/gcp/modules/portal/iam/`, native identity bindings; ADR-008 | Use keyless workload identity and exact deployment-owned resources. Separate portal control from privileged execution. Never grant portal project-wide secret administration, arbitrary SQL password reset, or IAM mutation. |
| Kubernetes/runtime: platform `entrypoint.sh`, `config/_database_settings.py`, `config/_redis.py`; chart secret and workload templates | Preserve bundle shapes, bounded signing fallbacks, TLS requirements, and native SQL duties. Restart or reload every affected long-lived consumer and verify fresh connections. |
| Guacamole synchronization: `scripts/bootstrap/gcp_control_plane.py`, `gcp_rollout.py`; `scripts/gcp/sync_openfga_secrets.py` | Reuse secret shape/rendering and closed workload inventory. Bootstrap scripts are not automatically callable portal services; preserve the privilege boundary and protect synchronization from partial failure. |
| OS/process exposure: `scripts/bootstrap/gcp_process.py`, `bootstrap_core.run_cmd_secret_stdin`; platform `shared/cloud/sensitive_env.py` | Send secret material through stdin or protected files/Secret references. No argv, shell tracing, manifests with literal credentials, Helm values/history, Terraform outputs, or retained command streams. Pointer suffixes bypass sensitivity classification: never put payloads into `_ID`, `_URL`, or `_FILE` values. |
| Errors: platform `shared/contracts/cloud/exceptions.py`, `shared/errors.py`, `shared/api/errors.py`, `shared/contracts/log_sanitize.py` | Translate provider failures into established categories and safe messages. No raw provider text, resource references, SQL URLs, tracebacks, or command stderr in API errors or logs. Existing bootstrap helpers need scrutiny before runtime reuse. |
| Audit and observability: platform `shared/audit`, CMS administration audit context, cloud audit configuration | Record actor, accepted request ID, logical target, operation, policy revision, phase, and safe result. Observe overdue/stalled rotations and adoption failures; exclude secret values and raw provider diagnostics. |
| Published API/UI: ADR-040, platform `openapi/v1.json`, `frontend/src/api/client.ts`, generated `schema.d.ts`, `PlatformSettingsPage.tsx` | Extend the common typed contract and capability-gated settings UI. Distinguish accepted, pending, succeeded, failed, and unsupported states. Do not add handwritten fetch/schema copies. |

The extensibility seam is a logical credential binding with provider capability, strategy, authority reference, and consumer-adoption requirements.
Resolve bindings from validated deployment outputs, not user-submitted resource paths.
Adding an optional credential should add its binding and strategy capability, without copying policy, HTTP, persistence, or scheduling logic.
Keep GCP-specific time and operation semantics inside its adapter; do not pretend AWS staging labels exist on GCP.

## Verification boundaries and non-goals

Required evidence includes denied authority, CSRF, unknown targets, strict input shapes, revision races, duplicate notifications, and interrupted execution recovery.
Cover `never` plus immediate rotation, redeploy with overrides, native SQL applicability, and cloud IAM denial.
Exercise mixed old/new processes, fresh database/Redis connections, Guacamole access, signing fallbacks, and decrypting existing encrypted rows.
Test consecutive scheduled/immediate rotations and stale events after disablement.
Mocked API success cannot prove live credential adoption or revocation.
Keep live acceptance evidence private and report only synthetic examples publicly.

Reuse `tests/shared/cloud/test_gcp_secrets.py`, CMS administration tests, installation contract/publication tests,
`scripts/bootstrap/tests/test_gcp_varfiles.py`, `test_gcp_rollout_steps.py`, and `scripts/gcp/tests/` patterns.
Terraform module tests, import contracts, generated OpenAPI checks, and UI tests cover their respective boundaries.
Run the ADR guard, stack-native checks, and relevant chart policies required by `AGENTS.md` for the final changed paths.
Mutation tests remain CI-only. No deployment or live rotation is authorized by this preflight.

Non-goals are a new secrets vault, generic workflow engine, second settings API, new cloud hosting service, and broad secret discovery.
Do not change private pack content, bypass dynamic-secret isolation, weaken authentication, or rotate external credentials without authority.
Do not treat certificates, release pointers, encrypted data keys, initial passwords, and live service credentials as one concept.
The issue is not complete while required credential classes lack safe rotation and consumer evidence.
