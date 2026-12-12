# Python workspace boundary

This explanation records the preflight for [issue #3061](https://github.com/OpenRAE/bigrae/issues/3061) at revision `061e97c56`.
It describes implementation constraints, not completed consolidation or an implementation plan.
The issue has no requirement UID section at this baseline.
Existing ADR-001, ADR-002, ADR-004, ADR-012, ADR-032, and ADR-037 govern the change.
This record adds no ADR rule, checker, exception, or runtime support claim.

## Resolution and runtime boundaries

Use a non-distributable root with an explicit workspace member list.
Keep dependency declarations, build backends, extras, test configuration, and tool configuration with their owning packages.
Workspace membership does not authorize an application import or make another member a runtime dependency.

Preserve Python 3.12 support in the shared resolution.
The recommended workspace contains these current packages:

| Paths | Project names |
| --- | --- |
| `shifter/engine/provisioner`, `shifter/engine/openvpn` | `provisioner`, `shifter-openvpn` |
| `shifter/installation` | `installation` |
| `shifter/shifter_adapter_sdk`, `shifter/shifter_client` | `bigrae-adapter-sdk`, `bigrae-client` |
| `scripts/bootstrap`, `scripts/gcp` | `bootstrap`, `gcp-scripts` |
| `scripts/check_layer_imports`, `scripts/check_rds_pending_modifications` | `check-layer-imports`, `check-rds-pending-modifications` |
| `scripts/assert_portal_inspection`, `scripts/handle_sd_replacement` | `assert-portal-inspection`, `handle-sd-replacement` |
| `uat/event-load-harness`, `uat/range-functional-smoke` | `event-load-harness`, `range-functional-smoke` |

Keep three independent resolutions:

| Excluded project | Reason |
| --- | --- |
| `shifter/shifter_platform` | Its `>=3.14,<3.15` requirement would remove Python 3.12 from the workspace resolution. The provisioner and deployer images still run Python 3.12. |
| `shifter/packer` | It has the same 3.14-only requirement. Its preparation image runs Python 3.14. |
| `platform/terraform/modules/portal/eks/lambda` | Its `==3.12.*` requirement would restrict every workspace member to Python 3.12. The Lambda artifact has a separate runtime and target-wheel contract. |

This yields one workspace lock and three independent locks, replacing the 15 existing locks.
The client becomes a member even though it currently has no independent lock.
The SDK already resolves it through a path source.
Record the exclusions and reasons in the issue during implementation, as its acceptance criteria require.

The SDK and client `legacy/pyproject.toml` files describe compatibility distributions.
Keep them outside membership and preserve their published dependency metadata without adding development locks solely for this migration.
Installed tools under `.tools/` are not first-party members.
Avoid broad recursive member globs that absorb these projects or later unrelated tools.
Issues #2405 and #2878 own utility retirement; include only packages that still exist when implementation lands.

uv intersects member Python requirements; selecting `--package` or `--python` does not create another resolution domain.
An offline synthetic check with local uv 0.11.8 confirmed a 3.14-only lock and an unsatisfiable intersection with the Lambda.
The [uv workspace reference](https://docs.astral.sh/uv/concepts/projects/workspaces/) documents this behavior.
Do not lower declared Python requirements, upgrade container runtimes, or add false markers to obtain one lock.
Reconsider an exclusion only when the owning runtime contract changes.

## Package selection and configuration ownership

Replace the existing local dependency sources with `{ workspace = true }` for member-to-member edges.
Reuse the declared dependency or group edge; do not make every member depend on every other member.
Keep the SDK's client edge in its `client-runtime` group.
Keep application projects without build backends uninstalled; do not introduce backend or package-discovery changes to consolidate locks.

Every install, export, and subsequent run needs the same selected package, extras, groups, and interpreter.
Use project names from the table for `--package`, rather than directory names.
Preserve the working directory for pytest discovery, Django commands, Ruff, coverage paths, and relative file access.
`--project` discovers a project; it does not change the process working directory.
Do not replace package-local test settings, coverage floors, warning filters, or shared `ruff.toml` with root-wide settings.

Keep production exports free of default groups unless a runtime group is explicitly required.
`--no-dev` disables only `dev`; the SDK also defaults to `client-runtime`.
Use the existing `--no-default-groups` pattern where all development groups must be absent.
The SDK tests still need both supported extras and the client group where currently selected.
The provisioner's `debugpy` and OpenVPN test dependency stay outside the production selection.
UAT cloud extras remain opt-in.

Resolution constraints belong to the resolution root.
uv ignores member `constraint-dependencies` during workspace resolution, as documented in its [settings reference](https://docs.astral.sh/uv/reference/settings/#constraint-dependencies).
The excluded platform retains its transitive security floors, exact Twisted exception, and Django compatibility ceiling.
Any constraints introduced into a future workspace member, including #3060's cloud dependency constraints, must remain effective at the workspace root.
Do not replace dependency constraints with overrides that hide incompatibility.
Preserve the exact RAES and environment-pack pair and its existing conformance checks.

## Repository and host consumers

| Consumer | Required boundary |
| --- | --- |
| `Makefile`; `_quality.yml`; `release-gcp.yml`; `packer-gcp.yml`; `adapter-sdk-release.yml` | Select the intended member and lock. Preserve package-local execution directories, reports, extras, service markers, and release restrictions. |
| Root tool invocations in `Makefile` and `_quality.yml` | Existing `uv run --python 3.11 --with ...` guard commands and Python 3.12 chart commands must avoid ambient workspace synchronization. Use uv's `--no-project` for intentionally independent tool runs. |
| Workspace `.venv`, `scripts/setup-worktree.sh`, `.claude/hooks/ruff_format.sh` | A shared lock normally shares a root environment. Repeated exact syncs replace its package selection. Do not retain stale package environments or share a mutable environment across worktrees. |
| Parallel local commands | Use an explicit `UV_PROJECT_ENVIRONMENT` per concurrent selection when isolation is needed. Apply it consistently to sync and run. Relative environment paths resolve from the workspace root. |
| `.github/quality-path-filters.yaml`, `scripts/quality_ownership/contract.py`, `classify_paths.py` | Classify root `pyproject.toml` and `uv.lock`, and route changes to all affected member consumers. Existing classification rejects both root paths. Reuse its schema and `force_full_matrix` mechanism rather than a second dependency router. |
| `deploy.yml` change filters and `_quality.yml` image jobs | A root lock change must reach the deployer and provisioner image validation, not only unit tests. Do not add tenant deployment or broaden cloud permissions. |
| `.github/dependabot.yml` | One workspace uv entry at `/`, plus entries for the three retained lock roots. Preserve `dev`, scheduling, grouping, labels, and Conventional Commit policy. Keep other ecosystems unchanged. |
| `_quality.yml` OSV scan and existing image scans | Retain automatic discovery of the root and excluded locks, SARIF output, policy, and blocking failures. Lock presence does not prove the installed runtime is safe. |
| Documentation and hidden guidance | Reconcile maintained commands in local setup, testing, bootstrap, SDK, UAT, release, and operator references. Preserve historical evidence as historical. Guardrail changes require the existing ADR documentation pairing. |

The root environment must not become an undeclared source of Django, pytest plugins, SDK dependencies, or credentials.
Keep isolated-wheel tests and isolated process imports authoritative for standalone packages.
Do not use `--all-packages`, `--all-groups`, or `--inexact` as a general compatibility fix.
Pin the actual image interpreter when qualifying exports; the resolver's local interpreter is insufficient evidence of target compatibility.

## Build and supply chain boundary

Issue #3060 owns cloud extras, frozen image exports, removal of requirements locks, and retirement of `scripts/check_provisioner_locks/`.
Its pyprojects, Dockerfiles, tests, hook, and CI changes overlap this issue.
The combined result must have one dependency authority per resolution domain and one export path per image.
Do not preserve a second compile or rebuild the retired consistency checker for workspace use.

The provisioner currently builds with context `shifter/`; it cannot copy a root lock through `../`.
The deployer already uses repository-root context and a Dockerfile-specific allowlist.
Use that existing context pattern for the provisioner if its build needs root metadata.
Update its actual build callers, including release CI and `tests/test_dockerfile.py`, together with the Dockerfile.
The excluded portal and preparation projects need no context expansion merely because this workspace exists.
Keep `SMOKE_CONTEXT` and `SMOKE_DOCKERFILE` in the existing stack-smoke harness as its variation points.

Builders need the authoritative root lock and the metadata needed to select the member at consistent relative paths.
Check lock freshness in the complete checkout with `uv lock --check` or an equivalent locked operation.
`--frozen` avoids lock updates but does not establish freshness in a partial build context.
Use the [uv Docker guidance](https://docs.astral.sh/uv/guides/integration/docker/#intermediate-layers-in-workspaces) for this distinction.
Do not generate a second, reduced workspace manifest or resolve dependencies inside the runtime image.

Keep hashed exports and `--require-hashes`, with wheel-only installs where already required.
Preserve the portal's narrow, hash-verified `py-ubjson` source exception.
Exclude first-party workspace records from external requirements only where existing explicit source copies provide those modules.
The deployer already excludes `installation` while retaining its third-party closure.
Do not use `--prune` to remove those transitive dependencies or export editable paths into a hash-only install.
Preserve installation's `canonical_*` package mappings, copied `shared.contracts`, and existing import paths.

Use Dockerfile-specific allowlists for expanded contexts.
Keep `.env` files, virtual environments, credentials, deployment bundles, Terraform state and values, private packs, and unrelated source out.
Never solve missing metadata with unrestricted `COPY .`.
Keep non-root execution, immutable application files, writable runtime volumes, digest pins, SBOMs, provenance, and vulnerability gates.
The Lambda keeps its deterministic zip, Python 3.12 manylinux target, hashes, RDS CA checks, and existing Signer flow in `openfga_rotation_package.py`.
The OpenVPN container does not install its Python test project; workspace membership must not add Python tooling to that runtime.

## Runtime security and data contracts

Dependency changes pass these existing boundaries without adding another schema or validator:

| Layer and canonical owner | Required invariant |
| --- | --- |
| Authentication and authorization: `config/_drf_settings.py`, `shared/api_tokens/authentication.py`, `shared/control_identity.py`, `shared/authorization/` | Preserve credential kinds, principal scope, revocation, provider authentication, and authorization checks. Sharing a lock grants no runtime authority. |
| Installation input: `installation/schema.py`, `loader.py`, selected backend bundle | Retain closed Pydantic shapes, duplicate YAML key rejection, backend settings validation, and provider secret-reference grammar. Run these through the installed package too. |
| Worker and SDK inputs: `shared/contracts/`, `shifter_adapter_sdk/runtime.py`, `preparation.py` | Retain canonical strict/closed models, binding shapes, digests, signed grants, field secrecy, and result validation. A dependency upgrade must not change accepted inputs or serialization. |
| Runtime environment: `installation/runtime_inventory.py`, `scripts/gcp/render_runtime_env.py`, `shared/cloud/sensitive_env.py`, `shared/cloud/kubernetes/_job_manifest.py` | Preserve string-valued env bindings, registered runtime keys, Secret references, workload identities, and `split_env` classification. Workspace controls belong to tooling, not tenant runtime configuration. |
| OS and subprocesses: `scripts/bootstrap/bootstrap_core.py` | Reuse argv validation, verified child environments, `run_cmd`, secret-stdin handling, and sanitized failures. Keep credentials out of argv, dependency URLs, lockfiles, build arguments, and command logs. |
| Errors and observability: `installation/errors.py`, `shared/contracts/exceptions.py`, `shared/api/errors.py`, `shared/log_sanitize.py` | Keep `ConfigIssue` and `InstallationConfigError`, existing domain exception identity, bounded API envelopes, and sanitized logs. Do not expose rejected secret values or raw provider output. |
| Persistence and workflow: existing domain services, repositories and models, operation outboxes and result envelopes | Preserve transaction boundaries, schema versions, retries, audit placement, and workflow ownership. No workspace-specific persistence, migration, DTO, controller, or service is needed. |
| Distribution and import isolation: `.importlinter`, provisioner and SDK packaging tests | Retain application-free contracts and SDK wheels. A shared developer environment cannot prove missing dependencies are absent from shipped images. |

No new package index, credential flow, hosting destination, or publication authority follows from consolidation.
Keep SDK trusted publishing and release-image identity in their current workflows and protected environments.
The extensibility seam is existing package metadata plus explicit member selection, runtime extras, and environment selection.
A new compatible package changes that configuration; an incompatible runtime keeps its own resolution.
Do not create a workspace service, custom resolver, package registry, or parallel configuration schema.

## Evidence and limits

Reuse `scripts/adr_guard/tests/test_deploy_workflow.py` and the existing quality-ownership tests for root-only change routing.
Reuse provisioner `tests/test_django_free_contracts.py` and `tests/test_dockerfile.py` for runtime exclusion, imports, and image security.
Their assertions against retired requirements files must follow the selected production export, not the entire workspace lock.
Reuse SDK `tests/test_packaging.py` for offline exports, isolated wheels, both namespace aliases, and application-free execution.
Reuse bootstrap `tests/test_openfga_rotation_package.py` for the excluded Lambda artifact.
Retain platform dependency-security tests and `tests/shared/raes/test_plan_provisioner_parity.py` for excluded lock and contract pins.

Run the existing package suites with their current markers, coverage, Ruff, typing, and Import Linter policies.
Negative routing probes must show root lock changes select consumers; altered selection must fail the existing runtime-exclusion checks.

Full architecture validation remains `python3 scripts/adr_guard/adr_guard.py --all --level ci`.
Workflow edits also require `actionlint`; documentation uses the explicit-path checks in `CONTRIBUTING.md`.
Actual Python 3.12 and 3.14 artifact installs, wheel qualification, image builds, and scans remain implementation evidence.
The current Lambda unit lane borrows the platform environment; it does not establish Python 3.12 artifact compatibility.
This preflight does not run those artifacts or prove that the combined third-party graph resolves.
Resolution conflicts must be reported and explained, not bypassed with weaker security floors or widened package selections.

## Non-goals

Do not change runtime Python versions, public dependencies, SDK releases, RAES contracts, tenant configuration, authentication, persistence, or lifecycle behavior.
Do not retire utility packages, redesign CI, merge release workflows, publish artifacts, or deploy a tenant under this issue.
Do not move source modules, create a root application distribution, or consolidate all Python tool policy into one pyproject.
Dependency version changes require review against security floors and the existing compatibility checks.
Fewer lock lines and a green developer environment are not acceptance evidence for runtime equivalence.
