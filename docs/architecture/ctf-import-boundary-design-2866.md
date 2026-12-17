# CTF module-level imports: design (#2866)

Status: implementation design. Date: 2026-11-29.

This design records the decisions for issue #2866. The
[preflight note](./ctf-import-boundary-preflight-2866.md) holds the boundary
analysis. ADR-001 supplies the import architecture. This work adds rule
ADR-001-R6. ADR-019 controls the test changes.

## Baseline

The `ctf` package had 1,015 function-local imports in 148 files. Each import
cycle in the package closed through one of them. The explicit module graph had
four strongly connected groups of 84, 7, 5, and 2 modules.

## Python guidance

- PEP 8 and the Python FAQ put imports at the top of the module. The FAQ uses
  a function-local import only to work around a cycle, a slow start, or a
  platform-specific module.
- The FAQ gives three fixes for modules that import each other. The fix that
  removes the cycle is to restructure the code so that it does not need the
  cycle.
- The import reference (5.2.1) states that an import of `parent.one` runs
  `parent/__init__.py` first. A package `__init__` that imports all of its
  modules makes every import of one module load the whole package.
- PEP 8 states that imported names are an implementation detail unless they
  are documented as public.
- PEP 562 module `__getattr__` and PEP 810 `lazy import` defer loading for
  start-up time. They do not remove a cycle, and PEP 810 needs Python 3.15.

## Architecture

### Dependency direction

`ctf.services`, `ctf.models`, and `ctf.validators` are the public facades.
They serve callers outside the facade's package. A module inside a package
imports the module that defines the name. It does not import the facade of its
own package or of an ancestor package.

The `ctf.services.<package>` sub-packages re-export nothing. These are
`event`, `challenge`, `participant`, `range`, `notification`, `scoring`,
`communication`, and `communication.adapters`. When those `__init__` modules
imported all of their modules, a module-level import of one module loaded the
whole package. That made an 83-module runtime cycle.

### Moved primitives

Each real cycle had a primitive in a higher-level module. The fix moves the
primitive to a lower module.

| Primitive | Old owner | New owner |
| --- | --- | --- |
| Compete and view participant predicates | `services.participant.queries` | `models.participant_eligibility` |
| `live_participant_for_user` | `services.participant.accounts` | `services.participant.queries` |
| `actor_has_event_capability` | `event._staff_policy` | `event.staff` |
| `_resolve_owned_event_for_staff` | `event._staff_policy` | `event._staff_transitions` |
| `_is_original_transition_credential` | `event._staff_transitions` | `event.authority_plan` |
| `get_event` | `event._crud` | `event._lookup` |
| `spare_draw_key` | `range.spares` | `range.capacity` |
| `live_kind_enabled`, `event_selects` | `notification.live` | `notification.realtime` |
| `mark_content_hydration_drift` | `services.content_hydration` | `services.content_hydration_drift` |
| `_request_target` | `validators._http` | `validators._ssrf` |
| Regex flag policy | `services.regex_policy` | `ctf.regex_policy` |
| Content-image authority | `services._content_image_authority` | `services.content_images` |

`ctf.content_bundle` validates HTTP flag configuration with
`ctf.validators.normalize_http_validator_config`. It no longer imports
`ctf.services`.

The channel adapters register in `communication.adapters.registry`. Callers
that resolve or list adapters import `registry`, so the registration runs
before the lookup. The registration stays explicit and closed.

### Import placement

Every CTF module imports at module level. Type-only imports stay in
`if TYPE_CHECKING:` blocks. A hoisted import binds the same object as the
function-local import did. A name conflict gets an explicit alias.

Optional cloud SDK imports in `communication.metrics` become module-level.
Both runtime images install `boto3` and `google-cloud-monitoring`. The cost is
a larger import at process start.

### Django startup

`CtfConfig` loads before Django imports models, so `ctf/apps.py` cannot import
CTF services at module level. `ctf.services.startup` imports the signal
receivers and the registration functions at module level. Its
`register_ctf_runtime()` function makes the registrations in the previous
order. `config.apps.PortalConfig.ready()` calls it last. `CtfConfig.ready()`
is removed.

All models load before any `ready()` hook. No other hook registers the same
ports. Each registration function rejects a second, different binding.

Migration `0067_backfill_content_images` imports the pure parser
`ctf.content_images` at module level. That module has no model import.

### Test patch targets

A test that patches `M.name` changes the callers that look up `name` in `M` at
call time. A function-local `from M import name` did that lookup. A hoisted
import binds once. ADR-019-R1 forbids a new internal patch target. Two fixes
apply:

1. The consumer imports module `M` and calls `M.name`. Use this fix when the
   import of `M` makes no cycle.
2. When `M` was a sub-package facade, `M.name` no longer exists. The test
   patches a process, network, or cloud boundary, or it asserts behavior. The
   boundary-mock baseline count decreases.

## Checks

| Check | Command | CI job |
| --- | --- | --- |
| Import placement | `uv run ruff check --isolated --select PLC0415 --ignore-noqa ctf` | Platform lint |
| Runtime import cycles | `uv run lint-imports --config ../../.importlinter` | Architecture (import linter) |

The Ruff command covers migrations and ignores `noqa`.

The `acyclic_runtime_imports` contract in
`shifter/shifter_platform/scripts/import_contracts.py` builds the Grimp graph
without type-only imports. For each import of a module, it adds an edge to
each ancestor package that the importer is not inside. It fails when a cycle
includes a CTF module.

Grimp, pylint `cyclic-import`, and Import Linter `acyclic_siblings` do not
count the implicit parent-package imports. They report no cycle while Python
fails at start. `acyclic_siblings` also reports package-level cycles that have
no module cycle.

## Systems security

The assets are the CTF authorization ports and the startup registrations.
The visibility registration is the important control. Without it, the shared
fallback returns the unfiltered range list. The startup change keeps every
registration and its order. A startup test asserts each binding.

The change adds no data flow, trust boundary, endpoint, or permission. The
authorization split keeps one least-authority order in
`ctf.services.authorization`. The validator change keeps URL admission, DNS
checks, and address pinning. Static imports make an import error fail at
process start, not during a request.

## Data flows and diagrams

The change moves import statements and functions inside one process. It adds
no process, data store, external entity, or data flow. The existing data flow
diagrams in the CTF technical documents stay correct.

## Documents

- [ADR registry](../adr/index.yaml): rule ADR-001-R6.
- [CTF technical document](../technical/shifter_platform/ctf.md): module
  dependency rule and startup hook.
- [ADR enforcement](../technical/dev/adr-enforcement.md) and
  [CI/CD](../technical/dev/ci-cd.md): the two checks.
