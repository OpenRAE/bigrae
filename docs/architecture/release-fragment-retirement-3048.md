# Release fragment retirement (#3048)

Architecture preflight, 2026-12-11. Inspected revision:
`57e0cf6c99a477160100f72dfcc373bb9b6a8d27`.
[Issue #3048](https://github.com/OpenRAE/bigrae/issues/3048) defines the scope.
This explanation records constraints, not an implementation plan or delivery evidence.

## Ownership and evidence

Apply ADR-042-R3 through R7. Release Please remains the sole root changelog writer.
The change retires unused fragments and their configuration; it introduces no release mechanism, schema, or exception.
Keep the existing root package, version manifest, release workflow, and Conventional Commit title rules.

There are 20 fragments at this revision. Their filenames do not reliably identify the implementing PR.
For example, `2861.added.md` arrived in #2889, and `2924.added.md` and `2928.added.md` arrived together in #2925.
Preserve one reconciliation entry per fragment in the issue, even when several entries share one commit.
Use the fragment filename, exact commit SHA or release-note location, and a concise disposition.

This issue record is the evidence destination; no permanent second ledger or fragment archive is needed.
Check every distinct behavior within a fragment; one broad commit title does not prove complete coverage.

A fragment's addition commit is not necessarily its implementation or release evidence.
The addition of `1580.added.md` is a documentation-only commit.
The addition subjects for `1638.added.md` and `1839.changed.md` are not Conventional Commit headers.
The addition of `535.changed.md` uses `refactor`, which does not normally produce a release entry.
Check the actual behavior and retained history rather than inferring coverage from a filename or commit date.

Historical notes describe their original revision, not current support.
Record superseded behavior with its retained history; do not restore retired features to make a fragment current.

The issue permits a Conventional Commit reference or an existing release note.
Record which evidence is present. A valid commit, promotion to `main`, and a published release are separate facts.

Several newer fragments already have entries in the checked-in 4.2.0 release section.
The addition commit for `2936.added.md`, `5a2d800df`, is absent from the cached `origin/main` ancestry.
Do not label it released on that evidence. Remote release metadata was unavailable during this preflight.

Missing user-visible coverage needs an explicit disposition before retirement can be considered lossless.
An unverified source commit is not proof of coverage. A `chore` cleanup commit does not recover omitted release notes.
Use the existing Release Please correction boundary described in the original [release preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/release-please-preflight-1776.md).
Do not edit generated release sections, fabricate old commits, move tags, or repeat the original transition release.
Release creation and publication remain separately authorized operations.

## Cross-cutting boundaries

| Layer | Canonical owner and required behavior |
| --- | --- |
| Release configuration | `release-please-config.json`, `.release-please-manifest.json`, `version.txt`, and `.github/workflows/release-please.yml` own versioning and generation. Keep their existing single-package shapes. A fragment is not an input to them. |
| ADR registry shape | `docs/adr/index.yaml` uses JSON syntax despite its extension. Preserve the existing schema, `_load_json_yaml` parser, and `check_adr_registry` validation. This preflight adds only an evidence path to ADR-042. |
| Commit validation | `.github/workflows/pr-title-lint.yml` and `docs/DEVELOPMENT_WORKFLOW.md` own commit grammar and release signals. A title accepted by the validator need not produce release notes. Keep feature subjects through promotion. |
| Documentation configuration | Vale owns `.vale.ini`; Make owns the `docs-report` recipe. Remove only the obsolete fragment exclusions. Preserve root and provisioner changelog exclusions, policy-text exclusions, and local STE configuration. |
| Architecture validation | `_identity_boundary_message` in `scripts/adr_guard/_guard/checks/documentation.py` owns the relevant exemption. Remove only the fragment path branch. Preserve the root changelog and historical-preflight exemptions and all current identity checks. |
| Guard errors and reporting | Reuse `_guard/_common.py`'s `Violation` and `_guard/_cli.py`'s existing text/JSON output and exit status. No exception hierarchy, report format, telemetry, application logger, or audit store is needed. |
| Host and subprocess inputs | Keep the Makefile's NUL-delimited Git selection, quoted argument arrays, `./` path operands, temporary-file cleanup, and failure propagation. Treat commit bodies, fragment text, PR fields, and filenames as data, never shell commands. |
| Authentication and secrets | Repository evidence uses the configured `OpenRAE/bigrae` identity and existing GitHub authentication. No new credential, cloud authority, PAT, env binding, or application setting is needed. Tokens must remain outside argv, URLs, files, evidence, and logs. |
| Public evidence | AGENTS.md's private-content boundary applies to the reconciliation. Use numeric filenames, commit identities, and generic behavior descriptions. Do not copy raw fragments, private scenario identities, tenant details, cloud asset identifiers, or historical operational evidence into new public records. |
| Security checks | Keep `.gitleaks.toml`, the private-key pre-commit hook, and the ADR guard's `no-live-cloud-identifiers` and `no-agent-attribution` checks. A historical disclosure is not permission to repeat it in new guidance or issue evidence. |
| Quality ownership | `.github/quality-path-filters.yaml` and the existing quality classifier own routing. Guard Python uses the existing ADR guard lint/security/test jobs; Vale/Make changes use the native documentation workflow. Do not introduce another classifier. |

Application controllers, DTOs, services, repositories, database records, auth policies, and API error envelopes are untouched.
The environment manifest and installation config validators are therefore outside the data path.
Do not add settings or env variables to route this repository maintenance through application configuration.
Git/tool failures remain native diagnostic failures; do not report them as successful empty selections.

## Scope, extension seams, and verification limits

The three live fragment references are in `.vale.ini`, `Makefile`, and the ADR documentation check.
Current enforcement prose also promises retained-fragment exclusions in `docs/technical/dev/adr-enforcement.md`.
Update that prose with the removal so it describes the remaining exclusions accurately.
Guard-source changes require matching ADR or enforcement documentation in the same change under ADR-002-R1.

Historical notes, immutable changelog entries, and contributor prohibitions are not active fragment configuration.
Preserve them. A repository-wide zero-match search would incorrectly require changing release history and removing useful prohibitions.
Do not remove the root changelog's identity exemption merely because a fragment exemption becomes obsolete.

Extensibility already belongs in the root package configuration, supported Release Please corrections, and the existing documentation path selectors.
Any evidence helper should accept repository path and revision as inputs; it must not encode this checkout, owner, or a filename-to-PR assumption.
A helper is not required for 20 entries. Do not add a changelog-mode switch, custom release parser, fragment consumer, or deletion service.
No additional runtime abstraction or configuration parameter is justified.

Use `scripts/adr_guard/tests/test_documentation_tools.py` for Make argument and failure behavior.
Use `LilraeIdentityBoundaryTests` in `scripts/adr_guard/tests/test_adr_guard.py` for current-prose rejection and retained-history exemptions.
If the predicate changes, verify both rejection of current false claims and acceptance of unchanged release history.
Mutation-check any changed predicate against those outcomes; an absence-only assertion does not prove the boundary.

Run the full CI-level ADR guard and explicit-path Vale/STE checks on changed guidance.
Reuse the existing guard Python lint/format checks for implementation changes.
Deleted fragment paths must not be sent to prose tools as existing files.
Local checks cannot establish remote publication or completeness of the issue's reconciliation.

Non-goals are application changes, new release tooling, historical prose rewrites, dependency upgrades, and release-policy redesign.
Do not publish releases, deploy tenants, alter workflow permissions, weaken checks, or restore Towncrier as part of this cleanup.
