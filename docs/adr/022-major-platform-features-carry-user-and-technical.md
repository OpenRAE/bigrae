# ADR-022: Major platform features carry user and technical documentation

## Status

Accepted.

## Scope

`repository`

## Decision

A repository-native documentation coverage manifest and an adr_guard check
enforce GEN-001. The docs/adr/documentation-coverage.yaml manifest lists each
major platform feature with at least one user doc and one technical doc. The
documentation-coverage check validates that each referenced doc exists under the
public docs tree. It also validates that the doc is not under a hidden path and
is reachable from an index.md.

'Major platform feature' is an issue/PR classification that the manifest
records, not a runtime model. The check enforces documentation existence and
discoverability, not prose depth; prose depth stays a review concern. The
docs/technical/architecture.md handbook holds the current architecture. Optional
drift_sources associations in the existing coverage manifest bind architecture
interfaces to their technical handbook pages. A changed boundary requires a
paired page review.

The stable operations handoff catalog uses the existing ADR-guard unittest
estate for its enforcement. These tests enforce the fixed RB001-RB022 inventory,
the required section structure, and index reachability. They also enforce the
escalation boundary and the read-only shell-example policy. The catalog adds no
second documentation manifest or runtime check.

## Rules

### ADR-022-R1

Every feature in docs/adr/documentation-coverage.yaml must declare at least one
user doc and at least one technical doc. Each referenced doc must exist under
the manifest's docs_root and must not live under a hidden path. Each referenced
doc must be linked from an index.md so it is discoverable. The check validates
the whole manifest on every run regardless of the changed-file set.

### ADR-022-R2

Architecture features may declare nonempty repository-relative drift_sources
globs. A change to a mapped interface requires review or update of its
corresponding published technical page in the same change. Removal or narrowing
of its association has the same requirement.

Full CI compares the complete PR diff, including deletions, against fetched base
history. It refuses an unverifiable comparison. The base mappings remain binding
during mapping changes. Structure and pairing are automated; maintainers review
accuracy. Quality path classification executes the same documentation check
before it emits job-selection outputs. It uses the full changed set, including
deletions, so filtered ADR-conformance routing cannot bypass handbook review.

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
