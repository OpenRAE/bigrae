# Remaining package imports: design (#2868)

Status: implementation design. Date: 2026-12-13.

This design records the decisions for issue #2868.
It builds on the [preflight guidance](remaining-package-imports-preflight-2868.md).
ADR-001 and ADR-004 supply the architecture.
The change extends ADR-001-R6 from CTF and CMS to the remaining platform packages and to the provisioner.

Platform paths are relative to `shifter/shifter_platform/`.
Provisioner paths are relative to `shifter/engine/provisioner/`.

## Scope

| Runtime | Packages |
| --- | --- |
| Platform | `shared`, `config`, `mission_control`, `workspaces`, `management` |
| Provisioner | Every package and module outside `tests/` |

The issue also names `model_broker`.
That package was removed by #2909 (ADR-068), so it is not in scope.
Test trees are not in scope.
The issue counts are production counts, and the existing Engine, CTF, and CMS checks also exclude tests.

## Decisions

1. All imports in the scoped packages are at module level, migrations included.
   Ruff rule `PLC0415` enforces this in CI.
2. The scoped packages have no runtime import cycle.
   The existing `acyclic_runtime_imports` Import Linter contract enforces this for both runtimes.
3. An `apps.py` module keeps a `ready()` import only when that import loads Django models.
   Django imports the AppConfig module before the model registry is ready.
   Each such file has an entry in `docs/adr/exceptions.yaml`, as `engine/apps.py` has.
   Other imports in these files move to module level.
   The maintainer accepted this on 2026-12-13.
   The excepted files are `config/apps.py`, `management/apps.py`, `shared/apps.py`, and `workspaces/apps.py`.
   A fresh `manage.py check` fails with `AppRegistryNotReady` when one of their remaining imports moves to module level.
4. The GCP SDKs are base dependencies of the platform and the provisioner.
   The former `gcp` extra moves into `[project] dependencies`.
   Both images already installed the extra, so the image dependency set does not change.
   CI and development environments now install the same set as the images.
   Provider adapters and SDKs are imported at module level.
   `cloud.gcp.base.import_google_module` is removed; callers import the SDK directly.
   The maintainer accepted this on 2026-12-13.
5. Importing the provisioner `config` or `cloud` package can load provider SDKs.
   `tests/cloud/test_provider_imports.py` keeps the resolver identity check and the fresh-process import in both orders.
   It no longer asserts that `boto3` and Secret Manager stay unloaded.
6. Every importable provisioner module is in a package.
   Grimp builds graphs only from packages, so a flat module is outside the cycle check.
   `main.py` stays flat because the image runs it as the entry point.
   Other flat modules move into the package that owns their responsibility.
   An Import Linter contract forbids imports of `main`.
7. Product behavior does not change.
   Function bodies, signatures, transactions, lock order, logger levels, and messages stay the same.
   Module locations, import statements, and dependency declarations change.
   Moved platform code keeps its previous logger name.
   Moved provisioner code logs under its new module name; no configuration selects a provisioner logger by name.
8. `shared.aws_web_identity` imports `jwt` directly, so PyJWT is a declared platform dependency.

## Architecture

### Import placement

A module imports the defining module of a name inside its own package.
A module imports the public facade of another layer, as ADR-001 requires.
Importing a submodule also runs every ancestor package `__init__`.
So a cycle check must count package initializers, not only explicit imports.

### Cycle removal method

The change uses these methods only:

- Import a name from the module that defines it, not from a module that re-exports it.
- Move a function, class, or constant to the lowest module that its callers and its own dependencies permit.
- Split a module when its low declarations and its high orchestration have different callers.
- Keep one definition of each class, so class identity and `isinstance` checks do not change.

The change does not add registries, lazy proxies, `__getattr__` loaders, dynamic imports, or dependency containers.
`TYPE_CHECKING` imports stay type-only; a runtime dependency does not move there to avoid the check.

### Observed cycles

The baseline runtime graph has these cycles.
The implementation records the module moves that remove each cycle in the table below.

| Runtime | Cycle members |
| --- | --- |
| Platform | `shared.audit` modules and `shared.models` |
| Platform | `shared.cloud` and the AWS and GCP task runners |
| Platform | `shared.cloud.preparation_installation` and `preparation_policy` |
| Platform | `shared.raes.trial_archive` modules |
| Platform | `management.models`, `principals`, and `session_backend` |
| Platform | `management.services`, `temporary_accounts`, and `password_reset` |
| Platform | `workspaces.services` and `workspaces.policy_admin` |
| Platform | `workspaces.services._account` and `_hierarchy_publication` |
| Platform | Mission Control Guacamole session, builders, bootstrap, and authority |
| Provisioner | 40 modules in `config`, `cloud`, `db`, `ngfw`, `gdc`, `gcp`, `terraform_base`, `executors`, and `state_helpers` |
| Provisioner | `range_ops` and three of its modules |
| Provisioner | `realization.range` and three `realization.gcp.activation` modules |
| Provisioner | `realization.gcp.apply` and `activation.existing_cell` |
| Provisioner | `gdc.scenario_pods` modules |
| Provisioner | `components.network` modules |

