# Remaining package imports: architecture preflight (#2868)

Architecture explanation for contributors, 2026-12-13.
Inspected revision: `15caa5e7d`, branch `2868-module-level-imports`.
[Issue #2868](https://github.com/OpenRAE/bigrae/issues/2868) is the scope record; it names no requirement UID.
This note records design constraints, not an implementation plan or delivery evidence.
It establishes no policy exception.

## Scope and acceptance risks

The outcome is module-level imports, no runtime import cycles, and CI enforcement without product behavior changes.
Platform paths below start at `shifter/shifter_platform/`.
Provisioner paths start at repository-root `shifter/engine/provisioner/`.

The current platform scope is `shared`, `config`, `mission_control`, `workspaces`, and `management`.
The provisioner is a separate runtime with its own top-level `config` and `cloud` packages.
`model_broker` is absent following #2909; do not restore it or its isolation contract.
The issue's import counts describe an older tree.

An isolated Ruff sweep currently finds 740 provisioner violations, including 597 under `tests/` and 143 outside it.
Confirm whether the provisioner test tree belongs to the ban; its tests deliberately import modules after environment setup or monkeypatching.
Do not silently expand the production refactor into a test-framework rewrite or introduce an unapproved test exclusion.

Two acceptance conflicts need an explicit disposition before implementation claims strict compliance:

- `shared/apps.py`, `config/apps.py`, `workspaces/apps.py`, and `management/apps.py` import model-dependent code inside `ready()`.
  Django loads app configuration before models and calls `ready()` after model loading.
  Moving these imports unchanged to module level breaks startup.
  The existing Engine exception in `docs/adr/exceptions.yaml` applies only to `engine/apps.py`.
  Prefer dependencies that are safe during app discovery and existing Django model/signal lookup APIs where they actually suffice.
  Otherwise, the maintainer must reconcile strict zero imports with narrowly documented startup exceptions.
  Do not assume approval, exempt whole apps, or replace these imports with hidden dynamic loads.
- Provisioner `tests/cloud/test_provider_imports.py` requires fresh `config` and `cloud` imports to leave `boto3` and Secret Manager unloaded.
  Provider factories currently defer imports, and GCP SDKs are optional extras.
  Module-level SDK imports can change supported dependency profiles and that explicit test contract.
  Preserve runtime client laziness; distinguish loading an SDK from constructing a client or fetching credentials.
  Any necessary change to the SDK-loading contract needs an explicit disposition, rather than a silently weakened assertion.

The [Django initialization reference](https://docs.djangoproject.com/en/6.0/ref/applications/#initialization-process) explains the startup restriction.
The [existing Engine design](engine-import-design-2865.md) records its approved exception.

## Dependency ownership

ADR-001 and `scripts/check_layer_imports/layer_imports.yaml` remain authoritative.
`shared` owns neutral contracts and cross-cutting primitives; it must not import domain or composition packages.
`config` composes public services and binds existing ports; it must not import domain models or private services.
Management and workspaces own their state and expose their public services to other layers.
Mission Control keeps its sanctioned CMS lifecycle and Engine data-plane service boundaries, including the per-symbol Engine allowlist.
An import refactor does not authorize a new cross-layer edge or a pass-through service that only disguises one.

Inside an owning package, import the defining leaf rather than its aggregate facade.
An import of a deep submodule still executes its ancestor `__init__.py` files.
Removing a direct facade import alone therefore does not remove every cycle.
Move shared declarations or small helpers downward only when their dependencies permit it.
Do not move orchestration, ORM access, or provider selection into a neutral contract to break a cycle.
Preserve external facade names and exact object identities where compatibility callers or migrations require them.

The [Django-free contracts design](django-free-contracts-design-2869.md) defines the worker boundary.
`shared/__init__.py` and `shared/contracts/__init__.py` stay inert.
`shared.contracts` remains free of direct and transitive Django and DRF dependencies.
Keep its existing compatibility re-exports; do not create another contract package or duplicate classes.
RAES authoring/runtime tooling remains confined to `shared.raes` under ADR-031.

### Observed cycle risks

The existing runtime graph helper found nine platform cycle components, excluding `TYPE_CHECKING` edges and including implicit package initialization.
The table names their owners and the boundary each refactor must preserve.
It is a diagnostic inventory, not a prescribed module layout.

| Existing component | Boundary to preserve |
| --- | --- |
| `shared.audit`, attribution, integrity, policy, query, and `shared.models` | Audit contracts, writer port, and vocabulary stay below ORM persistence and authorized reads. Models must not import an aggregate that imports those models. |
| `shared.cloud` and both provider task runners | Task-runner constants and types belong below provider factories; adapters currently import `PROVISIONER_CONTAINER_NAME` from the factory facade. |
| `shared.cloud.preparation_installation` and `preparation_policy` | Installation shape and resource construction stay below rendering and CEL admission policy. Never duplicate `PreparationInstallation` to break this cycle. |
| `shared.raes.trial_archive`, JSONL, record validation, and the trial-record adapter | Archive identities, errors, and bounded JSON helpers stay below readers and record validation. Keep one parser and validation order. |
| `management.models`, `principals`, and `session_backend` | `PrincipalSession` and the Django `SessionStore` extension keep one identity. Preserve signing, expiry, revocation, key cycling, and immutable principal binding. |
| `management.services`, `temporary_accounts`, and `password_reset` | Internal helpers use their defining owner; recovery and temporary-account policy must not call their own service facade. |
| `workspaces.services` and `workspaces.policy_admin` | Read-only admin composition must not become a dependency of core tenancy services. Preserve the existing public admin-registration seam and authorization. |
| `workspaces.services._account` and `_hierarchy_publication` | Account errors and result declarations sit below creation/publication orchestration. Preserve SQL staging, relationship publication, readback, and reconciliation. |
| Mission Control Guacamole session, builders, bootstrap, and authority modules | Client construction sits below session orchestration and authority renewal. Preserve queue bounds, credential rechecks, retained authority, and teardown. |

A separate provisioner graph found a 39-module cycle joining `config`, `cloud`, `db`, NGFW, GDC, and Terraform packages.
Smaller provisioner components join range operations, network allocation, scenario Pods, activation/claimant access, and GCP apply/existing-cell realization.
These observations use package roots; they are not proof that every standalone script is cycle-free.

`db.appends` explicitly defers `db.core.get_db_connection` because `db.core` re-exports append helpers.
Keep connection acquisition below both state writing and result appends, rather than introducing a callback registry.
Provisioner `config` must not become a gateway to DB loading and orchestration from low-level provider modules.
Do not merge the portal and provisioner packages that happen to share the name `config`.

## Cross-cutting gates and invariants

The import graph changes; runtime flows and trust boundaries remain the same.
HTTP/WebSocket proof enters the existing credential and authorization gates, then owning services and persistence.
Authorized operation inputs pass through dispatch to the worker; validated results return through the existing result inbox and applier.
Build-time copies of shared contracts are a separate boundary that a portal-only test cannot qualify.

| Layer and canonical incumbents | Required invariant |
| --- | --- |
| Authentication and authorization: `shared.credentials`, `shared.principal_port`, `shared.authorization`, `shared.api.principals`; `config` session, socket, service-identity, and credential-reference adapters | Preserve live principal/credential resolution, issuer/audience checks, credential ceilings, revocation, scope ancestry, and fail-closed provider behavior. Keep the existing binding functions in startup composition; no permissive fallback or second identity resolver. |
| Startup: the four scoped `apps.py` files; `config.settings`, `_logging_config.py`, `logging.py`, ASGI/WSGI and routing | Settings/logging and app discovery must not pull in models early, recurse through settings, query SQL, initialize Firebase/cloud clients, or start threads. Keep binding and signal effects at the existing lifecycle phase and retain idempotent registration. |
| Configuration: `shifter/installation/{registry,loader,contract}.py`, backend settings; portal `config/_runtime_env.py`, `_product_env.py`, `_env_manifest.py`, `env-manifest.json`; provisioner `cloud/provider.py`, `config/_env.py` | Reuse the backend registry and capability checks, closed settings, secret-reference grammars, existing defaults, and environment parsers. Unsupported capabilities still fail closed. No new setting or environment key is needed. Moving readers can affect the environment manifest's static extraction. |
| Schemas and parsers: `shared.contracts.schemas`, `persisted_envelope`, `operation_envelope`, `operation_results`, `raes.operation_input`, and `shared.raes.json_ingress` | Preserve schema slugs, versions, canonical digests, bounded JSON parsing, rejected fields, and validation ordering. `schemas/__init__.py` rebuilds Pydantic forward references; annotation-only imports cannot satisfy runtime schema resolution. Reuse SDK `ClosedModel` where already used; do not replace all existing schemas with a new base class. |
| Secret transport: `shared.cloud.types.TaskRunner`, `sensitive_env.split_env`, Kubernetes `_job_manifest.py`, `_run_task_flow.py`, and `_secrets.py` | Task environment overrides remain `dict[str, str]`. Sensitive values use the existing ephemeral Secret and `secretKeyRef` path, including cleanup and ownership reconciliation. Keep secret references distinct from material; do not serialize model objects directly into environment entries. |
| Host/OS exposure: provisioner `main.py`, `terraform_base/_run.py`, `_workspace.py`, and existing SSH/secret clients | CLI arguments keep non-secret operation identifiers. No token, password, signed URL, or private key moves into process argv, shell interpolation, logs, or plaintext Job fields. Preserve private workspace permissions, state handling, cleanup, and non-root/read-only image constraints. |
| Errors and observability: `shared.contracts.exceptions`, `shared.contracts.cloud.exceptions`, `shared.api.errors`, `shared.errors`, `shared.log_sanitize`; provisioner `log_redact.py`, `logging_config.py` | Retain exception class identity, error codes, retry classification, public error envelopes, authored messages, redaction, request attribution, and logger routing. Never expose raw Pydantic/provider exceptions or payloads. New module paths can change `logging.getLogger(__name__)` output and configured filters. |
| Persistence and audit: owning Django models/services, `shared.audit` and `shared.audit_adapter`; provisioner `db/core.py`, `db/operation_input.py`, `db/appends.py` | Preserve locks, transactions, immutable inputs, operation generation fencing, and audit atomicity. Keep append-only worker privileges, authoritative fail-hard result writes, best-effort shadow behavior, and idempotent identities. Import organization must not change result ownership or introduce a second repository layer. |
| Runtime distribution: provisioner, portal, preparation-worker, and GCP-deployer Dockerfiles and `.dockerignore` files; installation `canonical_*` package links | Every newly eager transitive dependency must exist in each actual consumer image. The provisioner copies only `shared/__init__.py` and `shared/contracts`. Preparation copies an even smaller explicit set. Installation bundles selected contract families. Preserve Python 3.12 compatibility for worker consumers despite portal Python 3.14. |

The concrete data-flow references remain the existing feature designs and the Django-free contracts design.
No new network flow, identity, persistence store, or secret-delivery mechanism is justified.
Private pack content and executable adapters remain in their owning repositories and isolated worker boundary.

## Enforcement, testing, and extensibility

Build on these existing owners rather than adding a second import scanner:

- Repository-root `ruff.toml` supplies shared lint policy.
  Package `pyproject.toml` files supply differences.
  The platform currently selects `PLC0415` with a negated `!cms/**` ignore; adding another ignore can accidentally suppress another package.
  Keep the isolated CI check authoritative over complete scoped directories, including migrations and `noqa` lines.
  `PLC0415` also checks class-local imports; function counts alone do not describe its full scope.
- Repository-root `.importlinter` and platform `scripts/import_contracts.py` own the runtime cycle algorithm.
  Reuse `acyclic_runtime_imports`, its configurable root/container lists, and its package-initializer treatment.
  Count cycles that cross scoped package boundaries, not only cycles wholly inside one directory.
  Legitimate `TYPE_CHECKING` imports remain type-only; do not move runtime dependencies there to evade a check.
- The provisioner needs its own runtime graph context because its import names overlap the portal.
  Cover its actual package roots, entry scripts, and top-level helper modules; a graph built only as `shifter.engine.provisioner` misses runtime aliases.
  Installed Grimp rejects flat roots such as `main`, `state_helpers`, and `subnet_allocation` with `NotATopLevelModule`.
  Root-list changes alone therefore cannot qualify the whole provisioner.
  Do not present the portal's green import check as provisioner evidence.
- `.github/workflows/_quality.yml` owns platform/provisioner lint and architecture jobs.
  `.github/quality-path-filters.yaml` owns job selection and shared-consumer coverage; provisioner-only edits must activate the provisioner cycle check.
  `.pre-commit-config.yaml` owns local hook scope, and `sonar-project.properties` owns analysis scope.
  Document enforcement changes in ADR-001's registry and `docs/technical/dev/adr-enforcement.md` together.
  Any approved exception needs an owner and expiry in `docs/adr/exceptions.yaml`.

The next package or backend must fit existing seams.
Cycle-check roots and containers belong in configuration, not a new hardcoded scanner branch.
The graph-discovery boundary must represent flat provisioner modules under their actual runtime names while reusing the existing cycle algorithm.
Prefer supported tool discovery or existing import-extraction code; do not add another cycle algorithm or a synthetic runtime import hook.

Provider variation stays behind `installation.registry`, `BackendCapability`, existing cloud protocols/factories, and injected client factories.
Keep the existing `import_google_module` boundary for genuine optional SDK loading; do not generalize it into a domain-code loader.
Existing credential, audit, file-input, and authorization bind functions remain the composition seams.
No dependency container, universal registry, lazy facade proxy, or generic workflow framework is needed.

Behavior evidence must include fresh-process startup and imports in both orders; populated `sys.modules` can conceal cycles.
Cover deployed dependency profiles, not only the development environment with every extra installed.
Reuse `tests/platform/test_import_contracts.py`, provider import tests, schema/persistence tests, audit tests, and existing credential and tenancy tests.
Provisioner operation-input/result, wire-contract, lifecycle-entry, cleanup, and redaction tests cover the worker boundaries.

Verify negative cases as well as successful calls, especially expired authority and rejected operation generations.
Tests must patch where the consumer now looks up a symbol, while retaining external behavior assertions.
ADR-019's internal-mock ratchet does not authorize facade callbacks or increased allowances to preserve old mocks.
Mutation checks apply to any changed validation/classification behavior; relocation alone supplies no useful mutation target.

Required delivery checks remain ADR guard, platform Import Linter, package Ruff/format/type checks, and affected behavioral tests.
Run `actionlint` if workflows change; native Terraform/Helm checks apply only if those artifacts change.
Keep full suites in their existing CI lanes, with no weakened coverage, exclusions, or allow-failure steps.

## Non-goals

This issue does not redesign authentication, authorization, audit, tenancy, persistence, lifecycle workflows, or error envelopes.
It does not change schema versions, database state, provider selection, credentials, command syntax, retries, or cloud resource ownership.
It adds no replacement broker, backend support, dependency upgrade, plugin installation mechanism, or deployment.
Avoid wildcard exports, `sys.modules` aliases, `__getattr__` loaders, swallowed `ImportError`, and `importlib` rewrites that merely conceal cycles.
Do not merge unrelated responsibilities into large helpers to reduce the number of cycles.
Retain compatibility only where a real caller, migration, serialized identity, or published contract requires it.
