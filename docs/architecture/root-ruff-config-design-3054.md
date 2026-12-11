# Root Ruff configuration: design (#3054)

Status: implementation design. Date: 2026-12-11.

This design records the decisions for issue #3054.
ADR-012 owns the complexity rule, and ADR-004 owns the quality routing rules.

## Decisions

1. The repository-root `ruff.toml` holds the shared Ruff policy.
   It sets the Python target, line length, exclusions, rule selection, McCabe limit 15, and format settings.
2. Thirteen packages extend this file through a relative `extend` path in `pyproject.toml`.
   Each package states only its differences.
3. Each package keeps its `per-file-ignores`.
   Ruff resolves a path pattern from the file that declares it.
   A root `tests/**/*.py` pattern does not match the package tests.
   A root `**/tests/**` pattern matches more files than the package patterns do.
4. The platform and Packer packages set `target-version` again.
   They require Python 3.14, and Ruff uses `requires-python` before an inherited target.
   Python 3.12 consumers share this code, so the target stays `py312`.
5. OpenVPN keeps its McCabe limit of 10.
   A package can set a stricter limit than the root.
6. Four configurations stay independent because their policies differ from the shared policy.
   They are the adapter SDK, the ADR guard, the quality-ownership tools, and the stack smoke helpers.
7. A change to the root `ruff.toml` starts the full quality matrix.
8. The `python-complexity-gate` check, its tests, and the complexity backlog are removed.
   Ruff calculates and enforces the limit.

## Architecture

Ruff uses the configuration file that is closest to each source file.
It does not merge parent files, so each package must name the root file in `extend`.
Ruff applies the root settings first and then the package settings.

| Setting in a package | Effect on the root setting |
| --- | --- |
| `extend-select` | Adds rules |
| `ignore` without `select` | Adds ignored rules |
| `select` | Replaces the root rules and ignored rules |
| `extend-exclude` | Adds excluded paths |
| `lint.mccabe.max-complexity` | Replaces the root limit |

If the root file is missing, Ruff stops with an error.
The container images do not run Ruff, so their build contexts do not need the root file.

To add a package, set `extend` in its `pyproject.toml` and add only its differences.

## Systems security engineering

The change affects the static checks that protect the source.
It does not change a runtime trust boundary, credential, or service.

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Security and logging rules | The move removes a rule from a package | The root selects the `S`, `BLE`, `G`, `LOG`, and `TRY401` rules | Compare `ruff check --show-settings` for each package before and after the change |
| Package suppressions | A suppression applies to more packages or files | Suppressions stay in the package that needs them | Compare the findings with `--ignore-noqa` and the resolved per-file ignores |
| Complexity limit | A package gets a weaker limit | The root sets 15, and OpenVPN keeps 10 | Compare the resolved McCabe limits |
| CI enforcement | A root change does not start the package lint jobs | `force_full_matrix` includes `ruff.toml` | The quality-ownership test for the root configuration |

Residual risk: a package can replace `select`, ignore `C901`, or raise the limit.
Ruff also accepts a `noqa` comment for `C901`.
No automatic check rejects these changes after the removal.
Code review controls them under ADR-012-R2.

The changed-line check in `scripts/adr_guard/changed_python_quality.py` stays.
It uses an isolated configuration with McCabe limit 10 for changed lines.

## Data flow

```mermaid
flowchart LR
  author[Contributor]
  subgraph repo[Reviewed repository content]
    root[(Root ruff.toml)]
    pkg[(Package pyproject.toml)]
    src[(Python source)]
    filters[(Quality path filters)]
  end
  subgraph ci[CI runner]
    classify[Classify changed paths]
    ruff[Ruff in each package]
  end
  result[Required quality check]
  author -->|reviewed change| repo
  filters -->|routing rules| classify
  classify -->|selected lint jobs| ruff
  root -->|shared policy| pkg
  pkg -->|resolved policy| ruff
  src -->|source text| ruff
  ruff -->|findings and exit status| result
```

The trust boundaries are the review of repository content and the CI runner.
The pre-commit hooks read the same configuration files on the contributor's computer.

## Policy and architecture as code

| File | Change |
| --- | --- |
| `ruff.toml` | Add the shared policy |
| Thirteen package `pyproject.toml` files | Extend the root and keep the differences |
| `.github/quality-path-filters.yaml` | Add `ruff.toml` to `force_full_matrix` |
| `scripts/adr_guard/` | Remove the `python-complexity-gate` check and its tests |
| `docs/adr/index.yaml` | Name the root configuration as the ADR-012 enforcement |
| `docs/technical/dev/adr-enforcement.md` | Replace the description of the removed check |
| `docs/technical/handbook/scenario-contract-transition.md` | Record that the RAES pins did not change |

## References

- [Ruff configuration file discovery](https://docs.astral.sh/ruff/configuration/#config-file-discovery)
- [Ruff `extend` setting](https://docs.astral.sh/ruff/settings/#extend)
- [Ruff Python version inference](https://docs.astral.sh/ruff/configuration/#inferring-the-python-version)
- [Ruff C901](https://docs.astral.sh/ruff/rules/complex-structure/)
