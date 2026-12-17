# ADR-001: Cross-layer access goes through service boundaries

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Cross-layer imports may target shared contracts and explicitly allowed service
seams only.

## Rules

### ADR-001-R1

Cross-layer imports must conform to the layer contracts in `.importlinter`.
The `platform-layer-imports` contract lists each sanctioned seam, and `shared`
imports no other layer. Service-package imports expose only the public facade
(for example, cms.services), not private split-package implementation
submodules such as cms.services.\_range_pause or from cms.services import
\_range_pause. A cross-layer import names a module by its full path, not as a
name imported from its parent package. CyberScript is retired and no layer,
including shared, may import it; retained Shifter-owned contracts live natively
under shared. The composition root may resolve Engine-owned disposable worker
ancestry through engine.services.worker_credential_scope and rejects UUID
collisions with CMS identities.

### ADR-001-R2

Direct cross-layer model imports are disallowed by default and must be
introduced intentionally.

### ADR-001-R3

Every first-party Django app is classified in the `[shifter_layers]` section
of `.importlinter` as a domain, presentation, support/contracts, or
support/composition layer. The classified packages must equal the Import Linter
root packages. An unclassified first-party app in INSTALLED_APPS, a stale
classification entry with no local AppConfig, a malformed classification, or a
dynamic INSTALLED_APPS entry the checker cannot resolve fails closed. The
retired documentation package (ADR-038) is not classified.

### ADR-001-R4

Mission Control calls the public service facade of the domain that owns the
operation: cms.services for catalog, desired-state lifecycle, and control-plane
orchestration; engine.services directly only for realized runtime/data-plane
access such as terminal creation, SSH/RDP connection resolution, and NGFW
terminal access. The mission_control -> engine.services seam is narrowed to a
per-symbol allowlist in the `mission-control-engine-symbols` contract of
`.importlinter` (SSHConnection, connect_terminal,
connect_ngfw_terminal, get_ssh_connection_info, get_rdp_connection_info,
get_ranges_for_ngfw); importing any other engine.services symbol, or a bare
engine.services module import that hides the symbol, is a violation, so
control-plane engine operations still front through cms.services. A CMS
pass-through must not be added solely to give presentation one downstream
dependency; both paths remain limited to their public service facades. The
identity-cutover composition root calls
workspaces.services.verify_identity_cutover_hierarchy directly through its exact
sanctioned symbol allowance; CMS must not forward tenancy-owned verification.
The same explicit facade allowance includes IdentityCutoverStateView for the
bounded typed command response.

### ADR-001-R5

All imports in shifter_platform/engine are at module level, including
migrations. CI runs an isolated Ruff PLC0415 check that rejects function-local
imports and ignores noqa comments. The only exception is engine/apps.py because
Django imports the AppConfig module before the model registry is ready and
AppConfig.ready() must defer its import. The exhaustive layers contracts in
.importlinter classify every direct child of engine and engine.services. A
member may import only members of its own or a lower layer. Forbidden contracts
prevent imports of a module's own package facade. The acyclic_runtime_imports
contract checks Engine, CTF, and CMS together. It rejects runtime cycles,
including cycles through package initializers. The engine root package and the
engine.services subpackage initializers export nothing; engine.services is the
public interface.

### ADR-001-R6

Every CTF and CMS Python module imports its dependencies at module level,
migrations included. Neither package has a runtime import cycle. A runtime
import of `a.b.c` also runs every ancestor package `__init__` that the importer
is not inside, so the cycle check counts those implicit imports and excludes
`TYPE_CHECKING` imports. Package facades (`ctf.services`, `ctf.models`,
`ctf.validators`) serve callers outside the package; modules inside a package
import the module that defines a name. The `ctf.services.<package>` sub-packages
re-export nothing. The CMS root package exports nothing. CMS modules use the
defining module for dependencies inside their own package. CI runs `ruff check
--isolated --select PLC0415 --ignore-noqa ctf cms` and the shared
`acyclic_runtime_imports` Import Linter contract in
`scripts/import_contracts.py` (#2866, #2867). The same rules apply to `shared`,
`config`, `mission_control`, `workspaces`, and `management`, and to every
provisioner module outside `tests/` (#2868). An `apps.py` keeps a `ready()`
import only when the import loads Django models, and each such file has an entry
in `docs/adr/exceptions.yaml`. The provisioner `.importlinter` runs the runtime
cycle contract over every provisioner package and forbids imports of `main`;
`main.py` is the only flat provisioner module. The GCP SDKs are base
dependencies of the platform and the provisioner, so provider adapters import
them at module level.

### ADR-001-R7

Contracts shared between the portal, the provisioner, and deployment workers
live in `shared.contracts` under `shifter_platform/shared/contracts` (#2869).
Both `shared/__init__.py` and `shared/contracts/__init__.py` stay inert.
Repository-root `.importlinter` defines the `shared-contracts-django-free`
forbidden contract rejecting direct and indirect imports of `django` and
`rest_framework` from `shared.contracts`. The provisioner image copies only
`shared/__init__.py` and `shared/contracts` rather than the full `shared`
package, and excludes `debugpy` from runtime dependencies.

## Enforcement

Import Linter enforces every layer import rule (#2879).
The repository-root `.importlinter` defines the platform rules, and `shifter/packer/.importlinter` defines the preparation worker rule.
The `import-graph-coverage` ADR guard check fails when an importable module under a root package is outside the Import Linter graph.
The [layer import enforcement design](../architecture/layer-import-enforcement-design-2879.md) gives the rule mapping.

- pre-commit
- ci
- claude-hook
- agent-policy

## Evidence

- `.github/workflows/_quality.yml`
- `docs/architecture/engine-import-design-2865.md`
- `shifter/shifter_platform/pyproject.toml`
- `docs/architecture/cms-import-design-2867.md`
- `scripts/adr_guard/adr_guard.py`
- `.importlinter`
- `shifter/shifter_platform/scripts/facade_contracts.py`
- `shifter/shifter_platform/management/management/commands/check_model_fks.py`
- [Mission Control Runtime Service Boundary Preflight (#994)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/mission-control-runtime-service-boundary-preflight-994.md)
- `shifter/shifter_platform/config/credential_scope.py`
- `shifter/shifter_platform/engine/services/_worker_lifecycle/disposable.py`
- `shifter/shifter_platform/scripts/import_contracts.py`
- `docs/architecture/ctf-import-boundary-design-2866.md`
- `docs/architecture/django-free-contracts-design-2869.md`
