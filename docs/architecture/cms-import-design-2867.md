# CMS import structure: design (#2867)

Status: implementation design. Date: 2026-11-29.

This design records the decisions for issue #2867.
It builds on the [preflight guidance](cms-imports-preflight-2867.md).
ADR-001 and ADR-004 supply the architecture.
The change extends ADR-001-R6 from CTF to CMS.

Paths are relative to `shifter/shifter_platform/` unless marked as repository-root paths.

## Decisions

1. All `cms` imports are at module level.
   Ruff rule `PLC0415` enforces this for `cms/**`.
   The platform `pyproject.toml` selects the rule for general lint.
   CI checks the entire package, including migrations and lines with `noqa` comments.
   The maintainer selected this mechanism on 2026-11-29.
2. The `cms` package has no import cycle.
   Import Linter contracts enforce this in CI.
3. The root package `cms/__init__.py` exports nothing.
   `cms.services` is the public interface (ADR-001).
   No product code used the root exports.
   The maintainer authorized their removal on 2026-11-29.
4. The import refactor preserves product behavior.
   Interactive range commands use the existing principal-authorized lifecycle service.

## Architecture

The CMS is a set of layered modules and packages.
A module imports only modules in lower layers.
Importing a submodule also runs its package `__init__`.
The `cms.services` facade imports every service module.
So the layering must hold at package level, not only at module level.

| Layer | Modules | Contents |
| --- | --- | --- |
| Leaf | `cms.exceptions`, `cms.credential_encryption`, `cms.signals` | Errors, field encryption, and signal objects |
| Models | `cms.models` | Django models and choices |
| Content authority | `cms.content_authority` | Content scope resolution and authorization checks |
| Catalog | `cms.scenarios`, `cms.assets` | Pack validation, registry, realizability, and file checks |
| RAES ports | `cms.raes` | Feature artifact and validation ports for `shared.raes` |
| Services | `cms.services` private modules | Domain operations, layered inside the package |
| Facade | `cms.services` | Public service names |
| Entry points | `cms.api`, `cms.scenario_editor`, `cms.handlers`, `cms.management`, `cms.admin` | HTTP views, editor operations, event handlers, commands, and admin |

```mermaid
flowchart BT
  leaf[Leaf: exceptions, credential_encryption, signals]
  models[cms.models]
  authority[cms.content_authority]
  catalog[Catalog: cms.scenarios, cms.assets]
  ports[cms.raes]
  svc[cms.services private modules]
  facade[cms.services facade]
  entry[Entry points: api, scenario_editor, handlers, management, admin]
  models --> leaf
  authority --> models
  catalog --> authority
  ports --> catalog
  svc --> ports
  facade --> svc
  entry --> facade
```

The arrows show the import direction.
CMS also imports the `engine.services`, `management.services`, and `workspaces.services` facades and `shared`.
None of those packages imports CMS, so no cycle leaves the package.

### Cycle removal method

The baseline graph has one large cycle and nine small cycles.
Some small cycles exist only through `TYPE_CHECKING` imports.
The runtime contract excludes these imports.
The large cycle joins the service facade, content authority, inbox registration, RAES dispatch, and range launch.
Each small cycle joins a legacy or wrapper module to a scoped module that reuses its helpers.

The change uses these methods only:

- Import a name from the module that defines it, not from a module that re-exports it.
- Move a function, class, or value to the lowest module that its callers and its own dependencies permit.
- Move a module into the layer of its dependencies when every dependency is in a higher layer.
- Keep the old module as the owner of its high functions and its existing name.

The change does not add registries, lazy proxies, dynamic imports, or dependency containers.

### Module changes

| Change | Reason |
| --- | --- |
| `cms.services._content_authority` moves to `cms.content_authority` | Catalog modules and services both call it; it depends only on models, workspaces, and shared |
| `cms.raes.dispatch` moves to `cms.services._raes_dispatch_port` | The dispatch port calls launch, fence, and runtime-file services |
| `cms.scenarios.inbox` merges into `cms.services._inbox_catalog` | Registration calls pack registration and publication services; the manifest data stays under `cms/scenarios/inbox_packs` |
| Service modules stop importing the `cms.services` facade | A facade back-edge is a cycle; those consumers import the engine and shared names directly |
| Late-bound wrappers and `_range_destroy_dispatch` are removed | They existed only so that tests could patch facade names; no test or caller used them |
| Launch modules import `revalidate_scoped_launch` and the source launch helpers from `_scoped_launch_source` | `_scoped_range_launch` only re-exported them, and the re-export closed the launch cycle |
| The RAES adapter check moves from `_raes_range_create` to `_range_backend_admission` | Both launch paths call it before reservation |
| `cms.services.publish_experiment_export` comes from `_trial_archive_exports` | The `_trial_archives` wrapper only delegated to it |
| `PackRegistrationAdmission` moves to `_pack_registration_custody` | It holds custody evidence; the types module then depends on no service module |
| The root `cms.__getattr__` and `__all__` are removed | The lazy root lookup is a function-local import of the facade |

