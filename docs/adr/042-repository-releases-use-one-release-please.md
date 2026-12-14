# ADR-042: Repository releases use one Release Please umbrella lineage

## Status

Accepted.

## Scope

`repository`

## Decision

Shifter has one umbrella SemVer release line coordinated by Release Please on
protected main. A release is a vX.Y.Z source tag plus GitHub Release created by
the Release Please action on merge of its release PR (mirroring the sibling RAES
repos), not a deployment or independently published component set. Each release
also publishes the GCP release for its commit through release-gcp.yml (ADR-070, #2660).
Release Please is the sole CHANGELOG.md writer after a lossless final Towncrier
transition; Conventional Commit signals must survive the feature-to-dev and
dev-to-main merge topology. Component package/chart versions and OCI
digest-based deployment identity remain separate contracts.

## Rules

### ADR-042-R1

Release Please MUST configure exactly one root package for the Shifter umbrella
release. The root manifest records last released state and the simple releaser's
root version.txt is its committed mirror; Python, Node, Helm, Terraform, schema,
protocol, and migration versions MUST NOT be swept into the umbrella bump unless
a later ADR establishes an independently published lifecycle.

### ADR-042-R2

A Shifter release is a vX.Y.Z tag and GitHub Release bound to one protected-main
source commit, created by the Release Please action via the ephemeral
GITHUB_TOKEN (mirroring the sibling RAES repos); a CI-managed release tag is not
required to carry a GPG/OIDC signature. Release creation MUST NOT deploy,
publish packages or images, mint cloud credentials, or replace ADR-037's exact
OCI digest and source-revision deployment identity. One exception (#2660): a
created release calls .github/workflows/release-gcp.yml (ADR-070-R1,
ADR-004-R23) for the tagged commit. That workflow publishes the GCP release
images with the workflow GITHUB_TOKEN and no cloud identity, and it deploys
nothing. Existing tags are immutable and a mismatched same-version tag fails
closed.

### ADR-042-R3

Release Please is the sole CHANGELOG.md writer after cutover. Every pending
Towncrier fragment MUST first be consumed into a correctly rendered final
transition release with a matching tag/Release, after which towncrier.toml,
changelog.d, its template, merge driver, fragment gates, and fragment guidance
are retired together; a hybrid or silent fragment deletion is prohibited.

### ADR-042-R4

The release signal is the Conventional Commit subject preserved on main: feat is
minor, fix/perf is patch, and an explicit breaking marker is major; non-release
maintenance and the retained Keep-a-Changelog types
(security/added/changed/deprecated/removed/fixed) do not bump. Feature PRs to
dev MUST be title-validated and squash-merged with that title as the commit
subject, while dev-to-main promotion preserves those commits. The prior blanket
exemption for PRs targeting dev is removed (pr-title-lint runs on PRs to dev);
only dev-to-main promotion PRs, whose title never becomes a release commit, are
left unlinted.

### ADR-042-R5

Release automation runs from protected main on a GitHub-hosted runner,
serializes writes, uses full-SHA-pinned actions and job-scoped least privilege,
and prefers ephemeral GITHUB_TOKEN plus OIDC signing over a PAT or static key.
Untrusted titles/API data are parsed as data; tokens and signing material never
enter argv, URLs, generated files, release notes, artifacts, summaries, or logs.

### ADR-042-R6

The main-only release commit returns to dev through one narrowly identified,
human-merged back-merge PR. Automation may update its dedicated branch
idempotently but MUST NOT force-update main/dev, auto-merge through required
checks, or create a release loop from dev synchronization.

### ADR-042-R7

Ground Control release-please mode is selected by the canonical root
release-please-config.json signal. Shifter removes its fragment plan rule but
MUST NOT add a duplicate changelog_mode schema key or retain a separate fragment
validator/rendering path.

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1776`
- [Release Please Preflight (#1776)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/release-please-preflight-1776.md)
- `docs/architecture/release-fragment-retirement-3048.md`
- `docs/DEVELOPMENT_WORKFLOW.md`
- `release-please-config.json`
- `.release-please-manifest.json`
- `.github/workflows/release-please.yml`
- `CHANGELOG.md`
- `.gc/plan-rules.md`
- `.github/workflows/pr-title-lint.yml`
- `docs/architecture/rev1-build-deployment-provenance.md`