### Module changes

Platform:

| Change | Reason |
| --- | --- |
| `PROVISIONER_CONTAINER_NAME` moves to `shared.cloud.types`; `shared.cloud` re-exports it | The task runners imported it from the factory package, which imports the runners |
| `shared.cloud` imports every AWS and GCP adapter at module level | Decision 4; clients are still created in the factory functions |
| New `shared.cloud.preparation_installation_spec` holds `SECRET_ENV`, `PreparationInstallation`, and `_resource` | Rendering and CEL admission policy both use the installation shape |
| `verify_audit_chain` and `_verify_row` move from `shared.audit.integrity` to `shared.audit_adapter` | Chain verification reads `AuditLog`; `integrity` keeps only the hash rules |
| `shared.audit` stops re-exporting `shared.audit.query`; callers import the query module | `config.apps` imports `shared.audit` during app discovery, so the package must not load models |
| `shared.models` imports the audit vocabulary from `shared.audit.vocabulary` | The package initializer imported the model module back |
| New `shared.raes.trial_archive_identity` holds the archive limits, seals, `TrialArchiveIdentity`, and the bounded JSON helper | Readers and record validation share these declarations |
| `import_google_module` and the importlib Kubernetes loader are removed | Decision 4 |
| `management.session_backend.SessionStore` moves to `management.models` beside `PrincipalSession` | The model and the store refer to each other; Django's session engine example keeps both in one module. The signing salt uses `__qualname__`, so signatures do not change |
| `principal_for_user` and its helpers move from `management.principals` to `management.models` | `SessionStore` needs them, and they need only `Principal` |
| New `management.user_profiles` holds the user-profile helpers | Recovery and temporary-account modules called them through the service facade |
| `management.password_reset` and `lifecycle` import `AuditContext` from `management.audit_context` | Each module imports the defining module |
| `workspaces.policy_admin` moves to `workspaces.services._policy_admin` | A service submodule import ran the facade, which imported `policy_admin` again |
| `workspaces.services._hierarchy_publication` imports `AccountScopeError` from `_account_views` | `_account` only re-exported it |
| New `mission_control._guacamole_bootstrap_failure` holds `BootstrapFailure` and its status helpers | Builders, binding, bootstrap, and the API share one class |
| New `mission_control._guacamole_client_binding` holds the Guacamole client binding | Client construction sits below session orchestration and authority renewal |

Provisioner:

| Change | Reason |
| --- | --- |
| `log_redact.py` and `logging_config.py` move to `utils` | Only `main.py` stays flat |
| `events.py` moves to `db.status` | The status values are the values that `db.core.update_range_status` writes |
| `state_helpers.py` moves to `db.state`; `_should_promote_dc_at_runtime` moves to `instances.dc_setup` | `db.core` consumes the state shaping; `dc_setup` is the only caller of the DC gate |
| `subnet_allocation.py` moves to `components.network.subnet_allocation` | That package owns range subnet reservation |
| New `db.connection` holds `get_db_connection` and its TLS and proxy helpers | Connection acquisition sits below state writes and result appends |
| `get_range_from_db` moves from `config._range` to `db.core` | `config` stops loading from the database |
| `update_ngfw_attachment_state` moves from `ngfw.runtime` to `db.ngfw` | It is a database write |
| `get_network_inventory` moves from `cloud` to `cloud.network_inventory` | The GCP inventory reads `config`, which uses the `cloud` factories |
| `ngfw/__init__.py` exports nothing; callers import `ngfw.provisioning`, `ngfw.runtime`, and `ngfw.runtime_ops` | The facade loaded NGFW lifecycle code on every `ngfw.*` import |
| The NGFW operation plan loader maps names to imported plan classes | It used `importlib` |
| `realize_access_on_existing_cell` moves to `realization.gcp.activation.existing_cell`; `default_activation_ops` moves to `activation.gce_ops`; `realization.range.members` moves to `realization.members` | Removes the realization cycles |
| The range backend protocols and binding checks move from `realization.range` to `realization.backend_interface`; the composition root imports each backend at module level | The GCE and EC2 backends no longer import `realization.range`, whose package imports the lifecycle that selects them |
| `terraform_base._run_init_in_staged_workspace` moves to `terraform_base._run` | It calls `run_terraform` |
| The `range_ops`, `terraform_base`, `gdc.scenario_pods`, and `components.network` submodules import defining modules; the facades keep only names that callers use | The package initializers were in the cycles |
| `cloud.gcp.base.import_google_module` is removed | Decision 4 |

### Test patch targets

