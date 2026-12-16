# Package quality workflow reuse: design (#2881)

Status: implemented design, 2026-12-16. Source baseline: `abd6a5255`.
Scope: [issue #2881](https://github.com/OpenRAE/bigrae/issues/2881).
The [preflight](quality-package-reuse-preflight-2881.md) records the constraints.
This explanation records the decisions that the change implements.

## Decision

Repeated Python package jobs call one local reusable workflow for each job type.
The issue acceptance permits a matrix job or a reusable workflow for each job type.
The reusable workflow keeps the path routing, the dependencies, and the ownership references of each package.

| Job type | Reusable workflow | Inputs |
| --- | --- | --- |
| Lint | `.github/workflows/_python-lint.yml` | `directory`, `locked`, `module-level-imports`, `import-contracts`, `mypy` |
| SAST | `.github/workflows/_python-sast.yml` | `directory` |
| Tests | `.github/workflows/_python-tests.yml` | `directory`, `coverage-artifact`, `integration-tests`, `helm`, `packer` |

A matrix job does not fit this repository for three reasons:

- A job-level `if` cannot read the `matrix` context. Path selection for each row must come from a computed matrix.
- A computed matrix takes its rows from the classifier output. The independent `guard_selfcheck` forces full routing, but it cannot add rows that a changed classifier removes (ADR-004-R24).
- A dependent job waits for all rows. A lint failure in one package then skips the tests of all other packages.

## Job map

Each caller job in `.github/workflows/_quality.yml` keeps its job ID, `name`, `needs`, `if`, and `permissions`.
These caller jobs call the reusable workflows:

- Lint: provisioner, packer, openvpn, bootstrap, GCP scripts, layer-import checker, the three deployment utilities, installation, event-load harness, and range functional smoke.
- SAST: the same packages, the platform, and the adapter SDK.
- Tests: the same packages as lint, except that `shifter-engine-tests` is the provisioner caller.

These changes add or replace job IDs:

| Before | After | Reason |
| --- | --- | --- |
| `shifter-platform-sast` scanned two packages | `shifter-platform-sast` and `adapter-sdk-sast` | The SAST workflow scans one package directory with that package's configuration. Jobs that needed `shifter-platform-sast` also need `adapter-sdk-sast`. |
| `deployment-utilities-sast` scanned three packages | One `*-sast` job for each deployment utility | Each package has its own Bandit configuration. Each job reports findings of all severities, like every other package. The earlier job reported medium and high findings only. |
| `packer-lint` ran Ruff, ShellCheck, the download rules, and PSScriptAnalyzer | `packer-lint` runs Ruff. `packer-scripts-lint` runs the shell and PowerShell checks. | The script checks are not Python lint. `packer-tests` needs both jobs. |

The platform lint, type-check, service-test, coverage, browser, Java, chart, image, and Terraform jobs stay specialized.
Each has a recipe that no other package repeats.

## Bandit configuration

Each package keeps its Bandit skips and exclusions in the `[tool.bandit]` table of its `pyproject.toml`.
The SAST workflow runs `bandit -c pyproject.toml -r .` from the package directory with pinned Bandit 1.9.4.
Bandit matches an exclusion as a substring of the file path.
The `./tests` and `./.venv` values therefore exclude only the top-level directories, as the earlier command-line exclusions did.

## Data flow and trust boundaries

```mermaid
flowchart LR
  pr[Contributor change] --> paths[paths job: classifier and selfcheck]
  contract[(quality-path-filters.yaml)] --> paths
  paths -- unit outputs, run_all --> caller[Caller job in _quality.yml]
  caller -- typed inputs --> callee[Reusable workflow job]
  pkg[(Package pyproject.toml)] --> callee
  callee -- exit status --> caller
  callee -- coverage artifact --> sonar[sonarcloud job]
  caller -- result --> gate[PR Gate in deploy.yml]
```

Text alternative: the paths job reads the change and the contract and sends unit outputs to each caller job.
The caller job sends typed inputs to its reusable workflow.
The reusable workflow reads the package configuration and returns its exit status.
Test workflows also send coverage artifacts to the `sonarcloud` job.
The `PR Gate` job reads the Quality result.

The trust boundary is unchanged.
Contributor content runs on GitHub-hosted runners with `contents: read`.
The caller passes no secrets, and the reusable workflows declare no secrets.

| Threat | Control | Verification |
| --- | --- | --- |
| A changed reusable workflow soft-fails a check | `quality-path-ownership` rejects an owner job whose callee sets `continue-on-error` | Guard tests for job-level and step-level `continue-on-error` |
| A caller calls a missing or remote workflow | The same check rejects a missing, non-local, or non-`workflow_call` callee | Guard tests for each case; `actionlint` checks the call |
| A caller passes a wrong input | Inputs are typed and fixed by name | `actionlint` checks the input names and types |
| Input text runs as a command | Inputs select fixed steps or bind through `env` | Review of the three workflows |
| A Bandit change narrows the scan | Exclusions stay in the package configuration | Local comparison of scanned files before and after for each package |

## Verification

- `actionlint` passes for every workflow.
- `adr_guard.py --all --level ci` passes.
- `test_quality_path_ownership.py` and `test_deploy_workflow.py` pass.
- Bandit 1.9.4 scans the same files in each package before and after the change, with zero findings.
- The change edits `.github/workflows/**`, so CI runs every quality job.