The stack smoke check reads the shipped manifest through `cms.services.load_inbox_manifest`.

New lower modules hold helpers that two callers share:

| New module | Contents | Callers |
| --- | --- | --- |
| `cms.scenarios.source_entries` | Source launchability and catalog entry projection | `registry`, `scoped_registry`, `_scoped_launch_source` |
| `cms.scenario_editor._publication` | Publication realizability gate | `_metadata`, `_scoped_metadata` |
| `cms.services._file_asset_records` | Named file records, storage accounting, and installation | `_file_assets`, `_scoped_uploads`, `_scoped_agents` |
| `cms.services._ngfw_context` | NGFW projection and name validation | `_ngfws`, `_scoped_devices`, `_scoped_device_create` |
| `cms.services._range_lifecycle_ops` | Pause and resume facts and the capability check | `_scoped_range_lifecycle` |
| `cms.services._range_scope_records` | Rebind records and the locked range lookup | `_range_workspace_admin`, `_scoped_range_scope`, `_policy_range_scope` |

Moved functions retain their logger names, levels, and messages.
Each moved class keeps one identity.

### Test patch targets

Tests patch a name where the code under test looks it up.
This follows the `unittest.mock` "Where to patch" rule.
When an import moves to module level, the consumer module owns the patched name.
Tests that patched the facade or the defining module change to the consumer module.

## Systems security engineering

The change moves code between modules.
It does not change a trust boundary, a data store, an external entity, or a control.

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Content and range authorization | A moved check stops running before an effect | Content scope checks move unchanged; callers call them in the same order | Existing principal content, range authority, upload, and device tests pass |
| Launch authorization | A moved revalidation stops running before dispatch | The dispatch port calls the same source revalidation, fence, and runtime-file checks | Existing scoped launch, warm claim, and dispatch tests pass |
| Secrets and credentials | Import-time code reads a secret or builds a provider client | Module-level code stays declarations only; no new import-time call | Review of moved module bodies; Django startup check |
| Startup availability | A model import runs before the registry is ready | The root package exports nothing; models import only lower layers | Fresh-process `manage.py check` and the clean-checkout startup test pass |
| Error identity | A duplicated exception escapes a handler | Each moved class has one definition; callers import it from its owner | Existing error mapping tests pass |

Residual risk: a test that patched a moved name can pass without effect.
The targeted test runs exercise each changed patch target.
CI runs the full suite.

## Data flows

The import refactor changes no data flows.
Processes, stores, external entities, and named flows stay the same.
The launch, dispatch, upload, and pack registration flows keep their order and transactions.
The existing CMS feature designs remain the data flow references.

Interactive pause, resume, cancel, and destroy require a live principal credential.
The portal and CTF use the existing scoped service to commit Engine status, a launch intent, and CMS status together.
The Engine result applier owns runtime status.
CMS locks its range and verifies the current Engine status against the exact committed notification before it updates the CMS record.
Reconciliation locks the same records before it reads Engine status.
Both paths recover the Engine range ID and record failed teardown on soft-deleted ranges.

The validation commands and lease worker retain a cleanup path for ranges without principal custody.
Their cleanup commits CMS status, Engine status, and a launch intent in one transaction.
If the provisioner cannot reserve an intent, the range stays eligible for a retry.
Retirement requires migrating the validation commands and draining the older ranges before rollout.

## Policy and architecture as code

| File | Change |
| --- | --- |
| `pyproject.toml` | Select `PLC0415`; ignore it outside `cms/**` |
| Repository-root `.importlinter` | Use the existing `acyclic_runtime_imports` contract for CMS. Forbid back-edges to `cms`, `cms.services`, `cms.models`, and `cms.handlers`. |
| Repository-root `docs/adr/index.yaml` | Extend ADR-001-R6 to CMS |
| Repository-root `docs/technical/dev/adr-enforcement.md` | Describe the new checks |

General Ruff lint excludes migrations.
The Quality workflow uses the same dedicated `PLC0415` command for CMS and CTF.

## References

- [Ruff PLC0415](https://docs.astral.sh/ruff/rules/import-outside-top-level/)
- [Ruff per-file ignores](https://docs.astral.sh/ruff/settings/)
- [Import Linter contract types](https://import-linter.readthedocs.io/en/v2.11/contract_types/)
- [Django applications](https://docs.djangoproject.com/en/6.0/ref/applications/)
- [unittest.mock](https://docs.python.org/3/library/unittest.mock.html)
- [PEP 8 imports](https://peps.python.org/pep-0008/)
- [Acyclic dependencies principle](https://en.wikipedia.org/wiki/Acyclic_dependencies_principle)
