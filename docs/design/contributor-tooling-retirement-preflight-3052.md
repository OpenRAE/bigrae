# Contributor tooling retirement boundary

Architecture preflight for [issue #3052](https://github.com/OpenRAE/bigrae/issues/3052).
Diataxis purpose: explanation. Inspected revision: `e23b7e25a`, 2026-12-11.
The delivery for #3052 removes the listed tools. The maintainer confirmed that no personal configuration runs the three hooks.
The issue has no attached requirement UID.

## Decision and scope

Retire the issue's listed tools without replacing their behavior.
Keep the current Ground Control workflow and configured enforcement.
Existing ADR-002, ADR-004-R24, ADR-022, and ADR-069 cover this change.
No new ADR, exception, abstraction, runtime contract, or policy schema is needed.

| Candidate | Source evidence and boundary |
| --- | --- |
| `.specify/` | The shell scripts create branches and feature documents, copy templates, and rewrite agent guidance. Their only execution references are internal. The constitution already identifies itself as historical. Do not execute these scripts to test retirement or copy their workflow into Ground Control. |
| `.claude/scripts/validate-trace.py` | Its AST extraction, claim records, JSON output, and CLI errors have no repository caller. These are contributor analysis records, not application DTOs or validation contracts. Do not move them into `shared` or replace them. |
| Three unconfigured hooks named by the issue | `.claude/settings.json` invokes only `protect_files.sh`, `ruff_format.sh`, and `adr_guard_hook.py`. Repository searches found no callers for the candidate hooks. The maintainer confirmed that no personal configuration runs them. |
| `scripts/update-coverage-readme.py` | The script reads coverage XML and replaces a marked README table. The README has no markers, and no workflow invokes the script. Its display badges are separate from CI coverage collection and enforcement. |

The issue requires maintainer confirmation before hook removal, and the maintainer gave it.
Claude Code reads hook definitions from configuration. A script that no configuration references is not a registered hook.
See the [hooks reference](https://code.claude.com/docs/en/hooks).
A newly found caller or supported interface invalidates the corresponding removal decision.
The issue does not authorize a wider unused-code sweep.

## Existing owners and security boundaries

| Layer | Canonical incumbent and required behavior |
| --- | --- |
| Workflow authority | `AGENTS.md`, `.ground-control.yaml`, and `.gc/plan-rules.md` remain authoritative. Ground Control already validates its complete configuration. Preserve its schema and canonical `github_repo`; do not add retirement keys or another workflow. |
| Agent permissions and hook input | Preserve `.claude/settings.json`, its permissions, and all three configured commands. Those hooks consume JSON tool input on stdin. The active protection, formatting, and ADR checks retain their current invocation and exit behavior. Removing an unconfigured AWS hook neither changes cloud IAM nor proves cloud-write protection. |
| Quality configuration shape | `.github/quality-path-filters.yaml` remains schema version 1. `scripts/quality_ownership/contract.py` owns parsing, contained relative paths, bounded patterns, specificity, and closed exclusion types. Remove only obsolete entries; preserve surviving units, responsibilities, and exclusions. No second parser or deletion exception belongs here. |
| CI routing and errors | `scripts/quality_ownership/classify_paths.py` omits deleted paths and checks rename destinations. It rejects unknown paths and ambiguous matches before writing job outputs. Preserve `ContractError`, `UnknownPathError`, native diagnostics, nonzero exits, and the independent `_quality.yml` self-check. No blanket success fallback or workflow rewrite is needed. |
| Whole-repository ownership | The ADR `quality-path-ownership` check validates the estate, stale patterns, blocking owners, and real workflow reachability. Retain the `.claude/**` exclusion because active hooks and skills remain. Do not broaden another exclusion to hide missing classification. |
| Prose configuration and generation | `.ste-required.txt` is an explicit required-page list, not a feature registry. `make docs-required` rejects missing or invalid entries. Retire only entries for removed templates. Keep the pinned local Vale and STE tools, existing checks, and remote analyzer disabled. |
| Secrets and process exposure | Preserve `protect_files.sh`, pre-commit private-key detection, gitleaks, and ADR secret-hygiene checks. Retirement needs no credentials, cloud call, external processing, or secret-file read. Use quoted repository paths; never pass tokens, personal configuration, or sensitive tool-input JSON through argv, logs, or review evidence. |
| Environment and runtime configuration | `SPECIFY_FEATURE` belongs only to the retiring shell workflow. It is not a platform environment binding. Do not alter the installation bundle, runtime env manifest, settings validators, cloud grants, Helm values, or Terraform inputs for this removal. |
| Application security and persistence | No application route, authentication or authorization policy, serializer, controller, service, repository, database, or API error envelope is traversed by this design. Preserve application validation, audit, and redaction unchanged. The source change is recorded through Git and the existing issue/PR workflow, without a new audit store or telemetry schema. |
| Build and host boundaries | The portal image copies application/package directories, not these root contributor files. No runtime packaging change is needed. Avoid running the retired generators: they can switch branches, write feature files, and rewrite `AGENTS.md` or other agent guidance. Do not modify global agent installations or personal hooks. |

## Reference and enforcement gotchas

The reference inventory exceeds the issue's evidence table.
At the inspected revision, the affected maintained references were:

- `.github/quality-path-filters.yaml`: the old spec directory and README generator exclusions.
- `.ste-required.txt`: five template paths.
- `docs/design/platform-helper-reduction-3043.md`: an instruction to update the retiring constitution.
- `docs/architecture/documentation-tool-adoption-2804.md`: the former generator and template inventory.
- `docs/architecture/contributor-documentation-design-2809.md`: template retention guidance and legacy authority wording.
- `docs/technical/dev/adr-enforcement.md`: the legacy-record applicability claim.

Distinguish a maintained instruction from a dated historical statement.
Correct current instructions and dangling links without rewriting historical evidence or changing unrelated obligations.
Retiring the constitution does not retire `shared.audit` or any current authorization rule.
Preserve unrelated agent guidance and any generated documents outside the listed retirement scope.

Hook deletions are guardrail changes under ADR-002-R1.
The delivery updates the existing ADR enforcement reference, because a design note alone does not satisfy `guardrail-docs`.
The registry and exceptions need no new entries because enforcement policy remains unchanged.

The estate check enumerates cached and non-ignored untracked paths through Git.
An unstaged filesystem deletion still appears in that index-derived inventory.
Judge retirement against the intended staged file set; do not weaken the checker to conceal this distinction.
The classifier separately includes deletions and both rename sides when checking handbook pairing.
Keep that behavior even though deleted paths do not select production jobs.

Changing the quality contract intentionally selects the full CI matrix.
Its independent workflow self-check must still run.
Removing a README display generator must not remove coverage XML producers, floors, uploads, or SonarCloud inputs.

## Extensibility and evidence limits

The next tool retirement uses existing bounded `paths` entries and the required-page list.
A future supported tool belongs in explicit agent hook configuration or the existing quality contract, according to its responsibility.
These are the existing extension points; no new parameter, tombstone registry, discovery service, or compatibility shim is needed.
Do not retain a stale pattern merely to reserve a deleted path for possible future reuse.

Use the existing quality-ownership tests for schema errors, stale patterns, deletion, rename, and fail-closed routing.
Their negative fixtures already mutate contracts and workflow wiring.
Retain the complete ADR guard and the repository's explicit-path prose checks as delivery evidence.
The stale-pattern and required-page checks failed on the deleted paths before the entries were removed. They pass on the final tree.

Non-goals include restoring Spec Kit, adding coverage badges, replacing trace validation, hardening hook parsers, and changing personal configuration.
Application behavior, requirements status, dependencies, cloud resources, publication, and merge decisions remain outside this issue's design boundary.
