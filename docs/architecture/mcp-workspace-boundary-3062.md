# MCP npm workspace boundary (#3062)

Architecture preflight, 2026-12-12. Source baseline: `061e97c561379b909a9e14f46b0dd8be95fdd68a`.
Issue [#3062](https://github.com/OpenRAE/bigrae/issues/3062) defines the scope and has no requirement UID.
This explanation records design constraints before implementation. It does not establish delivery or runtime qualification.

## Decision and boundaries

Use native npm workspaces rooted at `mcp/`, with one lockfile and one ESLint flat configuration.
Keep `ops`, `ngfw`, `planner`, and `shared` as private ESM packages with their existing names and package-owned tests.
`shared` is a library, not a fourth server.
Keep the three direct Node entry points and separate server processes.
A shared installation does not combine runtime authority, policy state, or persistence.

The root manifest owns workspace membership, shared development dependencies, overrides, and aggregate commands.
Each member retains its runtime dependencies and `type: module` boundary.
The root configuration also needs an explicit ESM boundary.
Retain relative imports of `../shared/*.js`; a named-package API or exports map is unnecessary for this change.
The frontend and provider-function npm projects remain independent.

Existing ADR-003, ADR-004-R24, ADR-010, and ADR-014 cover these boundaries.
No new ADR, application schema, DTO, controller, service, repository, exception hierarchy, or runtime framework is needed.

```mermaid
flowchart LR
  inputs[Reviewed manifests and root lock] --> install[npm ci at mcp root]
  install --> deps[Installed workspace dependencies]
  deps --> checks[Root lint and member tests]
  checks --> gate[Blocking quality result]
  deps --> ops[Separate ops process]
  deps --> ngfw[Separate ngfw process]
  deps --> planner[Separate planner process]
  client[MCP client over stdio] <--> ops
  client <--> ngfw
  client <--> planner
  policy[Repository operator policy] --> ops
  planner --> plans[Existing planner file store]
```

The diagram separates shared installation from the three runtime processes and their existing policy and storage owners.
Only the check path runs in CI; launch verification uses synthetic configuration and performs no cloud operation.
The following tables name the validation and execution boundaries on these paths.

## Whole-repository consumers

| Surface | Canonical sources and constraints |
| --- | --- |
| Installation and execution | `mcp/*/package.json`, the four current lockfiles, root `Makefile::test-mcp`, and `docs/dev/testing.md`. Replace repeated installs with root commands; retain member test scripts. |
| Static policy | Four `mcp/*/eslint.config.js` files and `.pre-commit-config.yaml`. Preserve security rule severities, zero-warning failure, and narrow exceptions. |
| Quality ownership | `.github/quality-path-filters.yaml`, `scripts/quality_ownership/{contract,classify_paths}.py`, and `.github/workflows/_quality.yml`. Root inputs need blocking lint, security, and test ownership. Preserve the existing `mcp/**` quality trigger in `.github/workflows/deploy.yml`. |
| Workflow validation | `scripts/adr_guard/_guard/checks/{quality_ownership,_quality_ownership_routing,_deploy_workflow_plan_scope}.py` and their existing tests. Update real job references and routing together. |
| Client processes | `.mcp.json`, `.gemini/.mcp.json`, and `.gemini/settings.json` launch the retained servers. `.cursor/mcp.json` configures only the separate Ground Control server. |
| Supply chain and analysis | `.github/dependabot.yml`, the OSV job in `_quality.yml`, `.github/workflows/codeql-analysis.yml`, `osv-scanner.toml`, `sonar-project.properties`, and `.gitignore`. Preserve scanning and dependency provenance. |
| Runtime controls | `mcp/ops/{policy*,schemas,respond,audit,github-actions,lib}.js`, both server security documents, and `mcp/shared/{aws-helpers,tool-schema-dialect}.js`. |
| Architecture and workflow | `docs/adr/{index,exceptions}.yaml`, `docs/technical/dev/adr-enforcement.md`, `.ground-control.yaml`, and `.gc/plan-rules.md`. Changed enforcement must remain documented. |

`scripts/setup-worktree.sh` currently installs npm dependencies only when a repository-root manifest exists.
It does not establish an MCP installation procedure; do not add a repository-root workspace to accommodate that script.
No product image or cloud deployment change is required by this tooling consolidation.

## Dependency and configuration gotchas

The issue's dependency evidence predates the current source: `ops` no longer declares `pg`.
Do not restore retired database tools or add `pg` from that evidence.
All three servers also import the shared schema normalizer.

All current locks resolve SDK 1.32.1, Zod 4.6.7, ESLint 10.5.0, and security plugin 4.0.1 where applicable.
Only `ops` needs YAML 2.9.0. Shared production helpers use Node built-ins.
All three servers import Zod directly without declaring it directly today.
Declare Zod in each consuming member with an SDK-compatible range, rather than relying on SDK transitives or hoisting.
Do not move every runtime dependency to the root to conceal missing member declarations.

Move the existing `minimatch: ^11.0.1` override to the root manifest.
[npm considers overrides only in the project root](https://docs.npmjs.com/cli/v10/configuring-npm/package-json/#overrides), including for workspace members.
Generate the root lock through npm; retain integrity and approved registry provenance.
Review resolution differences rather than treating lock consolidation as permission for unrelated upgrades.
Do not use `--force`, `--legacy-peer-deps`, copied dependency trees, or weaker security tooling to obtain a successful install.

Use `npm ci` at `mcp/`; use installed executables through npm scripts.
Missing dependencies must fail instead of triggering an unqualified `npx` download or a global-tool fallback.
Do not introduce install-time cloud operations, credential discovery, or server startup hooks.
Keep credentials out of manifests, locks, registry URLs, and committed npm configuration.
Only `mcp/ops/node_modules` exists at this baseline; it cannot prove the other packages resolve from a clean workspace.

Node 20 reached end of life on 2026-04-30 in the [Node release schedule](https://github.com/nodejs/Release/blob/main/schedule.json).
The maintainer decided on 2026-12-12 to move every Node 20 pin in the repository to Node 24 in this change.
Node 24 is a long-term support line, and ESLint 10 supports it.
The change covers the CI `setup-node` selections, the package `engines` fields, and the portal image's frontend build stage.
It also covers the NodeSource line in the Ubuntu Packer tools script and the documented prerequisites.
The Identity Platform function runtime is `nodejs22`, which is a supported line; this change does not alter it.

## Lint and workflow design

Use one root lint command covering the four members and the new root configuration.
Preserve the security plugin's recommended rules as errors and the existing object-injection exception.
Keep the unsafe-regex exception restricted to `ops/schemas.js`.
Keep the non-literal-regexp exception restricted to `ngfw/tool-surface.test.js`.

Do not copy the old basename patterns unchanged or widen them to all schemas or tests.
[ESLint file patterns are configuration-relative](https://eslint.org/docs/latest/use/configure/configuration-files); explicit `--config` can change their base to the working directory.
Use consistent execution paths, preserve dependency-directory ignores, and verify resolved rules for exempt and neighboring files.

The hooks currently name retired `mcp/shifter-db` and `mcp/aws` directories and cover only the retained `ngfw` package.
Replace those stale MCP hooks with the shared root lint invocation.
Trigger it for member JavaScript and root policy/dependency inputs; prevent pre-commit from appending incompatible filenames to the aggregate command.
Do not preserve missing coverage or implicit downloads as part of compatibility.

Use the repository's lint-job and test-job pattern without a matrix.
`mcp-lint` runs one `npm ci` and the root lint command; it owns the lint and security responsibilities.
`mcp-tests` runs one `npm ci` and the root test command; it owns the test responsibility.
The routing guard evaluates job-level `if` expressions, so only `mcp-tests` reads `inputs.skip_tests`.

The root test command delegates through native `npm test --workspaces`.
This preserves member working directories and the planner's explicit test selection.
Do not replace it with repository-wide `node --test` discovery or `--if-present`, which can hide a missing test script.
[npm workspace commands](https://docs.npmjs.com/cli/v10/using-npm/workspaces/) provide this delegation without a new runner or shell package list.
Keep both jobs blocking, with read-only repository permissions and pinned existing workflow actions.

Represent `mcp/**` with the existing generic quality-unit and job-reference schema.
Any MCP source, root manifest, root lock, or root ESLint change must select the complete MCP lane and Sonar analysis.
This deliberately checks all four small packages and preserves shared-helper fanout without a second dependency graph.
Before this change, classification rejected the three root files with `UnknownPathError`; a metadata exclusion would conceal the required checks.

Migrate matrix job references, `paths` exports, `if` expressions, and `needs` consistently.
The guard validates emitted output wiring and job reachability, not merely YAML syntax.
Reuse its existing generic non-matrix support; do not introduce dummy matrix members, permissive parsing, or another classifier.
Remove obsolete MCP matrix plumbing only where it has no remaining consumer, preserving unrelated quality routing and negative tests.

The `mcp` key and the `matrix` job selector have no consumer after this change.
Remove them from the contract schema, the classifier outputs, and the routing guard, so the contract rejects them.
ADR-003's skip-tests rule already names `mcp-lint` as an immune job.

Align `make test-mcp`, lane-parity assertions in `test_make_lanes.py`, and the documented command matrix with the same root scripts.

Use one Dependabot npm entry for `/mcp`, retaining its target branch, schedule, grouping, and update limits.
Point npm caching at `mcp/package-lock.json`; cache downloaded packages rather than credential-bearing runtime state or installed trees.
The existing OSV job discovers lockfiles recursively, so the root lock needs no new scanner.
Keep existing Sonar source scopes, exclusions, and security analysis; lock movement does not justify a new coverage harness or weaker gates.
Document changed workflow/hook enforcement in the ADR enforcement reference or registry in the implementation change.

## Supply chain data flow

```mermaid
flowchart LR
  subgraph ext[External: package and image registries]
    npm[npm registry]
    hub[Docker Hub node:24-slim index]
  end
  subgraph repo[Trust boundary: reviewed repository]
    manifests[Workspace manifests]
    lock[mcp/package-lock.json]
    docker[Portal Dockerfile digest pin]
  end
  subgraph ci[Trust boundary: CI runner, read-only token]
    ci_install[npm ci]
    tree[(node_modules)]
    checks[ESLint and node:test]
    osv[OSV lockfile scan]
  end
  manifests -- dependency ranges --> lock
  lock -- versions and integrity hashes --> ci_install
  npm -- package tarballs --> ci_install
  ci_install -- verified packages --> tree
  tree -- tools and libraries --> checks
  lock -- resolved versions --> osv
  hub -- image by digest --> docker
  checks -- pass or fail --> gate[Blocking quality result]
  osv -- advisories --> gate
```

| Threat | Control | Verification |
| --- | --- | --- |
| A tampered or substituted registry package | `npm ci` checks each tarball against the lock's integrity hash. | CI `npm ci` fails on a hash mismatch. |
| An unreviewed version change during lock consolidation | Seed the root lock from an existing member lock, then let npm add only workspace links. | Compare resolved versions with the four old locks; expect no change. |
| A known-vulnerable dependency | The `minimatch` override moves to the root, where npm applies it. OSV scans the root lock. | `npm ls minimatch` and the OSV job. |
| An implicit tool download | Hooks and CI call installed executables through npm scripts. | A missing install fails the hook. |
| An end-of-life runtime without security fixes | Node 24 in CI, engines, and the frontend build stage. | CI runs on Node 24; the image stage uses a digest-pinned `node:24-slim` index. |
| A changed base image | The Dockerfile pins the `node:24-slim` index digest. | Digest-only `FROM` under ADR-037-R2. |
| A tampered installer in a Packer image build | Signed apt repositories with pinned key digests, pinned installer digests, and a pinned Caldera commit. See [Packer installer downloads](rev1-build-deployment-provenance.md#packer-installer-downloads). | `TestVerifiedDownloads` in `shifter/packer/tests/test_packer.py`. |

## Security, runtime, and persistence layers

| Layer | Canonical control and required behavior |
| --- | --- |
| Client shape and environment | Retain direct `node mcp/<server>/index.js` commands and existing string-valued client `env` bindings. Keep profile names separate from credentials. No new runtime binding or dotenv loader is needed. |
| Host process and stdio | Keep separate processes and existing working-directory assumptions. Do not launch through `npm start`, `npx`, or a workspace-wide start script: banners can corrupt stdio, and lifecycle scripts add execution. Never put tokens or secret values in argv or shell tracing. |
| MCP request schemas | Reuse `ops/schemas.js`, the existing NGFW environment enum, planner schemas and `PLAN_ID_PATTERN`, and SDK validation. Preserve defaults and the shared `installToolSchemaDialectNormalizer` in all three servers. Do not copy schemas or add another JSON Schema conversion layer. |
| Authorization and policy shape | Reuse `loadPolicy`, `parsePolicy`, `profileFromEnv`, `registerTool`, and `validateApexCoverage`. Preserve strict nested Zod shapes, semantic class invariants, startup profile selection, untrusted-input gates, environment confirmation, approval, rate, and idempotency controls. |
| Policy location and compatibility | `ops/index.js` derives the repository root from `import.meta.url`. Preserve canonical `.bigrae.yaml` loading, `.shifter.yaml` fallback, and conflict rejection. Preserve `BIGRAE_OPS_PROFILE`/`SHIFTER_OPS_PROFILE` conflict checks; the npm root is not the policy root. |
| Secret handling | Keep `policy-gates.js` secret-handle wrapping and process-local resolution. Never combine server processes or expose raw secret handler results outside that wrapper. Unit fixtures use synthetic values only. |
| OS execution and workflow dispatch | Reuse shared `buildAwsArgv`/`awsExec` and the existing `ghExec`, repository resolver, and protected-ref checks. Preserve argv arrays, timeouts, JSON-as-one-argument, and child-environment-only GitHub token handling. Workspace setup must not call live tools. |
| Responses and errors | Keep the existing MCP `content`/`isError` envelopes, `PolicyError`, and AWS error construction. Do not introduce HTTP/DRF envelopes, duplicate exception classes, stack dumps, raw argv, or environment dumps. Existing raw error-message exposure needs caution, not amplification. |
| Audit and observability | Reuse `policy-audit.js`, `sanitizeArgs`, and `appendAuditRecord`. Preserve descriptor redaction, result/error classes, audit file mode 0600, directory mode 0700, and stderr-only diagnostics. Do not log secret handles' contents or raw tool inputs. |
| Persistence and state | Planner owns JSON files through `plansDir`, `confine`, and plan-ID validation. Retain `PLANNER_DIR`, its default location, and file formats. Preserve process-local gate caches; do not relocate state under the workspace or introduce a database/shared state store. |
| Product runtime validators | Platform runtime environment manifests, Django settings, Helm schemas, Terraform validators, public API authentication, and database migrations receive no new artifact here. Keep this tooling outside those runtime paths; a future binding or deployment change requires those owners' validation. |

Existing raw `e.message` responses and AWS stderr forwarding are not proof of complete ADR-014-R4 compliance.
This refactor must not add exposure; it does not authorize an error-contract redesign or claim to repair existing leakage.
Operator profile names and input validation are not authorization, as ADR-014-R2 states.
The workspace is also not a sandbox for privileged MCP execution or a participant-facing MCP deployment.

## Extensibility and evidence

Workspace membership is the execution seam; runtime dependencies remain a member concern.
A future member should require its manifest, tests, and membership declaration, without new CI matrices, Dependabot entries, or Makefile package lists.
Use native workspace selection for targeted diagnostics rather than adding a second package registry.
Keep lint differences as narrowly scoped entries in the one root configuration.
Configuration and repository paths must remain independent of a particular checkout location.

Implementation evidence must cover clean root installation, all member test scripts, and unchanged direct server launches with synthetic configuration.
Check MCP initialization and `tools/list` over real stdio, including schema dialects and tool inventories; do not invoke live cloud operations.
Reuse existing policy, tool-surface, audit, schema-dialect, argv roundtrip, script-execution, and planner confinement suites.
Reuse quality-ownership tests for root inputs, member changes, shared fanout, docs-only changes, output wiring, and failing checks.
Use existing negative-test patterns to show missing scripts, lint violations, or member test failures cannot produce a successful lane.
Run the required full ADR guard, actionlint for workflow changes, and explicit-path prose checks for changed guidance.

Non-goals are tool additions or renames, schema or response redesign, cloud operations, data migration, unrelated dependency upgrades, and package publication.
Also exclude a repository-wide npm workspace, a new task framework, named shared-package imports, and changes to other npm projects.
Keep private scenario content and operational evidence outside this public repository.
