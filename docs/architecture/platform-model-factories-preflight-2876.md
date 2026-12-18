# Platform model factories boundary (#2876)

Architecture preflight, 2026-12-16, at `abd6a52551e31e6d51d757190d12a0176be6d4ba`.
Diataxis purpose: explanation for contributors.
[Issue #2876](https://github.com/OpenRAE/bigrae/issues/2876) introduces model factories and one shared `user` fixture.
This record applies existing architecture rules; it adds no ADR rule or implementation plan.
It does not claim implementation or passing application tests.
Paths below are relative to `shifter/shifter_platform/`, unless marked as repository-root paths.

## Decision and scope

Use `factory_boy` and its `DjangoModelFactory` under `tests/factories/`.
Keep model declarations in small domain modules, with explicit names such as `EngineRangeFactory` and `CmsRequestFactory`.
Do not introduce a model registry, generic repository, fixture generator, or factory base framework.
Production packages must not import test factories.

The baseline has no `factory_boy` dependency.
An AST inspection found 60 functions named `user`, including class fixtures; the issue's counts describe an earlier baseline.
The most frequent creation expressions include users, CTF participants, Engine ranges, CTF challenges, and CTF events.
CMS/Engine requests, workspaces, CMS range instances, organizations, and accounts are also frequent.
These are the relevant factory candidates; frequency alone does not justify factories for every model.
Preserve explicit setup when it expresses the behavior under test.

Place the single function-scoped `user` fixture in `tests/conftest.py`.
It requests database access and returns an ordinary active user from the user factory.
It grants no staff status, policy authority, account, workspace, provider binding, or session by default.
Expose ordinary pytest factory fixtures only where useful; another fixture plugin is unnecessary.
Import shared helpers from ordinary support modules, never from another directory's `conftest.py`.

Existing `user` fixtures are not semantically interchangeable.
For example, dashboard and bootstrap fixtures create staff users; notification and terminal fixtures attach live session references.
The launch concurrency fixture resolves a personal workspace, and the NGFW view fixture configures a provider and account.
Keep these preparations explicit in named dependent fixtures or test setup.
Remove duplicate `user` definitions without turning their extra behavior into global defaults.

Preserve asserted usernames, emails, passwords, privilege flags, and credential attributes at their callers.
Include class-level fixtures when checking that only one definition remains.

## Existing owners and boundaries

| Concern | Canonical incumbent and required reuse |
| --- | --- |
| User persistence | Django's user manager and `management/apps.py` user-save receiver. A narrow user-factory `_create` hook can call `create_user`; do not store raw passwords through `objects.create`. |
| Profile and principal | `management.services.save_user_profile`, `ensure_human_principal`, and `shared.principal_port.principal_for_user`. User saves already reconcile these rows. Do not create a second profile or human principal with `RelatedFactory`. |
| Authentication proof | `live_session_credential`, the DRF authentication-reference fixture, and login-backend fixture in `tests/conftest.py`; `tests/_credential_helpers.py` for persisted native credentials. A user row alone is not session or service proof. |
| Authorization and tenancy | `shared.authorization`, `shared.identity_scope`, `workspaces.services`, and the scoped policy support in `tests/workspaces/policy_support.py`. A profile role, Django staff bit, account row, and policy grant are different facts. |
| Account structure | `workspaces.services.create_account`, `create_account_organization`, and `create_account_workspace` create structural defaults, audit records, and hierarchy publication. Use service-backed support for those outcomes, not a row factory pretending to reproduce them. |
| Range aggregate setup | `tests/_mission_control_fixtures.py` already joins CMS and Engine request/range records with native custody. Keep its orchestration separate from individual row factories; use those factories inside it when migrated. |
| CTF setup | `tests/ctf/conftest.py` has stored fixtures, unsaved builders, role setup, and `individual_event_scope`. `tests/ctf/factories.py` builds service-input dictionaries, not ORM objects. Keep those contracts distinct. |
| Model validation | `CTFBaseModel.save()` calls `full_clean()`; CTF event, challenge, participant, and flag models add semantic checks. CMS subnet saves use `SubnetSpec`. Preserve these entry points and model/database constraints. |
| Contracts and enums | Reuse `shared.enums`, `ctf.enums`, existing serializers, and `shared.contracts` parsers. Do not add factory DTOs, copied JSON schemas, or validation rules. |
| Errors and logs | Retain owning domain exceptions, `shared/api/errors.py`, `shared/errors.py`, `config/logging.py`, and `shared/contracts/log_sanitize.py`. Setup failures propagate normally; no factory exception hierarchy or broad catch-and-retry. |
| Isolation and services | Package-root `conftest.py` owns database lifecycle and PostgreSQL evidence. `tests/conftest.py` owns secret-cache resets and log propagation. Existing integration scripts own OpenFGA/Redis service postures. |

## Security and validation flow

The flow is synthetic test declarations → factory → normal manager/save → model and database checks → tested service/API.
Factories prepare state; they are neither input validation nor authorization boundaries.

| Layer the design encounters | Required behavior |
| --- | --- |
| Django startup and configuration | Preserve `tests/conftest.py` environment setup before Django initialization. Keep `config/_runtime_env.py`, `_database_settings.py`, and `_env_manifest.py` authoritative. No new environment binding or settings schema is needed. |
| User authentication | Use the configured user model and manager. Ordinary users remain unprivileged. Passwords are synthetic and hashed through Django; login tests retain explicit matching passwords. Preserve inactive and temporary-account denial cases. |
| Identity signals and invariants | Keep user-save signals enabled. `UserProfile` temporary-origin invariants and principal uniqueness remain enforced. Do not apply the library's signal-muting recipe to these factories. |
| Credential admission and policy | Reuse real session/admission helpers and existing explicit policy providers. Do not move an allow-all binding into a factory or root autouse fixture. Staff status and CTF group membership do not replace native policy authority. |
| Custody and scope shapes | Derive owner principals and account/organization/workspace references from the same supplied graph. Satisfy `CTFEvent` and CMS request scope checks, participant identity checks, and range ownership constraints. Do not assign arbitrary IDs at tenant boundaries. |
| Model validation and persistence | Keep `save()`, `clean()`, DB checks, uniqueness, immutable authority fields, and soft-delete managers intact. Do not use bulk insertion, raw SQL, or queryset updates to make invalid defaults save. |
| API/parser validation | Malformed request dictionaries must reach the real serializer/parser. A valid model factory must not repair, validate, or replace the input that a rejection test sends. |
| Secrets and encrypted fields | Reuse the settings-owned synthetic field-encryption key. Keep credentials and flags synthetic; preserve encryption and static-flag normalization tests. No cloud secret lookup, private pack data, or secret-file read belongs in a factory. |
| Host and external effects | Factories make local test DB writes only. They introduce no subprocess, token argument, network fetch, email send, task dispatch, or artifact upload. Explicit workflow fixtures retain existing transport-boundary doubles. |
| Error envelopes and observation | Setup errors remain test failures. Tested API failures still pass through the existing envelope and authored-message classification. Do not expose rejected credential values in logs, reprs, test IDs, or assertions. Formatting helpers do not remove secrets. |

The CTF conftest currently installs a local pre-save scope mapper and a post-save owner-relationship fixture.
Factories imported outside that subtree cannot rely on those fixtures running.
Create explicit scope data through reusable support; extract the existing helper only when a consumer needs it outside CTF.
Do not globalize the legacy signal mapper or its policy provider.
Raw row factories also do not prove that authorization publication has completed.

## Maintainability and extension seam

Factory declarations own only required setup defaults; model defaults remain with their model.
Use library `Sequence`, lazy attributes, `SubFactory`, and keyword overrides rather than random strings or custom dispatch logic.
Use `SelfAttribute` where related factories must inherit the same supplied owner or parent.
Create fresh JSON/list values per instance and timezone-aware timestamps at invocation time.
Derive end times from the supplied start time so freezing time or overriding a start does not invalidate defaults.

The extension seam is explicit related-object and field overrides.
Callers must be able to supply a user, event, request, or scope without an extra unrelated graph being created.
Child participant/team/challenge graphs must share the same event.
CMS and Engine rows must share the intended request identifier and custody without becoming one model concept.
Use a small named trait only for a repeated coherent state; do not model every possible workflow as factory traits.
Account kind and supplied scope are explicit variation points, not assumptions that every actor has a personal workspace.

Keep `build()` unsaved and free of database/service side effects, including lazy defaults and post-generation hooks.
The user factory's `create_user` hook applies only to creation; an unsaved build does not prove login/password behavior.
Do not combine that hook with `factory.django.Password`, which would hash the password twice.
Do not replace an existing database-free test with `.create()` merely to share setup.
Never query for a saved profile or principal from a build-only path.
Request `db` or the appropriate transaction marker for persisted setup; never unblock database access globally.

Keep service-input dictionaries separate from model constructors, especially challenge `flag` input versus separate `CTFFlag` rows.
No factory may silently create related flags, submissions, memberships, grants, or requests unless its explicit contract requires them.
Preserve empty-relationship assertions, exact counts, query counts, and service-under-test creation paths.
Factories arrange inputs; the real service or endpoint must still perform the action under test.

Use unique synthetic values without fixed primary keys or assertions tied to a sequence starting at zero.
Avoid `django_get_or_create` for ordinary rows: it can conceal duplicates and disregard changed attributes on an existing row.
Retain intentional natural-key lookups for migration-seeded groups and credential/OS types.
Never reset shared factory counters during a test or rely on cross-worker uniqueness in a shared database.

## Dependency and verification boundaries

Add the library only to the platform's existing `dev` dependency group and its local `uv.lock`.
Repository-root `pyproject.toml` deliberately excludes this Python 3.14 package from the workspace resolution.
Do not alter the root lock or other package manifests for this test-only dependency.
The platform Dockerfile exports with `--frozen --no-default-groups --no-dev`; preserve that runtime exclusion.

No runtime entry point or seed management command may acquire a factory import.

The library documents post-generation duplicate-save deprecation and `skip_postgeneration_save`.
Avoid implicit second saves; save actual post-generation modifications explicitly when necessary.
Do not suppress the package's `DeprecationWarning` errors to accommodate factory hooks.
See the [ORM reference](https://factoryboy.readthedocs.io/en/stable/orms.html) and
[changelog](https://factoryboy.readthedocs.io/en/stable/changelog.html).
Verify the selected release against Python 3.14 and Django 6.0 with the existing locked dependency and test checks.

Validation must preserve test collection, fixture dependencies, database-free behavior, and meaningful assertions in migrated modules.
Migrate ordinary model setup in touched tests to the factories, while keeping intentional invalid-state construction explicit.
Check signal-created identity rows, hashed passwords, caller overrides, shared graph identity, and duplicate-user isolation.
Negative cases must detect changed privilege defaults, mismatched scope, and invalid model data without factory repair.
These are useful fault mutations; they do not justify adding a mutation-testing platform.

Exercise representative modules together to detect order dependence, then retain existing CI coverage of all fixture consumers.
Removing module fixtures affects their consumers even when their test bodies do not change.

Reuse the platform's Ruff checks, repository-root ADR guard, and Import Linter for changed imports.
ADR-019 still forbids new first-party mock seams and growth of its patch baseline.
Preserve `db` versus transactional database behavior, xdist isolation, PostgreSQL marker evidence, and OpenFGA/Redis lanes.
SQLite success cannot establish PostgreSQL locking, deferred constraints, or transaction correctness.
Do not change warning filters, CI selection, coverage floors, or application validators to make migration easier.
Factory/support modules stay excluded from production coverage through the existing test-tree exclusion.

## Non-goals

This issue does not redesign production models, services, authorization, error handling, schemas, migrations, or deployment configuration.
It does not replace all ORM setup across the repository or remove explicit malformed-state and historical-migration fixtures.
Migration tests keep their historical app models rather than importing factories for current models.
It does not consolidate unrelated package suites, E2E seed commands, RAES pack fixtures, or cloud test harnesses.
It does not add a generic scenario builder, auto-generated fixtures, automatic policy grants, or global signal suppression.
