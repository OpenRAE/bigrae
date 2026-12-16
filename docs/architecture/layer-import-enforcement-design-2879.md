# Layer import enforcement design (#2879)

Status: implemented. Date: 2026-12-16.
Diataxis purpose: explanation for contributors.
Source baseline: `abd6a5255`.

[Issue #2879](https://github.com/OpenRAE/bigrae/issues/2879) makes Import Linter the one tool that enforces the layer import rules.
ADR-001 owns the layer boundaries. ADR-004-R3 selects Import Linter. ADR-031-R1 owns the preparation worker RAES rule.
The change keeps every rule. It changes only the tool that enforces each rule and the place that defines it.

## Decision

Before this change, three tools enforced the layer rules:

- Import Linter, with the contracts in `.importlinter`.
- `scripts/check_layer_imports`, with its own `layer_imports.yaml` policy.
- The `layer-imports` and `cross-layer-model-imports` ADR guard checks, which read the same YAML file with a custom reader.

Now Import Linter enforces all layer import rules.
Native contract types enforce each rule that they can express.
Two custom contract types in `shifter/shifter_platform/scripts/facade_contracts.py` enforce the rules that a module graph cannot show.
Import Linter loads them through its `contract_types` setting, the same mechanism as the existing runtime-cycle contract.
Each rule has one definition in an `.importlinter` file.

## Rule mapping

| Rule | Contract | Type |
| --- | --- | --- |
| ADR-001-R1: layers import each other only through sanctioned public seams | `platform-layer-imports` | Native `independence`. Each `ignore_imports` line is one seam. |
| ADR-001-R1: `shared` imports no other layer | `shared-layer-imports` | Native `forbidden` |
| ADR-001-R1: no layer imports the retired CyberScript package | `cyberscript-retired` | Native `forbidden` |
| ADR-001-R1: a cross-layer import names no private module or name, and names a module by its full path | `public-cross-layer-imports` | Custom `public_cross_layer_imports` |
| ADR-001-R2: no direct cross-layer model import | `platform-layer-imports` | No seam names a `models` module. |
| ADR-001-R3: each first-party Django app has one layer role | `[shifter_layers]` in `.importlinter` | Read by the `installed-apps-classified` ADR guard check |
| ADR-001-R1 and ADR-031-R1: the graph contains each importable module | `root_packages` in each `.importlinter` | Read by the `import-graph-coverage` ADR guard check |
| ADR-001-R4: some seams allow only listed symbols | Six `*-symbols` contracts | Custom `facade_symbols` |
| ADR-031-R1: the preparation worker does not import RAES | `preparation-raes-through-shared-facade` in `shifter/packer/.importlinter` | Native `forbidden` |

The ADR-001-R5, ADR-001-R6, ADR-001-R7, ADR-005-R4, and RAES confinement contracts do not change.
The seven narrow `*-forbidden` contracts are removed because `platform-layer-imports` contains their rules.
`check_model_fks` and the ADR-005-R1 cloud adapter parity check stay outside Import Linter. They do not check imports.

## Why the custom contracts are necessary

Grimp records the module that an import statement reaches. It does not record the names that the statement binds.
These three statements make the same graph edge to `cms.services`:

```python
from cms import services
from cms.services import create_range
from cms.services import _range_pause_helper
```

The private name and the symbol allowlists apply to the bound names, so a graph contract cannot express them.
Also, `from cms import services` makes the edge `cms.services` when `services` is a module. The graph then shows an allowed seam, but the source imports the `cms` root package.
The `public_cross_layer_imports` type rejects this shape: a cross-layer import names a module by its full path.
The rule is stricter than the old regex, which accepted `from ctf.services import startup` because `ctf.services` is a seam. No such import exists.

The native `private_modules` contract type is not used.
It checks only private modules, not private names, so the private rule would have two definitions.
It also rejects a private import between two packages in the same layer unless each layer gets a waiver.

## Components and data flow

```mermaid
flowchart LR
    src[Platform and worker source files] --> grimp[Grimp import graph]
    policy[.importlinter files] --> il[Import Linter]
    grimp --> il
    il --> native[Native contracts]
    il --> custom[facade_contracts.py]
    src --> custom
    native --> result[Contract results and exit status]
    custom --> result
    policy --> guard[ADR guard installed-apps-classified and import-graph-coverage]
    src --> guard
    settings[config/settings.py and apps.py files] --> guard
    guard --> result
    result --> gates[CI jobs and the Claude edit hook]
```

Trust boundary: the developer machine or the CI runner.
The checks read source and policy files, and they write only findings and an exit status.
The flow has no network call, credential, application request, or data store.

The custom contracts parse source with `ast`. They do not import or run the analyzed modules.
The graph selects the modules to parse: only modules that import a target package or a restricted facade.
A missing source file, invalid Python, an unknown facade, or invalid contract options fails the run.

## Classification

The `[shifter_layers]` section of `.importlinter` gives each first-party Django app one role: `domain`, `presentation`, `support_contracts`, or `support_composition`.
Import Linter ignores the section because its name does not start with `importlinter`.
The `installed-apps-classified` check reads it with `configparser`.
The check fails for a missing or malformed section, an unknown or empty role, a package with two roles, or packages that differ from `root_packages`.
A test in `tests/platform/test_facade_contracts.py` requires the default-deny contracts to name every classified package.
A new layer therefore fails until its role, its graph scope, and its layer contracts exist.

## Scope

Grimp analyzes packages only, so a directory without `__init__.py` is outside the graph.
Python can import that directory as a namespace package, so its modules would bypass every contract.
The `import-graph-coverage` ADR guard check closes this gap.
It reads `root_packages` from each `.importlinter` file and requires `__init__.py` in each directory between an importable module and its root.
The change adds `cms/management/__init__.py`, `cms/management/commands/__init__.py`, and `engine/tests/__init__.py`.
The old scanners read these files, so the contracts must read them too.
`engine-layers` puts `engine.tests` in its top layer.

`shifter/packer/preparation/contexts/http-smoke` is a guest image build context.
Its directory name contains a hyphen, so Python cannot import it and Import Linter cannot analyze it.
The coverage check skips each directory or file name that is not a Python identifier for the same reason.
The old scan read it. It has no first-party import.

The old regex also matched import text in strings and docstrings. The contracts read real import statements only.

## Enforcement points

| Point | Before | After |
| --- | --- | --- |
| CI | Three jobs: ADR guard, the standalone checker, and Import Linter | `Architecture (import linter)`, the `Lint (packer)` contract step, and the ADR guard scope checks |
| Claude edit hook | ADR guard layer checks | `lint-imports` for platform and packer Python files and `.importlinter` files, and `import-graph-coverage` |
| Commit hook | ADR guard fast layer checks | The ADR guard scope checks only. ADR-003 limits commit hooks to fast hygiene and secrets checks, and the pre-commit configuration already sent Import Linter to CI. |

## Security

| Concern | Control | Verification |
| --- | --- | --- |
| A layer reaches another layer's private implementation | `platform-layer-imports` and `public-cross-layer-imports` | Contract tests and mutation probes on the real tree |
| Presentation or composition calls an unsanctioned control-plane operation | `facade_symbols` contracts | Contract tests and mutation probes |
| The worker image takes a direct RAES dependency | `preparation-raes-through-shared-facade` | Mutation probe |
| A new app is outside every rule | Classification check and the default-deny test | ADR guard tests |
| A namespace directory is outside the import graph | `import-graph-coverage` | ADR guard tests and a probe on the real tree |
| A bypass hides the import | Contracts read every `import` and `from` statement, including nested and `TYPE_CHECKING` imports | Contract tests |

Static checks do not see dynamic imports. The isolated Ruff `PLC0415` checks keep imports at module level.

## References

- [Native forbidden contracts](https://import-linter.readthedocs.io/en/stable/contract_types/forbidden/)
- [Native independence contracts](https://import-linter.readthedocs.io/en/stable/contract_types/independence/)
- [Custom contract types](https://import-linter.readthedocs.io/en/stable/custom_contract_types/)
- [Grimp graph scope and external packages](https://grimp.readthedocs.io/en/stable/usage.html)
