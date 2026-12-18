# Usage metering preflight (#325)

## Status and scope

This explanation records architecture constraints for [issue #325](https://github.com/OpenRAE/bigrae/issues/325).
The review baseline is `48ef2bf08`, branch `325-usage-metering`, on 2026-12-17.
It does not establish delivery or authorize billing.
Existing ADRs 001, 025, 040, 043, 046, and 066 govern the design; no new architectural layer is needed.

The issue requires per-user compute, storage, and NGFW usage records, plus administrator totals over a selected period.
It does not define units, attribution, storage coverage, or the administrator boundary.
The proposed initial boundary is platform-observed resource consumption, with no monetary prices or provider-invoice claims.
Provider-billable usage requires a different evidence source and explicit agreement before implementation.

## Meaning and attribution

Usage, quota admission, provider capacity, and monetary cost are separate concepts.
`workspaces/models/_quota.py` explicitly separates its concurrent reservations from billing.
`shared/capacity` assesses capacity, not historical user consumption.
PLAT-215 concerns model tokens and experiment costs, not this meter.
The SPA `CostPage.tsx` remains truthful about unavailable cost reporting.
Related [issue #1708](https://github.com/OpenRAE/bigrae/issues/1708) separately requires a trustworthy cost source, currency, scope, and freshness.

Before implementation, agree the following measurement meanings with the owner:

| Measure | Proposed meaning and evidence limit |
| --- | --- |
| Compute | Instance-seconds for identified customer compute resources, displayed as instance-hours. Range-hours and vCPU-hours are different measures. |
| Storage | Byte-seconds for an explicitly enumerated storage class, displayed as byte-hours. Current bytes and cumulative uploaded bytes are different measures. |
| NGFW | Observed running instance-seconds for each NGFW, displayed as NGFW-hours. This measures lifecycle state, not packet-path health or availability. |

Count an NGFW once, independently of its App projection and number of attached ranges.
Keep NGFW usage distinct from ordinary compute totals, or explicitly label any inclusive total to prevent double charging.
Attribute customer resources to their durable owning principal and validated scope at the time of consumption.
The caller, token creator, CTF participant, current range owner, and resource beneficiary are not interchangeable.
Service principals retain their own attribution; do not manufacture a Django user for them.

Installation-owned warm resources have installation overhead until an admitted claim transfers custody.
Shared devices remain attributed to their resource owner unless an explicit allocation policy is separately approved.
Do not silently divide usage among attached ranges or charge every participant for the same device.

Ownership and scope transfers split the attribution interval at the committed transfer boundary.
Historical usage must not follow later membership, owner, or scope changes.
Engine's `services/_principal/range_owner.py`, `range_scope.py`, and `warm_claim.py` already own those transitions.
CMS's corresponding scoped services retain their projection responsibilities.
Reuse their locking and authority fences when capturing attribution changes.

Storage coverage needs particular care.
CMS currently measures scoped installer and named-file bytes through `get_storage_used`, `_scoped_agents.py`, and `_file_asset_records.py`.
Those reads total an authorized scope, not an individual owner; per-principal aggregation must preserve that scope restriction.
That is not a measurement of guest disks, snapshots, trial archives, or all provider object storage.
`NamedFileAsset` versions remain retained until `storage_deleted_at`; soft deletion does not prove physical removal.
Installer deletion also retains upload cleanup evidence.

Pending upload reservations are admission facts, not proof of stored bytes.
Replacement versions, retained versions, staged bytes, and replicated copies require an explicit inclusion rule.
Do not present an installer-only meter as total storage usage.

## Ownership and persistence boundaries

Engine owns runtime usage evidence for its resources, including NGFWs.
CMS owns usage evidence for its uploaded content and verified storage cleanup.
Each domain exposes bounded, authorized reads through its existing `services` facade.
Engine stores internal scope IDs while CMS content uses UUIDs; resolve their public identities through the tenancy facade before combining projections.

The `config` composition root can combine their read projections, as it already does for cross-domain API composition.
It must not import domain models or become a second durable usage store.
Extend the explicit facade-symbol allowlists in `.importlinter` if a new public read requires them.

Use only a small common measurement projection if both domains need it.
Such a neutral contract belongs under `shared/contracts`, with the existing validation helpers in `model_validation.py`.
It carries resource identity, metric/unit, principal, scope, interval, quantity, evidence identity, and measurement completeness.
It is not a new provisioning spec, generic event framework, repository interface, billing engine, or duplicate principal/scope schema.
Keep domain ORM persistence private, using native Django migrations, constraints, indexes, transactions, and service facades.
Do not introduce a generic repository wrapper around the ORM.

Retain enough durable interval evidence to answer historical period queries after resource deletion.
Current `ready_at`, `paused_at`, and `destroyed_at` values cannot reconstruct repeated pause/resume cycles.
`_operation_apply/domain.py` overwrites `ready_at` on resume.
Use deterministic evidence identity with database uniqueness, nonnegative quantities, and ordered interval constraints.
Close and open an interval under the existing resource lock in the authoritative transaction.
Resource deletion must not cascade away historical usage; principal removal must not silently erase it either.

Agree retention and permitted identity disclosure before treating these records as financial evidence.
Do not retain email addresses, names, credentials, or raw provider payloads merely for attribution.

Period totals use timezone-aware UTC instants and half-open intervals `[start, end)`.
Sum each interval's quantity multiplied by its overlap duration with the requested period.
Use integer base units or exact decimal arithmetic; round only when presenting totals.
Use one captured report cutoff for all open intervals and all domains.
Bound period length and result size, aggregate in SQL, and index the principal/scope/time access paths.

Avoid per-user provider calls and per-row Python scans.
Report measurement start, cutoff, missing coverage, and freshness; unknown usage is not zero usage.
No trustworthy historical backfill follows from the current lifecycle timestamps alone.

## Authoritative lifecycle and recovery

Reuse `engine/services/_operation_apply/{applier,domain,raes,effects}.py` and `OperationResultInbox`.
The applier checks envelope, version, digest, current operation, request ownership, payload, and legal step order.
Domain state, result disposition, strict audit, outbox, and usage evidence must commit together where that path owns the transition.
A rejected, stale, conflicting, or repeated result cannot create another usage interval.
Preserve the existing Range-before-NGFW lock order for cascades.
Notification handlers in `engine/handlers` are not a second authoritative writer.

Some retained paths have compatibility or shadow semantics; inventory the actual operation family before attaching capture.

Use stable observation identity and record the time basis explicitly.
An inbox observation time measures platform observation, not the exact instant cloud billing began.
Delayed results, controller downtime, and retries must not substitute a new timestamp each time evidence is replayed.
`_operation_apply/raes.py` already uses stable inbox time for replayable sidecar records.
Resource generation identifies retained infrastructure; operation generation identifies an individual lifecycle action.
Pause/resume or credential rotation must not manufacture a new physical resource identity.

Initiated teardown, soft deletion, and `FAILED` do not prove that resources stopped consuming capacity.
Keep cleanup uncertainty visible and reuse Engine cleanup verification before claiming provider-resource absence.
Differentiate observed running time from unobserved provision/teardown time.
Do not count all time since request creation as compute uptime.

The RAES snapshot result currently contains address, resource type, and status, without a complete quantity inventory.
Exact instance-hours or guest-storage totals may therefore need additional bounded realized-resource evidence.
Extend the existing versioned operation result contract if necessary; never inspect private pack content or infer quantities from scenario names.
An incomplete source cannot satisfy the issue by returning a fabricated zero.

No new periodic billing worker, queue, or retry ledger is required merely to total durable intervals.
If recovery needs work, reuse the existing result-applier commands and domain reconciliation boundaries.
Do not make lifecycle shutdown depend on an external billing or telemetry service.

## Cross-cutting gates

| Layer | Canonical incumbent and required behavior |
| --- | --- |
| Credential admission | `shared/api/principals.authenticated_credential`, `shared/credentials`, and `shared/principal_port` resolve a live principal. Authentication alone grants no report access. |
| Report authorization | Reuse `shared/admin_policy` and the nondelegable `installation.inspect_operations` action for the narrow installation-operator read boundary. The action also admits installation operators. Confirm that audience before delivery. |
| Customer authorization | A customer-administrator report requires an explicit scoped catalog action, policy/model coverage, credential ceiling, and service authorization. Workspace membership, `is_staff`, and a user-supplied scope are insufficient. |
| Scope shape and ancestry | Reuse `PrincipalRef` and `ResourceScope` from `shared/contracts/identity_scope.py`. Resolve ancestry through `workspaces.services`; preserve installation and account-only shapes. |
| Attribution integrity | Resolve owner and scope from admitted persisted resources, not request payloads or unverified event fields. Capture transfers in the owning transaction. |
| HTTP validation | Reuse `shared/api/closed_serializer.py`, the existing strict JSON parser where applicable, and DRF fields. Reject unknown inputs, ambiguous repeated query values, naive timestamps, reversed periods, excessive periods, and invalid identifiers. |
| Process contract | Reuse `shared/operation_envelope`, `shared/operation_results`, and their canonical `shared/contracts` definitions. Extend the existing closed parser/version window if quantities must cross the provisioner boundary. |
| Persistence integrity | Use domain migrations and database checks/uniqueness. Preserve ADR-043 effective database privileges: the provisioner does not receive usage-table or domain-table write grants. |
| Exceptions and envelopes | Reuse existing domain errors, shared contract validation errors, `shared/api/errors.py`, and `shared/errors`. Map known failures to authored text and correlation IDs; never return `str(exc)`, SQL, provider responses, or scope existence details. |
| Audit and logs | Reuse `shared.audit` with strict domain evidence where required, principal attribution, and bounded vocabulary. Reuse `config.logging.ECSFormatter` and `shared.log_sanitize`; logs are not the usage ledger. |
| Observability | Reuse existing metric publisher bindings. Report capture/reconciliation failures and evidence freshness with bounded labels; no per-user, email, resource-name, or private-pack labels. |
| Settings and environment | Initial interval accounting requires no new secret, service, or environment variable. Any later knob must pass its owning settings validator, `config/_env_manifest.py`, generated `env-manifest.json`, and the applicable runtime renderer. GCP uses `scripts/gcp/render_runtime_env.py`; chart deployments retain their policy checks. |
| Host and OS exposure | No measurement payload, credential, signed URL, or environment map in process argv. Preserve existing authenticated database/TLS and secret-reference handling; do not add provider billing credentials. |
| API and SPA contract | Use annotated DRF serializers, `shared/api/contract.py`, committed OpenAPI, and generated frontend types. Reuse the frontend API client and design system if a report UI is included. |

`config/api_dashboard.py` demonstrates service composition, but its degraded empty summaries are unsuitable for financial-looking totals.
Return explicit incomplete or unavailable results when a usage source fails.
Fail closed on authorization-provider failure and reauthorize each report request.
Filter the authorized scope before grouping or counting, including cross-account principal matches.
Opaque principal identifiers and aggregates remain confidential customer data.
Avoid shared response caches that omit principal, scope, period, and authorization context.

## Extension seam and implementation boundaries

Keep metric identity and unit separate from resource kind and observation source.
Use a small closed vocabulary, with explicit storage classes and a measurement-version identifier.
This permits a later guest-disk meter or vCPU measure without changing existing instance-hour semantics.
Provider bill reconciliation can consume these records later, but must not overwrite observations with prices or guessed billable quantities.
Keep storage cleanup evidence and resource lifecycle evidence behind their respective domain services.
No pluggable meter registry or generic allocation-policy engine is justified by this issue.

Non-goals are invoices, prices, taxes, payment collection, quota enforcement changes, provider-wide cost allocation, model-token metering, and provider health SLAs.
Also excluded are a tenancy redesign, new private-pack adapters, and automatic historical billing.
The Cost page must not imply that raw usage totals are currency amounts.
No new hosting, analytics service, cloud export, or external transfer is part of this design.

## Verification expectations

Reuse the operation-apply tests under `tests/engine/services/test_operation_apply*.py` for replay, generation fences, ordering, and transaction rollback.
Use PostgreSQL concurrency and effective-privilege checks for database guarantees; SQLite alone cannot prove row-lock behavior.
Reuse `tests/cms/services/test_principal_uploads.py` and `test_file_assets.py` for version custody and delayed cleanup.
Extend identity authorization surface coverage and API contract checks for any added report surface.
Verify cross-account denial, inactive and service principals, revoked credentials, and authorization outages.

Check period clipping, adjacent intervals, multiple resumes, current open intervals, deletion, transfer, warm claims, and a shared NGFW.
Include missing evidence, delayed results, cleanup failure, partial coverage, and quantity overflow or rounding cases.

Mutation checks should target accounting arithmetic, replay guards, and authorization predicates when implementation exists.

Run the full ADR guard and relevant native import, lint, test, API-contract, and documentation checks during implementation.
Preserve `.github/quality-path-filters.yaml` routing and the root Makefile completion boundaries for affected production paths.
Guardrail changes require matching ADR enforcement documentation; do not weaken checks to admit a new facade or schema.
This preflight changes documentation only and supplies no implementation plan.
