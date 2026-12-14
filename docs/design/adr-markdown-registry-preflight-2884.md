# ADR Markdown and registry boundary (#2884)

Architecture preflight, 2026-12-14, at `c5084cce5`.
Diataxis purpose: explanation for contributors.
[Issue #2884](https://github.com/OpenRAE/bigrae/issues/2884) requests a representation change, not a change to accepted architecture policy.

## Decision and authority

Keep one Markdown decision record per indexed ADR, including deprecated and superseded ADRs.
Keep `docs/adr/index.yaml` as JSON-compatible YAML, read through the existing standard-library JSON boundary.
Reduce each index entry to `id`, `status`, and `rules`.
Each rule retains only `id` and `checks`; this preserves the existing rule-to-check relationship without retaining prose.
Do not flatten these relationships into an ADR-wide check list.

For example, the index representation is:

```json
[
  {
    "id": "ADR-001",
    "status": "accepted",
    "rules": [
      {"id": "ADR-001-R1", "checks": ["layer-imports"]}
    ]
  }
]
```

The Markdown record owns the title, scope, decision, rule descriptions, enforcement explanation, evidence, and supersession links.
Use the existing numbered filename convention, such as `001-service-boundaries.md`, and retain existing ADR filenames and heading links.
Resolve the record by the validated numeric ADR identifier and require exactly one matching Markdown file directly under `docs/adr/`.
The slug is descriptive, not identity; filename discovery must not depend on a title or a fixed ADR count.
Non-record files, including `README.md`, are not ADRs.

Give each rule its own heading, such as `### ADR-001-R1`, followed by readable prose.
Use that exact heading form with the unchanged rule ID, outside code fences.
Rule IDs in examples, links, or code blocks do not declare rules.
The index remains the machine authority for status and check associations; visible status and supersession notes must agree with it.
Do not add another frontmatter status database or copy the check lists into the Markdown rules.

The baseline contains 76 ADRs, 431 rules, 364 empty check lists, and 16 numbered Markdown records.
These are inspection results, not constants or acceptance thresholds.
Merge each existing record with its indexed rules; do not overwrite its rationale, dated amendments, evidence, or useful anchors.
Resolve conflicting statements explicitly in review; migration does not authorize a new policy decision.
Preserve obligations, conditions, identifiers, ordering, and literal commands while wrapping prose for readable diffs.

## Executable contracts and validation

Five ADRs carry typed `interface_contract` objects: ADR-032, ADR-039, ADR-051, ADR-054, and ADR-055.
Their values are executable governance inputs, not ordinary rule descriptions.
Keep each object in its owning Markdown record as one JSON code block under a dedicated `Interface contract` heading.
Retain every key, value, type, contract kind, and version.
Require exactly one contract block where `REQUIRED_INTERFACE_CONTRACTS` requires it, including superseded ADR-054.
Ambiguous, missing, unreadable, or malformed contracts must fail the registry check.

Use `json.loads` for the object and the existing `validate_interface_contract` dispatcher for its meaning.
Reuse `adr_registry_contracts.py`, `adr_registry_special_contracts.py`, and `adr_registry_contract_support.py`; do not recreate their schemas in a Markdown validator.
A small reader for the declared heading and fence format is sufficient; do not build a general Markdown parser or documentation framework.
Do not use executable YAML constructors, evaluate content, resolve remote includes, or import application models to read ADRs.

Extend the existing `adr-registry` boundary to validate the combined index and records, regardless of changed-file scope.
Reject malformed container types before accessing fields, unsupported index fields, invalid IDs, duplicates, and rules assigned to another ADR.
Require string statuses and check identifiers, and require `checks` to be a list while preserving empty lists.

Require equality between declared rule headings and indexed rule IDs, with a nonempty description for every declared rule.
Reject missing, duplicate, or unindexed numbered ADR records and filename/title identifier disagreement.
Reject duplicate JSON object keys rather than silently accepting a replacement value.
Treat invalid UTF-8 and file-read errors as normal registry findings, not an empty document or a traceback.

Check identifiers are data, never commands to execute or imports to resolve.
Some identifiers name separate CI checks or individual tests rather than entries in `CHECKS`.
Preserve them and all empty check lists; an empty list is neither a waiver nor proof that policy is unenforced.
Do not require every identifier to exist in the ADR guard's dispatch table.

## Data flow

All flows stay inside the trust boundary of the reviewed repository and its CI runner.
The guard reads files and writes findings; it writes no repository file.

```mermaid
flowchart LR
  author[Contributor] -- "pull request diff" --> repo
  subgraph boundary[Trust boundary: reviewed repository and CI runner]
    repo[(Git checkout)]
    index[(docs/adr/index.yaml)]
    records[(docs/adr/NNN-slug.md records)]
    exceptions[(docs/adr/exceptions.yaml)]
    reader[adr_records reader]
    registry[adr-registry check]
    lilrae[lilrae-identity-boundary check]
    repo --> index & records & exceptions
    index -- "ADR ids, statuses, rule ids, check ids" --> reader
    records -- "headings, rule text, contract JSON" --> reader
    reader -- "parsed index and records" --> registry
    exceptions -- "rule ids" --> registry
    reader -- "ADR-024 record path" --> lilrae
    records -- "ADR-024 prose" --> lilrae
  end
  registry -- "violations" --> ci[CI status and local hook output]
  lilrae -- "violations" --> ci
  records -- "Markdown pages" --> site[MkDocs build]
```

## Repository-wide owners and security boundaries

The data flow is reviewed repository files, the existing ADR guard, and the existing documentation build.
Git remains the persistence and review record; this change adds no application request or deployment input.

| Layer | Canonical incumbent and required boundary |
| --- | --- |
| Registry shape and record lookup | `scripts/adr_guard/_guard/checks/adr_registry.py` owns loading and structural findings through `load_adr_registry`. Keep one shared reader for its consumers. Validate identifiers before deriving filenames. Require resolved record paths to stay inside the checkout's `docs/adr/`, including symlink targets. |
| Typed contracts | `REQUIRED_INTERFACE_CONTRACTS` and `validate_interface_contract` retain required kinds and exact typed values. Extract JSON once, then call these validators. Supersession does not bypass retained structural enforcement. |
| Waivers | `_common.py` owns `load_adr_exceptions`, expiry validation, and `filter_excepted_violations`. Keep `exceptions.yaml` unchanged in role and shape. Preserve rule IDs, owners, reasons, paths, checks, fingerprints, and inclusive expiry behavior. Empty per-ADR `exceptions` arrays are not a second waiver store. |
| Existing prose consumer | `documentation.py` reads ADR-024's decision and a specific rule through `_adr024_registry_prose`. Move that read to the canonical record reader. Preserve targeted and full scans and the rule's current-prose classification; merely scanning all Markdown does not preserve every existing obligation. |
| Errors and observations | Reuse `Violation`, `adr-registry`, `ADR-REGISTRY`, and `_cli.py` text/JSON output with nonzero failure exits. Attribute record errors to the record path. Report paths, identifiers, and parser locations without dumping complete documents or contract objects. No new exception hierarchy, log service, or audit store is needed. |
| Secrets and private material | Preserve gitleaks, private-key detection, `cloud_identifiers.py`, and existing redacted diagnostics. Review moved content before copying it: historical disclosure does not authorize repeating private pack identities or operational evidence. Use synthetic references and retain private evidence with its owner. |
| Host and operating system | Use repository-relative paths and fixed argument lists through existing tooling. Record contents, check IDs, links, and historical commands remain inert data. No shell evaluation, token in argv, credential tracing, network resolution, or new environment binding is needed. |
| Quality ownership and authorization | `.github/quality-path-filters.yaml` already assigns `docs/adr/**` and guard code to the ADR tooling unit. `_quality.yml` owns conformance, guard tests, Ruff, and Bandit. Preserve independent `guard_selfcheck`, action pins, `contents: read`, and non-skippable conformance. `.github/CODEOWNERS` already covers ADR files. |
| Local workflow | `.pre-commit-config.yaml`, `.claude/hooks/adr_guard_hook.py`, `.claude/skills/adr-check/SKILL.md`, and `.gc/plan-rules.md` consume the existing guard entrypoint. Preserve the CLI and facade; update maintained format guidance without adding a parallel workflow or weakening gates. |
| Publication and rendering | `mkdocs.yml` excludes `adr/*.yaml` but serves ADR Markdown. `.github/workflows/docs.yml` owns the build and separate Pages publication authority. Review newly exposed prose and typed contract contents before migration; inclusion is a publication change even when the source was already tracked. Do not remove exclusions, enable includes, or publish a preview to make this work. |
| Writing and discoverability | `CONTRIBUTING.md`, `.vale.ini`, and doc-tools v0.1.0 own explicit-path prose checks. Preserve meaning independently of automated style results. Keep the ADR guide and developer enforcement reference accurate. The feature coverage manifest and `.ste-required.txt` keep their existing purposes. |
| Application boundaries | Controllers, DTOs, services, repositories, database migrations, and application authentication need no changes. Runtime configuration remains with `config/_runtime_env.py`, `_env_manifest.py`, and `env-manifest.json` under `shifter/shifter_platform/`. Do not add documentation settings to those schemas. |
| Runtime errors and logging | `shared/exceptions.py`, `shared/errors.py`, `shared/api/errors.py`, `config/_logging_config.py`, and `shared/audit/` remain application owners. Their boundary is satisfied by introducing no runtime input, API response, secret, or application dependency. Do not import them into contributor tooling or change API error envelopes. |

The existing ADR-024 prose consumer needs special care because it selects prose by registry identity today.
Its classification and extraction cannot silently disappear when the index no longer contains that prose.
Keep any necessary extraction in the canonical reader, rather than a second file-discovery or contract-parsing implementation.

Public documentation eligibility does not authorize copying prohibited private content or transferring source to a new service.
If content cannot be safely preserved as public ADR prose, record that conflict for a maintainer decision before moving it.
Do not conceal a content change inside a mechanical conversion or add broad scanner exclusions.

## Extensibility, evidence, and limits

The extension seams are the existing numeric filename convention, rule-to-check associations, and versioned contract-kind dispatcher.
A new ADR or another existing check reference requires data changes, not edits to a hard-coded ADR inventory.
A future contract kind extends `REQUIRED_INTERFACE_CONTRACTS`, the existing dispatcher, and its behavior tests together.
Do not introduce a plugin mechanism, configurable parser language, status service, generated mirror, or second registry.

Migration evidence must reconcile every baseline ADR and rule ID, status, check association, contract object, and retained supersession relationship.
Compare semantic content independently from Markdown formatting; a passing guard alone cannot prove that rule prose survived.
Use temporary repositories and real file reads in `scripts/adr_guard/tests/test_adr_guard.py` for boundary behavior.
Retain existing contract mutation tests, exception-expiry tests, ADR-024 behavior, and facade compatibility.
Add negative cases for missing or duplicate records/rules/contracts, malformed shapes and encoding, escaping paths, and forbidden prose in the index.
Tests must prove rejection and preserved behavior, not assert new prose strings or stale totals.

The delivery needs the full ADR guard, the existing guard test lane, and the configured Ruff/Bandit checks when guard code changes.
Use explicit-path Vale and STE checks for maintained prose and the existing strict MkDocs build for changed published records.
Check links and anchors separately: MkDocs currently reports several link failures as informational even in strict mode.
Preserved policy wording is not permission for broad style suppression or an unrelated rewrite.

This preflight does not migrate the registry, create the missing ADRs, change statuses, or implement #2884.
The implementation boundary is ADR representation, its existing readers, focused tests, and directly affected contributor references.
Non-goals include new architecture rules, new enforcement for every unchecked rule, waiver renewal, runtime changes, deployment changes, and publication.
Accepted policy, executable enforcement, implementation evidence, and live qualification remain distinct concepts.
