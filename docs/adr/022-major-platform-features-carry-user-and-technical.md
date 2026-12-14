# ADR-022: Major platform features carry user and technical documentation

## Status

Accepted.

## Scope

`repository`

## Decision

GEN-001 is enforced by a repo-native documentation coverage manifest plus an
adr_guard check. Each major platform feature is enumerated in
docs/adr/documentation-coverage.yaml with at least one user doc and one
technical doc; the documentation-coverage check validates that every referenced
doc exists under the public docs tree, is not under a \_deprecated/hidden path,
and is reachable from an index.md. 'Major platform feature' is an issue/PR
classification recorded in the manifest, not a runtime model; the check enforces
documentation existence and discoverability, not prose depth (that stays a
review concern). Current architecture is maintained at
docs/technical/architecture.md. Optional drift_sources associations in the
existing coverage manifest bind architecture interfaces to their technical
handbook pages; changed boundaries require a paired page review. The stable
operations handoff catalog uses the existing ADR-guard unittest estate to
enforce its fixed RB001-RB022 inventory, required section structure, index
reachability, escalation boundary, and read-only shell-example policy without
introducing a second documentation manifest or runtime check.

## Rules

### ADR-022-R1

Every feature in docs/adr/documentation-coverage.yaml must declare at least one
user doc and at least one technical doc. Each referenced doc must exist under
the manifest's docs_root, must not live under a \_deprecated or hidden path, and
must be linked from an index.md so it is discoverable. The check validates the
whole manifest on every run regardless of the changed-file set.

### ADR-022-R2

Architecture features may declare nonempty repository-relative drift_sources
globs. Changes to a mapped interface, or removal/narrowing of its association,
require review/update of its corresponding published technical page in the same
change. Full CI compares the complete PR diff including deletions against
fetched base history and refuses an unverifiable comparison; the base mappings
remain binding during mapping changes. Structure and pairing are automated;
maintainers review accuracy. Quality path classification executes the same
documentation check before emitting job-selection outputs, using the full
changed set including deletions, so filtered ADR-conformance routing cannot
bypass handbook review.

## Enforcement

- pre-commit
- ci
- agent-policy

## Evidence

- `docs/adr/documentation-coverage.yaml`
- `scripts/adr_guard/adr_guard.py`
- `scripts/adr_guard/tests/test_adr_guard.py`
- `docs/technical/dev/adr-enforcement.md`
- `docs/technical/architecture.md`
- `docs/technical/handbook/scenario-contract-transition.md`
- `.github/CODEOWNERS`
- `scripts/quality_ownership/classify_paths.py`
- `scripts/adr_guard/tests/test_quality_path_ownership.py`
- `scripts/adr_guard/_guard/checks/_documentation_drift.py`
- `docs/runbooks/index.md`
- `scripts/adr_guard/tests/test_operations_runbooks.py`
