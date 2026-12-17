# Package quality workflow reuse: preflight (#2881)

Status: architecture preflight, before implementation. Date: 2026-12-16.
Diataxis purpose: explanation for contributors.

This record addresses [issue #2881](https://github.com/OpenRAE/bigrae/issues/2881).
The inspected revision is `abd6a5255`.
ADR-003-R2, ADR-004-R24, ADR-012, and ADR-069 govern the change.
This record adds no ADR rule and is not an implementation plan.

## Decision and boundary

Use the acceptance criterion's reusable-workflow option: one local reusable workflow for each repeated package job type: lint, tests, and SAST.
Keep the existing package caller job IDs, `if` expressions, `needs` edges, and read permissions in `_quality.yml`.
The callers select packages; the called workflows own the shared execution steps.
Do not introduce a second path classifier or a general command runner.

This choice preserves package-specific dependency failures and the ownership contract's concrete job references.
A single matrix dependency would make every selected package wait for every other selected package.
It could suppress an unrelated package's tests when another package's lint fails.
The current routing guard also does not model matrix children or row selection.
Keeping wrapper job IDs avoids that migration; it does not remove the need to verify the called steps.

Consolidate repeated package execution, rather than forcing every job into one recipe.
Repeated Python lint and Bandit jobs use their common workflow, including the platform and Packer's explicit additional steps.
Keep service integration, coverage aggregation, architecture, infrastructure, browser, image, and Java checks in their existing specialized jobs.
Their distinct checks still run with their existing conditions.
If moving a specialized package's execution, preserve its full recipe through explicit conditional steps in the owning reusable workflow.
Do not leave duplicated generic package jobs as an unexplained exception to consolidation.

GitHub permits `if`, `needs`, `permissions`, and typed inputs on reusable-workflow calls.
Caller `env` does not propagate, and a call cannot also contain runner steps.
See the [GitHub reusable workflow reference](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations).
Keep these constraints visible when moving environment variables, setup steps, service definitions, and timeouts.

## Canonical owners and validation layers

| Layer | Existing owner and required behavior |
| --- | --- |
| Outer event routing | `.github/workflows/deploy.yml` owns the event, `quality_relevant`, full-validation, and stack-smoke inputs. Preserve its empty-diff fallback and literal `skip_tests: false`. Preserve supported merge-group behavior without changing integration policy. |
| Path ownership schema | `.github/quality-path-filters.yaml` and `scripts/quality_ownership/contract.py` own globs, unit IDs, responsibilities, exclusions, and package reconciliation. Keep their closed schema and all matching-unit activation. A quality unit is not necessarily a Python package. |
| Execution selection | `scripts/quality_ownership/classify_paths.py` validates before writing `GITHUB_OUTPUT`. Preserve unknown-path rejection, NUL-delimited Git output, deletion and rename handling, and documentation checks over the complete diff. |
| Independent self-check | `_quality.yml` computes `guard_selfcheck` independently of the classifier. Its OR into `run_all` and the guard-job conditions must remain. Workflow and local-action edits already force full routing. |
| Ownership enforcement | `quality_ownership.py`, `_quality_ownership_routing.py`, and `_workflow_model.py` under `scripts/adr_guard/_guard/` own blocking-job and semantic routing checks. Preserve docs-only exclusion, package reconciliation, and fail-closed expression handling. |
| Skip policy | `_deploy_workflow_plan_scope.py` owns lint, architecture, and security immunity from `skip_tests`. Keep recognizable job IDs and verify called workflows cannot reintroduce a skip below the wrapper. |
| Workflow shape | `actionlint` validates workflow calls, input types, expressions, and step syntax. Use local `./.github/workflows/...` calls at the caller revision. Do not select an arbitrary ref or repository. |
| Source policy | Root `ruff.toml`, package `pyproject.toml`, `.importlinter`, and package import contracts own source rules. Working-directory changes must not change config discovery, exclusions, or relative imports. |
| Existing task entry points | Root `Makefile` and `.pre-commit-config.yaml` own local test and policy commands. They are not equivalent to every CI lane: `make test-platform` uses SQLite. Reuse an existing target only where its scope, prerequisites, and outputs match. |
| Python resolution | Root `pyproject.toml` and `uv.lock` own workspace resolution. Platform, Packer, and the EKS Lambda package have separate locks. Preserve each current sync command and Python requirement. |
| Final result | `deploy.yml` `pr-gate` consumes the reusable Quality result. A required failure or cancellation must remain blocking. A skipped job is not evidence that checks ran. |

The ownership guard currently checks wrapper presence, advisory status, conditions, and dependencies.
It does not inspect a called workflow's body or bind its inputs to selected steps.
A green guard would therefore not prove that a converted wrapper still executes its responsibility.
Extend the existing guard and its tests only as needed to verify the local calls used here.
Check missing callees, incorrect recipe selection, skipped required steps, and inner `continue-on-error` behavior.

Reuse its existing YAML loading, expression model, and `Violation` reporting; do not build a second workflow interpreter.
Do not replace concrete responsibility references with a shared job name that proves only some other package ran.
Document changed enforcement in the ADR enforcement reference in the implementation change.
Tests that inspect inline steps must follow the extraction while retaining their assertions.
For example, `test_deployment_utility_security_owner_runs_bandit` currently searches the caller body for the pinned scan invocation.

## Execution differences that must survive

| Existing checks | Required differences |
| --- | --- |
| Ordinary Python lint | Run Ruff check and format from the package directory after its current dependency sync. Preserve OpenVPN's mypy invocation. |
| Platform and provisioner lint | Preserve locked sync, isolated `PLC0415` scans, migration coverage, recorded `apps.py` exceptions, SDK lint, missing-migration detection, and the provisioner import contract's `PYTHONPATH`. |
| Packer lint and tests | Preserve ShellCheck through `.github/actions/install-shellcheck`, `lint.shell_downloads`, PowerShell analyzer settings/version, Packer 1.16.3, and `scripts/bake/install-packer-plugins.sh`. These are more than Python lint and pytest. |
| Bandit | Preserve each target, working directory, skip code, exclusion, and severity threshold. Provisioner and OpenVPN have different subprocess exceptions. Platform also scans the SDK. Three packages use `bandit[toml]` with their own `pyproject.toml`. Deployment utilities share one multi-directory scan. |
| Ordinary package tests | Preserve `--with pytest-cov` where used, coverage enablement, report paths, marker overrides, and quiet options. Do not infer coverage or Sonar participation merely from a package having tests. |
| Bootstrap and GCP script tests | Preserve the checksum-verified Helm installation and integration marker override. Bootstrap also verifies OpenSSL. Do not turn integration tests into skips by dropping prerequisites. |
| Platform PostgreSQL | Preserve six shards, `fail-fast: false`, the PostgreSQL service, timeout, marker selection, JUnit evidence, and cross-shard coverage/marker aggregation. A shard's zero coverage floor is valid only because the aggregate enforces the package floor. |
| Redis, OpenFGA, API server, browser, and migration proofs | Preserve real-service posture, marker separation, concurrency settings, and existing harnesses. Redis is a channel-layer lane, not another database backend. |
| SDK, MCP, SPA, Java, Terraform, chart, and image jobs | Preserve their independent builds, Node/npm lock behavior, coverage, services, scans, and artifact consumers. Do not translate them into a Python package convention. |

Sonar's `needs` list and guarded downloads consume concrete test results and artifact names.
Preserve `coverage-*` names, XML locations, shard names, hidden-file inclusion, retention, and missing-file policies.
Preserve the SDK candidate distributions and checksums, including their distinct retention period.
`sonar-project.properties` remains the analysis configuration; do not duplicate report paths in a new package manifest.
Keep repository identity gating, fork-secret handling, full checkout history, and `sonar.qualitygate.wait=true` in the Sonar job.
Do not make SAST depend on test success or give a lint job a test-skip condition.

## Security, host behavior, and error handling

The trust flow is contributor-controlled repository content, GitHub routing, isolated runner execution, existing artifacts, then the existing PR gate.
Package installation and tests execute repository code, even when called through a reusable workflow.
The extraction grants that code no additional authority.

| Surface | Required treatment |
| --- | --- |
| Authentication and authorization | Retain `contents: read` for package jobs and their callees. No cloud login, OIDC write permission, deployment environment, or new token is needed. Keep privileged jobs separate. |
| Secret handling | Do not use `secrets: inherit` for package callees. Keep `SONAR_TOKEN` confined to the existing scanner environment. No secret belongs in inputs, command arguments, output values, cache keys, artifacts, or debug dumps. |
| Input and config shapes | Use native `workflow_call` boolean/string types for the small execution interface. String typing does not validate a path or recipe. Use reviewed literal package paths and bounded supported modes; reject unsupported modes before success. Keep existing config parsers authoritative. |
| Environment bindings | Move each required `env` mapping to the executing step or job explicitly. Retain string values such as `TESTING: "1"`, `DJANGO_DEBUG: "true"`, and lane-specific database settings. Do not add a generic JSON environment map or new application settings. |
| Runtime validators | Platform `config/_runtime_env.py`, `_env_manifest.py`, and `env-manifest.json` remain authoritative. Migration checks, Django startup, mypy plugins, and service tests must receive their existing synthetic environment. Do not weaken production startup validation to accommodate CI reuse. |
| Shell and OS exposure | Bind variable input through `env`, quote expansions, and retain fixed commands. No `eval`, `bash -c` command input, sourced changed filenames, or direct event text interpolation. Preserve Bash, PowerShell, executable modes, relative paths, and NUL-safe file handling. |
| Supply chain and runner isolation | Keep action SHAs, tool versions, checksum checks, plugin locks, cache dependencies, runner class, and checkout depth. Each called job needs its own checkout and setup. Do not assume caller filesystem or environment continuity. |
| Errors and observations | Keep native tool exit codes, annotations, package-labelled steps, JUnit evidence, and artifact failures. No broad `continue-on-error`, `|| true`, or success after an empty recipe. Use existing `ContractError`, `UnknownPathError`, and `Violation` diagnostics for routing and policy errors. |

Reusable calls can change displayed check names even when the caller job ID stays stable.
Verify required-check consumers before claiming compatibility; preserve `PR Gate` and its result semantics.
Do not add child concurrency groups derived only from `github.workflow`; they can cancel the caller or another package's job.
Do not broaden caches to share unrelated package environments or use artifacts as executable configuration.

There is no new HTTP boundary, DTO, controller, service, repository, database schema, or persisted application state.
Application errors and logging stay with `shared/api/errors.py`, `shared/exceptions.py`, and `config/_logging_config.py`.
The CI change satisfies those boundaries by adding no application input or error envelope.
CI diagnostics must not wrap or serialize raw environment data through an application error helper.
Git records, Actions results, and existing test artifacts remain the evidence stores; no new audit or telemetry service is needed.
Keep private scenario code and evidence out of these workflows and their artifacts; extraction does not authorize pack-owned execution.

## Extension seam and evidence limits

The extension seam belongs in typed execution inputs, not duplicated path patterns or per-package copies of shared steps.
Use package directory and explicit coverage/artifact options for ordinary packages.
Keep specialized prerequisites as named, reviewed conditional steps; never accept arbitrary setup, test, or cleanup shell text.
A new ordinary package should add ownership and a thin call using existing options without editing the shared command body.
A genuinely new service posture belongs in a specialized job, not an expanding bag of optional environment and command fields.

Acceptance requires behavior comparison beyond YAML line counts and a passing `actionlint` run.
Use `scripts/adr_guard/tests/test_quality_path_ownership.py` and the existing deploy-workflow tests for regression coverage.
Compare isolated unit changes, overlapping contract paths, multiple packages, docs-only changes, unknown paths, and full-validation runs.
Exercise self-check forcing, deletions/renames, `skip_tests`, and prerequisite failures as well as successful routing.

Negative tests must expose a removed call, wrong recipe, weakened scan, missing artifact, and advisory required step.
These mutations test enforcement rather than copying the new YAML into expected values.
Run the full ADR guard and `actionlint`; inspect hosted results and artifacts when the implementation is published through the existing workflow.
Local static checks cannot prove GitHub scheduling, service startup, permission propagation, or coverage upload behavior.

Non-goals are changing path ownership, scan policy, Python versions, lock policy, coverage floors, test scope, integration policy, or release/deployment behavior.
This issue adds no generic CI framework, package registry, application abstraction, custom scheduler, or new external service.
Reducing runner count and checkout count is not guaranteed by the reusable-workflow option.
Do not claim either improvement without measurements.
