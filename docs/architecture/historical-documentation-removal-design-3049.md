# Historical documentation removal boundary (#3049)

Architecture preflight, 2026-12-14, at `a1dbd59ec1b869200779bd822184cb1dcce4ede5`.
Diataxis purpose: explanation for contributors.
[Issue #3049](https://github.com/OpenRAE/bigrae/issues/3049) defines the removal scope.
This note records design constraints. It does not perform the cleanup or amend accepted policy.

## Decision and authority

Remove the issue's selected historical artifacts from the current tree.
Git history and owning issues remain their historical record; do not create another archive or hosting destination.
Retain current decisions, contracts, operating guidance, requirements, and live qualification harnesses.
Removing an explanation does not retire the behavior it explains or change a requirement's status.

The checkout already contains #2884's ADR representation change through PR #3132.
Rule prose and evidence now belong to individual Markdown ADRs, not `docs/adr/index.yaml`.
The index contains identifiers, statuses, and check associations only.
Do not restore prose fields or a second decision registry to repair references.

The implementation must explicitly reconcile [ADR-038](../adr/038-documentation-is-a-single-public-mkdocs-site-on.md), its decision, and rule R2 with removal.
Its current text still requires retention of deprecated content and scratch directories.
Keep the single public site, active internal design records, and machine registries.

Rule R3 governs verbatim relocations; deletion is not relocation and does not authorize rewriting accepted decisions.
Amend the conflicting retention statements in [#2808](architecture-history-documentation-2808.md), including its family table and exclusion guidance.
Keep [#3050's separate boundary](design-record-retirement-boundary-3050.md) for retiring records of wholly superseded behavior.
No new ADR, application abstraction, lifecycle schema, or exception is needed.

At this revision, the named scope contains 397 tracked files: 371 deprecated records, 17 notes, four plans, and five named artifacts.
These are inspection results, not constants for a deletion script or acceptance threshold.
Use the issue's exact scope and tracked files, including hidden files and non-Markdown assets.

## References, meaning, and traceability

Classify each surviving reference by its purpose:

| Purpose | Required treatment |
| --- | --- |
| Current rule or operating guidance | Point to the owning current ADR or maintained task/reference page. Verify that it carries the needed meaning. |
| Historical evidence | Use the owning issue or a commit permalink to the retained bytes. Branch URLs and relative links into removed trees will break. |
| Unique meaning behind an active rule | Preserve the minimum public invariant in the owning current decision. A dead citation must not silently erase an obligation. |
| Repository-path traceability | Keep targets as existing repository paths of the declared kind. A historical URL is not a replacement `DOCUMENTATION` path. |
| Obsolete routing or configuration entry | Remove the stale entry without weakening checks for remaining content. |

For commit links, verify the target file and anchor at the chosen immutable revision.
That revision identifies document bytes; it does not prove which runtime or deployment the document assessed.
Do not treat prior disclosure as permission to repeat private details, even in a historical link label or review record.
Use public decision references and synthetic explanations where historical evidence crosses that boundary.

`GEN-002` must retain its governance statement and lifecycle.
Its current `DOCUMENTS` link to `docs/technical/dev/adr-enforcement.md` already provides the required enforcement reference.
Avoid adding a duplicate link when retiring the implemented plan's trace.
Other affected requirements include `PLAT-202`, `PLAT-2011`, and `PLAT-106`; inspect both traceability and ordinary prose.
`PLAT-202` is deprecated: repairing its targets must not reactivate it or add implementation claims.

Where a removed trace describes history or a gap, retain that meaning through a valid issue reference or truthful current documentation.
Requirement frontmatter and traceability remain the record; do not create a replacement status database.

## Existing owners and cross-cutting boundaries

The flow is reviewed repository edits, existing local and CI checks, then the existing documentation build.
It introduces no application request, new executable input, credential, database write, or deployment operation.

| Layer | Canonical incumbent and required boundary |
| --- | --- |
| ADR shapes and contracts | `scripts/adr_guard/_guard/checks/adr_records.py` and `adr_registry.py` own record discovery, rule headings, index shape, and contract parsing. Preserve IDs, statuses, check associations, and typed interface-contract JSON. Use existing contract validators; citation repair does not authorize contract changes. |
| Waivers and policy | `docs/adr/exceptions.yaml` and the guard's `_common.py` own exception loading, expiry, and filtering. Repair stale evidence in reasons without changing paths, fingerprints, owners, expiry, or waived checks. Terraform Checkov skip comments are policy inputs too: preserve their check IDs and substantive rationale. |
| Coverage and drift | `documentation.py`, `_documentation_drift.py`, and `docs/adr/documentation-coverage.yaml` own coverage and source-to-handbook pairing. Preserve shape checks, path containment, hidden-path rejection, existing index reachability, configured drift-target exclusions, and base-mapping obligations. Do not remove a live feature entry to pass. |
| Obsolete directory logic | Remove the deleted-tree constant, deleted entries from current-prose sets, the removed-record exemption, and the notice matcher used only by deleted records. Keep retained current-prose entries and `lilrae-identity-boundary` registration, canonical ADR lookup, and release-history treatment. Keep general hidden-path protections when removing directory-specific checks. |
| Quality ownership | `.github/quality-path-filters.yaml` and `scripts/quality_ownership/contract.py` own fail-closed routing and stale-pattern checks. The two removed UAT artifacts have narrow exclusions; remove those entries without broadening exclusions. `classify_paths.py` already omits deletions from job ownership but includes them for handbook pairing. Reuse this behavior. |
| Writing inputs | `.ste-required.txt`, `.vale.ini`, the root Makefile, and doc-tools v0.1.0 own prose checks. Four required-page entries target the removed families. Drop those entries; keep missing-path failure and checks for remaining pages. Use explicit changed paths and keep remote analysis disabled. |
| Site configuration | `mkdocs.yml`, `docs/requirements.txt`, and `make docs-build` own the single site. Remove only obsolete exclusions and retention comments; keep exclusions for retained internal records and registries, including the architecture inventory exception. Preserve surviving URLs and useful anchors. |
| Workflow authentication | `.github/workflows/docs.yml`, `vale.yml`, and `_quality.yml` own builds, prose checks, and conformance. Preserve PR `contents: read`, pinned actions, independent guard checks, and separate Pages permissions and publication conditions. Local checks do not authorize publication. |
| Secret handling and disclosure | Existing gitleaks, private-key checks, and ADR identifier checks remain in force. Do not read secret files, execute retained prompts, or copy screenshots and private evidence into replacement guidance or diagnostics. Deletion is not a purge of Git history. No new service or data transfer is needed. |
| Host and parsers | Use quoted repository-relative paths and existing NUL-delimited Git selection, including filenames with spaces. Restrict searches to this repository. Historical shell, SQL, prompts, and configuration examples remain inert. Keep the existing safe YAML reader for MkDocs custom tags; add no evaluation, shell interpolation, token in argv, or credential tracing. |
| Errors and observations | Reuse `Violation`, `_cli.py` text/JSON output, native tool findings, and nonzero exits. Quality routing retains `ContractError` and `UnknownPathError` before output emission. Record revision, checks, and limits in existing review evidence; do not dump documents or introduce error classes, telemetry, or an audit store. |

Application authentication, serializers, DTOs, controllers, services, repositories, and persistence need no changes.
Runtime environment shapes remain owned by `config/_runtime_env.py`, `_env_manifest.py`, and `env-manifest.json` under `shifter/shifter_platform/`.
This design passes that boundary by adding no runtime setting, secret reference, or environment binding.
API envelopes and logging remain owned by `shared/api/errors.py`, `shared/exceptions.py`, `config/_logging_config.py`, and `shared/audit/` there.
Documentation tooling must not import those application layers or change their error and logging behavior.

## Whole-repository gotchas and verification

Inspect ADR prose and evidence, exception reasons, requirement prose and traces, both documentation indexes, hidden guidance, and source comments.
References also occur in MCP policy files, deployment helpers, Terraform descriptions, validation error messages, and a Checkov waiver.
Preserve executable logic, validation meaning, and waiver scope when changing those citations.
`scripts/adr_guard/tests/test_adr_guard.py` also asserts an exact deleted-document citation in ADR-008; retain meaningful decision coverage when repairing that assertion.

The provisioner's `gcp/range_cell/escape_checks.py` names a removed record by basename alone.
Full-prefix searches miss that reference, relative links, escaped Markdown paths, encoded filenames, fragments, and extensionless links.
Review matches in context: generic attachment filenames and same-named current pages are not consumers of removed artifacts.

Keep `CHANGELOG.md` and other protected generated or frozen records unchanged.
Historical basename mentions in release history are not maintained navigation or executable consumers.
Do not rewrite release history to make a text search empty.

Necessary historical references may include removed paths inside immutable commit URLs; acceptance concerns dangling current-tree references.
Do not introduce a permanent link crawler, new archive denylist, or another removal manifest.

`uat/README.md` must continue to route readers to supported QA protocols and the two live harness families.
Do not remove their executable code, tests, safety boundaries, or sample report with the selected historical artifacts.
Never execute old UAT scripts, SQL, deployment commands, or prompts to validate their documentation.

The implementation needs the full ADR guard and the existing guard test suite, including documentation-tool and quality-ownership tests.
Replace tests tied only to deleted records with meaningful retained-boundary coverage where needed; do not delete the whole guard suite.
Negative cases must still reject hidden or missing coverage targets, malformed records, invalid current terminology, and weakened routing.
Mutation checks on changed guard behavior must show that retained protections still fail when bypassed.
Use the repository's existing explicit-path Vale and STE commands for edited Markdown.
Review Diataxis purpose, meaning, and privacy separately from those three automated STE checks.

`make docs-build` remains required for the cleanup, but `--strict` cannot prove link integrity here.
MkDocs classifies missing links and anchors as informational, and internal design records are excluded from rendering.
Check surviving targets independently and search all removed-target forms after edits.
Run the relevant stack-native checks when reference changes touch Python, Terraform, workflows, or charts, as `AGENTS.md` requires.
Do not weaken the existing gates to accommodate a documentation cleanup.

## Extension seam and non-goals

The extension seam is a reviewed set of repository-relative removal paths and their reference purposes, derived from the tracked tree.
Future retirements can use the same checks and issue evidence without a fixed file count or subsystem list.
Publication exclusions remain parameters in `mkdocs.yml`; drift relationships remain parameters in the existing coverage manifest.
Do not replace the removed directory constant with another hard-coded archive name or broaden this issue into a coverage-validator redesign.

This preflight does not remove artifacts, amend ADR policy, repair references, or claim cleanup acceptance.
The implementation boundary is selected historical content, affected references, obsolete configuration, and guard logic specific to removed records.
Non-goals include runtime changes, schema migrations, new workflows, history rewriting, secret remediation, publication, and unrelated document retirement.
Completion dates, old filenames, and excluded-site status alone do not authorize additional deletions.
