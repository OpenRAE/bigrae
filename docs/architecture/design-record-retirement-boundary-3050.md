# Design-record retirement boundary (#3050)

Architecture preflight, 2026-12-11, at `57e0cf6c9`.
Diataxis purpose: explanation for contributors.
[Issue #3050](https://github.com/OpenRAE/bigrae/issues/3050) defines the cleanup scope.
This guidance changes no runtime behavior and makes no completed removal decisions.

## Decision and authority

Retain records of current or planned behavior in `docs/architecture/` and `docs/design/`.
Remove records whose behavior and decisions are wholly retired or superseded.
Git history and the owning issues preserve removed records; do not create another archive tree.
Completion of an issue does not retire its design, and an old proposal is not necessarily abandoned.
Keywords, dates, filenames, and inbound reference counts are evidence, not removal rules.

The retention guidance in [#2808](architecture-history-documentation-2808.md) needs a scoped amendment in the cleanup delivery.
ADR-038's decision and rule R2 also say internal records stay in the repository.
Amend that existing policy explicitly; retain its single-site and publication boundaries.
ADR-038-R3 governs relocations, not permission to delete or rewrite accepted decisions.
No new ADR, schema, runtime abstraction, or validator is needed.

The delivery needs one keep/remove decision per issue-numbered record and for both named artifact families.
Record the path, reason, and current source or superseding authority in the issue's reviewable evidence.
Distinguish filename numbers from issue associations in titles and bodies, including non-Markdown companions.
The issue's counts describe an earlier snapshot; derive the review set from this checkout's tracked files.
Do not treat the feature coverage manifest or `.ste-required.txt` as the disposition inventory.

## Boundaries that affect removal

| Surface | Required distinction |
| --- | --- |
| Retired ACES records | ADR-024 and `shifter/shifter_platform/openapi/v1.retirements.json` establish the RAES cutover. Removing old explanations must preserve current RAES ownership and retirement enforcement. |
| Current requirement traces | `PLAT-007` remains `ACTIVE` but names the ACES inventory, triage, and former guard tests. Reconcile those references with actual current behavior. Removing a document does not retire the requirement or prove replacement coverage. |
| Historical token design | `api-token-authentication-677.md` explicitly yields to #2316. Current credential guidance is `docs/technical/shifter_platform/access-credentials.md`; preserve that authority when removing old references. |
| Model-access family | ADR-068 records broker removal and retains the #2274 gateway selection as proposed work. Its replacement evaluation describes planned behavior. Assess that record separately from the removed broker's examples and implementation designs. |
| Model-access consumers | Tracked source searches found no readers for `example-policy.*.json`, `canonical-json-v1-vector.json`, or `weighted-rendezvous-v1-vectors.json`. The issue's test-consumer warning and #2808's consumer claim are stale at this baseline. Recheck consumers at the implementation revision. |
| Model-access traceability | `PLAT-202` is `DEPRECATED`, but its traceability still names broker documents and a vector. Remove dangling targets without reactivating the requirement or claiming a replacement implements it. |
| Design-system examples | The six files in `docs/design/design-system/` are examples. The SPA loads `shifter/shifter_platform/frontend/src/index.css` through `src/main.tsx`. Remove no product styles or accessibility obligations on that basis. |
| Accepted rules and evidence | ADR-029 cites the example README; ADR-059/060/061/068 cite model-access records. An evidence link does not require keeping a retired artifact. Preserve rule IDs, decision status, supersession, and current obligations while repairing evidence. |
| Feature documentation | The `tenant-artifact-preparation` coverage entry names `architecture/raes-in-tenant-artifact-preparation-design-1583.md`. A completed issue or a numbered filename does not make this current feature design disposable. |
| Separate cleanup | #3049 owns deprecated documentation, internal notes/plans, and historical UAT artifacts. It is open at this baseline. Reconcile shared policy edits without absorbing that cleanup or assuming its deletions already happened. |

Preserve applied migrations, frozen published contract snapshots, Terraform history, legal notices, and generated release history.
These are not design records selected by this issue.
Do not rewrite historical snapshots or `CHANGELOG.md` to make a text search empty.
Distinguish inert historical path mentions from maintained links or executable readers.
Any unresolved conflict with a required removal needs an explicit scope decision, not a weakened immutability rule.

Replacement requirement traces must use valid link types for their existing status.
Use `DOCUMENTS` for historical or gap references; do not add `IMPLEMENTS` links to deprecated requirements.

## Existing owners and cross-cutting gates

The data flow is repository edits, local checks, reviewed Git changes, then the existing documentation build.
There is no application request, credential issuance, database write, or deployment operation.
Reuse the [#2808 cross-cutting boundaries](architecture-history-documentation-2808.md#canonical-owners-and-validation-boundaries) with these retirement-specific constraints.

| Layer | Canonical incumbent and required behavior |
| --- | --- |
| Decision and requirement shapes | `docs/adr/index.yaml` and `exceptions.yaml` use JSON syntax. `scripts/adr_guard/_guard/checks/adr_registry.py` and its contract helpers validate their existing shapes. Preserve typed interface contracts. Requirement frontmatter and traceability remain the requirement record; this cleanup changes no lifecycle status by inference. |
| Coverage and base comparison | `documentation.py` and `_documentation_drift.py` own coverage validation and source-to-handbook pairing. Preserve user/technical coverage, index reachability, relative path containment, and obligations retained from base mappings. Retarget current coverage to a truthful existing page; do not delete a live feature entry to pass. |
| Prose path validation | `Makefile` target `docs-required` rejects missing or non-Markdown entries in `.ste-required.txt`. Remove deleted entries and use rename destinations. Check edited prose through `.vale.ini` and doc-tools v0.1.0, with explicit paths. Keep its remote analyzer and dictionary disabled. |
| Link and render boundary | `mkdocs.yml`, `docs/requirements.txt`, and `make docs-build` own rendering. Link and anchor failures can be informational even with `--strict`. Check removed targets separately, including relative links, fragments, extensionless links, HTML references, and repository URLs. |
| Repository-wide consumers | Search tracked files, including hidden guidance, requirement traces, ADR prose/evidence, coverage, code comments, script diagnostics, generated inputs, and both indexes. Search full paths and relative/basename forms. A search confined to Markdown misses machine and host consumers. |
| Authorization and publication | `.github/workflows/docs.yml` and `vale.yml` keep PR checks under `contents: read`. Pages publishing has separate permissions and conditions. Preserve action pins and those conditions; a local build grants no publishing authority. |
| Secrets and privacy | Existing gitleaks, private-key, and ADR identifier checks remain in force. Off-site documentation is still repository content. Use synthetic evidence; do not copy private details into new prose, disposition tables, issues, or logs. Deletion does not purge Git history. No new processing service or hosting is needed. |
| Host and configuration | Use quoted, repository-relative paths and existing NUL-delimited Git selection. Never execute historical commands to validate their prose. No credential belongs in argv, tracing, or new environment variables. MkDocs custom YAML tags remain inputs to its established builder. |
| Errors and observations | Keep native findings and nonzero tool exits. Report missing tools separately from content failures. Use existing issue/PR evidence for revision, selected files, results, and limitations; no new exception hierarchy, telemetry, or audit store. |
| Quality ownership | `.github/quality-path-filters.yaml` and `scripts/quality_ownership/` own routing. ADR registry edits are guardrail work under ADR-002. Removing a stale citation must not remove a live guard, add a bypass, or weaken CI classification. |

Application authentication, DTOs, serializers, controllers, services, repositories, and persistence need no changes.
Runtime environment shapes remain owned by `config/_runtime_env.py`, `_env_manifest.py`, and `env-manifest.json` under `shifter/shifter_platform/`.
API errors, application logging, and audit remain with `shared/api/errors.py`, `shared/exceptions.py`, `config/_logging_config.py`, and `shared/audit/`.
Do not import those application layers into documentation tooling.
The design satisfies their boundary by creating no runtime input, configuration, or error surface.

## Verification, extensibility, and non-goals

The full ADR guard validates registry structure and policy, not every evidence target or every document's current meaning.
The strict site build also cannot establish complete link integrity, especially for excluded architecture and design records.
Both required checks complement source review and removed-target searches; neither replaces them.
Use the existing explicit-path Vale and STE commands for edited Markdown.
Review meaning, decision authority, and Diataxis purpose separately from those automated checks.

The extension seam is the reviewed set of repository-relative paths, not a fixed count or hard-coded subsystem list.
A later retirement can use the same per-record evidence and existing validation entrypoints.
Do not add a lifecycle database, frontmatter taxonomy, second manifest, custom link crawler, or keyword deletion script.
Changes to existing `drift_sources` still use the manifest's current schema and base-comparison rules.

This preflight does not perform the disposition inventory, delete records, amend accepted ADR policy, or prove cleanup acceptance.
The implementation boundary is selected documentation and the references that would otherwise become dangling.
It excludes product behavior, supported authentication, runtime schemas, migrations, deployment settings, service dependencies, and publication.
Retired prose is not authority to restore retired code, activate a planned gateway, or broaden this issue into another cleanup.
