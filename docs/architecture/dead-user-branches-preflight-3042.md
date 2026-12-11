# Unreachable User branch removal (#3042)

## Status and scope

This explanation records architecture constraints before implementation of
[issue #3042](https://github.com/OpenRAE/bigrae/issues/3042).
The review baseline is `57e0cf6c99a477160100f72dfcc373bb9b6a8d27`.
It applies [ADR-066](../adr/066-account-principal-resource-scope.md);
it introduces no new authority model, deployment mode, or exception.
This record does not establish that all inventory branches are unreachable.

Remove a `User` authority branch only when its production call chains cannot
reach it. Preserve the existing credential branch and its observable behavior.
A reachable legacy path is an existing cutover gap, not permission to extend
legacy authority or silently migrate its caller in this issue.

## Baseline corrections and reachability evidence

The issue lists 114 functions. At this baseline, four are absent, eight already
accept only `CredentialContext`, and 102 retain the union annotation.
Line numbers in the issue are historical.

- `_range_lifecycle.py` and `_range_workspace_admin.py` are absent, accounting
  for four inventory entries. Their replacements include
  `cms/services/_scoped_range_lifecycle.py` and `_policy_range_scope.py`.
- The four destroy/cancel and four pause/resume entry points are already native.
  They delegate to `run_scoped_range_lifecycle`; do not recreate their old paths.
- Prerequisite #3038 is closed. `config/api_urls.py` includes
  `config/account_admin_urls.py`, which mounts the principal-aware admin views.
  Remaining base classes can still supply inherited methods to those views.

Application-module paths in the tables are relative to `shifter/shifter_platform/`.
Installation and repository policy files use repository-relative paths.
These observations constrain removal; they are not a complete deletion inventory.

| Surface | Observed call chain and consequence |
| --- | --- |
| Mission Control lease | `mission_control/api/ranges.py` resolves `authenticated_credential(request)` before the lease read and extension. The two lease entry points are candidates for branch removal. Preserve their native helpers and lease projection. |
| Lease administration | Only `Policy*` views are mounted by `config/account_admin_urls.py`. Their mixin sets `policy_administration=True`; inherited methods pass `_actor(request)` into `_current_response` and the policy services. Check method inheritance and all calls before removing the base-class fallback. |
| Dashboard | Mounted `config/api_dashboard.py::DashboardSummaryView` passes `request.user` through `_range_summary` to `cms.services.get_active_range`. This is a live `User` caller despite native Mission Control callers. |
| Browser terminal | `config/socket_authority.py::_authorize_terminal_scope` supplies the browser `User` plus `credential_context`. `mission_control/consumers.py::_open_ssh` deliberately does the same for `connect_range_terminal`. `_terminal_actor` resolves principal versus legacy resource access. A live credential upstream does not prove that downstream `User` branches are dead. |
| Guacamole bootstrap | `mission_control/guacamole_session.py` checks `CredentialContext` before selecting builders. Preserve its worker execution, `session_identity`, exact range selector, and continuing-access binding. A Guacamole username is a session label, not application authority. |
| Validation and smoke commands | `cms/management/commands/run_raes_backend_validation.py` loads a `User` and calls `create_range_dispatch`. `run_post_deploy_smoke.py` supplies a `User` to Engine SSH/RDP lookup. Follow these through launch, registry, dispatch, and terminal helpers. Commands count as production entry points. |
| Preparation grants | `engine/management/commands/install_preparation_grant.py` resolves a `User`. `engine/services/_preparation/grants.py` passes it to `require_preparation_permission` and `_fence_preparation_actor`. Their human branches remain reachable even when adapter HTTP operations use `preparation_actor(request)`. |
| Native content and preparation | `cms/content_authority.py::require_native_content_credential`, `cms/scenarios/preparation.py::_require_preparation_actor`, and `engine/services/_preparation/operations.py` already reject `User` for native admission. An obsolete union annotation does not imply a functioning legacy branch. Preserve runtime rejection of invalid input. |
| Catalog reads | `cms/scenarios/registry.py` and `catalog_presentation.py` accept optional callers. `_range_launch_common.py::_assert_scenario_launchable` calls `get_catalog_entry` without an actor. Removing `User` does not prove that `None` is dead. Trace optional callers separately; preserve source visibility and distinguish internal presentation from actor authorization. |
| CTF profile delivery | `ctf/services/range/vpn.py` can pass `participant.user` when no credential is supplied. However, the mounted `ParticipantVpnProfileView.post` fixes `source=True` and resolves a native credential. Trace the upstream selector, not merely the conditional helper call, before classifying this path. |
| Account lifecycle | Mounted `management/api/policy_views.py` supplies `policy_actor` to its serializer and a credential to `transition_account`. The base serializer has a `request.user` fallback. The policy serializer separately adds the ownership-transfer hint. Preserve that hint and distinguish the target `User` from the acting credential. |
| System audit | `engine/services/_preparation/controller.py` calls `_audit_operation` without a user. Its system attribution remains valid independently of whether a human branch is dead. |
| Pack removal references | `cms/services/_pack_references.py::find_pack_blockers` keeps exact blocker counts while omitting labels for native callers. It deliberately avoids another policy call under the source lock. Preserve that disclosure rule and lock behavior when removing its human branch. |
| Lease policy lookup | `_extensions_enabled` receives both `None` and a `PrincipalRef`; native lease extension calls it with `current.principal`. These describe policy selection, not interchangeable authentication proofs. |

The implementation evidence needs one disposition for every original inventory
entry: removed already, native already, credential-only candidate, or retained
with its production caller. Include the actor expression and terminal entry point.
For conditional paths, record the condition that makes the branch reachable.
Unresolved reachability is insufficient evidence for deletion.
Distinguish a passed `User` from an admitted actor: rejecting invalid input is
not a legacy authorization path. Replace stale cutover comments with current
facts; do not remove a live branch merely to remove its comment.

Check public facade assignments, import aliases, inherited methods, callbacks
passed as values, management commands, worker/controller calls, and ASGI routes.
Searching only call syntax or annotations misses these edges.
Use the existing authorization inventory in
`tests/contracts/identity_authorization_surfaces.json` for surface classification.
The per-function issue evidence does not replace that inventory or prove admission.

## Boundaries and canonical contracts

The retained data flow is:

```text
HTTP / ASGI / command admission
  -> owning public service facade
  -> current credential + SQL-resolved target/scope + existing policy check
  -> domain validation and prepared operation
  -> locked local credential/resource fence + existing mutation audit
  -> existing dispatch, delivery, or runtime transport
```

Continuing access repeats the existing session and resource checks.
System controllers retain their separate admitted-operation and cleanup paths.
Removing a dead branch changes neither flow nor trust boundary.

| Cross-cutting layer | Canonical incumbent and preservation constraint |
| --- | --- |
| Authentication | `shared/api_tokens/authentication.py`, `shared/api/principals.py::authenticated_credential`, and `config/session_credentials.py`. Preserve bearer-first rejection, session references, CSRF, revocation, expiry, and temporary-account confinement. A `User`, principal UUID, or stored credential UUID is not bearer proof. |
| Credential shape and freshness | `shared/credentials.py::CredentialContext` validates kind, principal, UUID, immutable ceiling/scopes, and exact temporary-event binding. Reuse `resolve_current_credential`; it intersects original and current ceilings. Preserve `resolve_local_credential` fences inside transactions. Local resolution cannot replace full admission. |
| Identity, target, and scope | `shared/identity_scope.py`, `shared/authorization/contracts.py`, the action catalog, and `workspaces.services`. Retain exact action/target matching, explicit installation scope, SQL ancestry, and account-only customer shapes. Missing workspace identity does not mean installation authority. |
| Domain policy | CMS `content_authority.py`, `_unified_authorization.py::require_range_action`, `_scoped_range_queries.py`, `cms/scenarios/scoped_registry.py`, Engine principal/remote-access services, and `management/policy.py`. Preserve direct-service authorization, leaf policy, event participation, source filtering, and provider-failure handling. Staff flags, creator ownership, or token scopes cannot replace policy. |
| Parsing and domain validation | Existing DRF serializers and closed parsers; preparation's `PreparationSerializer`, `AdapterManifest`, `PreparationGrantConfiguration`, and `PreparationPackage`; shared lease policy and RAES contracts. Reuse `cms/scenarios/pack_validation.py`, `shared/raes/package_loader.py`, and Engine preparation admission. Keep package/digest, source, grant, lifecycle, quota, and cross-field checks. Narrowing a Python annotation is not runtime validation. |
| Persistence and work | Existing ORM models, `transaction.atomic`, row/advisory locks, revision checks, binding/generation fences, `shared/operation_authority.py`, and existing prepare/commit, outbox, and retry paths. Preserve immutable initiating credential limits separately from worker identity. No new repository wrapper, operation schema, or migration is needed. |
| Secrets and operating system | Engine secret resolution and remote-access authorization, `shared/credential_delivery.py`, `shared/api_tokens/cli.py`, and `shared/private_files.py`. Authorize before secret resolution. The CLI helper reads bounded regular files owned by the process user, requires mode `0600`, and refuses symlinks. Never pass proof bytes in argv, logs, URLs, environment values, or queue records. Preserve VPN response cache controls and delivery limits. |
| Error envelopes | Existing CMS/CTF domain exceptions, preparation validation errors, `shared/api/errors.py`, and `shared/errors.py`. Preserve status/code and non-enumerating messages, including classified dependency failures. Do not expose raw exception strings, chained secret/provider causes, Pydantic inputs, or private paths. Do not add a parallel exception hierarchy. |
| Audit and observability | `shared.audit` supplies `RequestAudit`, `request_audit`, `principal_actor_fields`, bounded correlation IDs, and audit persistence. Preserve each operation's existing strict or best-effort audit policy, principal/system attribution, loggers, rate-limit keys, and terminal close codes. `safe_log_value` escapes text; it does not remove secrets. |
| Configuration and environment shapes | `config/_credential_settings.py`, `_env_manifest.py`, `env-manifest.json`, and `shifter/installation/{schema,loader}.py` retain bounded settings, declared environment names, and validated secret references. This deletion design adds no settings, bindings, or deployment artifacts. Do not introduce a legacy-mode switch, raw credential binding, or alternate configuration parser. |

The configuration and host constraints remain satisfied by retaining existing
admission and delivery paths without adding a credential transport.
Changing a command to accept native credentials would be a separate caller
migration, requiring the existing private-file helper and configuration checks.
Do not silently expand this removal into that migration.

## Concept and extension constraints

Keep four facts separate: authenticated actor, resource owner, target human
lifecycle record, and historical audit attribution. A service principal has no
fabricated Django user. A target `User` can remain after an actor parameter narrows.
An optional system audit actor is not anonymous operation permission.
Keep public keyword names and facade exports stable when narrowing their types.
Remove obsolete imports only after checking target-user and attribution uses.

CMS and Engine own different request tables. Join them through `request_id`,
not numeric primary keys. Keep the public CMS range UUID, Engine runtime identity,
guest identity, and resource generation distinct. Preserve `range_uuid` selectors
and the existing multiple-range behavior; do not restore active-user lookup as a
fallback after a native denial.

Existing seams already support the next credential kind or caller variation:
transport admission produces `CredentialContext`, and owning services consume
its principal, ceiling, and resolved scope. Retain the existing keyword parameters
for `scope`, `range_uuid`, and exact event `authority_action`/`authority_target`
where used. Keep `provider` and `connection_factory` injection at their existing
boundaries. Do not create a generalized actor adapter or credential factory.

## Verification and implementation limits

Reuse persisted credential fixtures from `tests/_credential_helpers.py` and the
native range, preparation, lifecycle, Guacamole, and API error tests.
Tests must exercise real credential owners and policy seams, not fabricated
all-action contexts or patched authorization helpers that always succeed.

Delete only assertions unique to removed legacy behavior. A test using `User`
can still protect a domain invariant or verify rejection of invalid authority.
Preserve that coverage through native fixtures when appropriate, including fixture
imports used by other modules. Retain tests for denial, revocation, narrow ceilings,
cross-account scope, service principals without users, stale generations, audit
rollback, retries, and continuing access. Use existing PostgreSQL coverage for
locking behavior; SQLite cannot establish those guarantees.

The later implementation needs targeted tests for each changed module and the
existing contract/import gates. `manage.py api_contract --check` and
`tests/contracts/test_identity_authorization_surfaces.py` protect mounted surfaces.
Use the existing test commands in [the testing reference](../dev/testing.md).
Run the full ADR guard, platform Ruff checks, and Import Linter when applicable.
Do not weaken `.importlinter`, `scripts/check_layer_imports/layer_imports.yaml`,
`.pre-commit-config.yaml`, or `.github/quality-path-filters.yaml` to permit cleanup.

Non-goals include changing principal-branch behavior, migrating live callers,
removing Django human lifecycle records, or changing routes and DTOs.
Policy semantics, historical ownership/audit data, and deployment configuration
remain outside scope. Do not add shared frameworks.
Keep private pack content and evidence outside this repository.
This preflight changes guidance only and claims no runtime validation.