Tests patch a name where the code under test looks it up ([`unittest.mock`, "Where to patch"](https://docs.python.org/3/library/unittest.mock.html#where-to-patch)).
When an import moves to module level, the consumer module owns the patched name.
Tests that patched the defining module change to the consumer module.
A test that replaces an external library patches the library attribute that the consumer reads at call time (ADR-019-R1).
For this, `shared.email` calls Django mail and the template loader through their modules.

## Systems security engineering

The change moves code between modules and changes dependency declarations.
It does not change a trust boundary, a data store, or an external entity.
It changes one security control, which the security review found in a touched module.

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Authentication and authorization ports | A binding moves out of startup, so a port runs unbound or with a default | `ready()` keeps every bind call in the same order; unbound ports still fail closed | Existing credential, principal, and authorization tests; fresh-process `manage.py check` |
| Startup availability | A module-level import loads models before the registry is ready | Model-loading imports stay in `ready()` under a recorded exception | Fresh-process `manage.py check`; clean-checkout startup test |
| Secrets and credentials | Module-level code creates a provider client or reads a secret at import | Module bodies stay declarations; clients are created in functions as before | Review of moved module bodies; provider factory tests |
| Supply chain | CI tests a dependency set that differs from the images | The GCP SDKs are base dependencies, locked and hash-pinned in `uv.lock` | `uv lock --check`; image Dockerfile tests |
| Error identity | A duplicated exception class escapes a handler | Each moved class has one definition | Existing error mapping and classification tests |
| Log redaction | A moved module changes its logger name and a filter stops applying | Redaction is applied by handler, not by logger name; moved loggers keep their messages | Existing redaction and logging tests |
| Guest SSH key and setup input on the GDC range runner | The pod-exec request or the runner process arguments expose the key or a password | The key, `known_hosts`, and each command script go through exec stdin into private runner files. The exec command holds only a path and a byte count | `tests/test_range_pod_ssh_executor.py` secret-transport tests |

Residual risk: a test that patched a moved name can pass without effect.
Targeted test runs exercise each changed patch target, and CI runs the full suites.

Residual risk: provider SDKs load in every process, so start time and memory increase.
[PEP 810](https://peps.python.org/pep-0810/) explicit lazy imports can reduce this when the runtimes reach Python 3.15.

## Data flows

The import refactor changes no data flow.
Processes, stores, external entities, named flows, and trust boundaries stay the same.
The [Django-free contracts design](django-free-contracts-design-2869.md) remains the data flow reference for the provisioner boundary.
The existing feature designs remain the data flow references for the platform packages.

## Policy and architecture as code

| File | Change |
| --- | --- |
| Platform `pyproject.toml` | Move the `gcp` extra into dependencies; declare PyJWT; apply `PLC0415` to CMS and the scoped packages; ignore it for each excepted `apps.py` |
| Provisioner `pyproject.toml` | Move the `gcp` extra into dependencies; select `PLC0415`; ignore it under `tests/`; add `import-linter` to the dev group |
| Both `Dockerfile` files | Remove `--extra gcp` from `uv export` |
| Repository-root `.importlinter` | Add the scoped platform packages to the runtime cycle contract |
| Provisioner `.importlinter` | Runtime cycle contract over every provisioner package; forbid imports of `main` |
| Repository-root `.github/workflows/_quality.yml` | Run the isolated `PLC0415` checks and the provisioner Import Linter contracts |
| Repository-root `.github/quality-path-filters.yaml` | Run the provisioner checks when the shared contract type changes |
| Repository-root `docs/adr/index.yaml` | Extend ADR-001-R6 to the scoped packages and the provisioner |
| Repository-root `docs/adr/exceptions.yaml` | One entry for each `apps.py` that keeps a `ready()` import; one ADR-019-R1 entry for the renamed patch-target baseline keys |
| `scripts/adr_guard/boundary_mock_baseline.json` | Rename the provisioner patch-target keys to the consumer modules; keep each file's count |
| `scripts/adr_guard` boundary-mock check | Infer first-party roots only from top-level packages and modules, so a patch on an external library such as `kubernetes` passes |
| Repository-root `docs/technical/dev/adr-enforcement.md` | Describe the new checks |

The isolated CI check reads no configuration file and ignores `noqa` comments.
So CI checks migrations and every line, and the `apps.py` exceptions are explicit on the command.

## References

- [PEP 8 imports](https://peps.python.org/pep-0008/#imports)
- [Ruff PLC0415](https://docs.astral.sh/ruff/rules/import-outside-top-level/)
- [Django applications, initialization process](https://docs.djangoproject.com/en/6.0/ref/applications/#initialization-process)
- [Import Linter contract types](https://import-linter.readthedocs.io/en/v2.11/contract_types/)
- [PEP 810 explicit lazy imports](https://peps.python.org/pep-0810/)
- [unittest.mock, where to patch](https://docs.python.org/3/library/unittest.mock.html#where-to-patch)
