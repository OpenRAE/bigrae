# ADR-002: Guardrail changes must remain documented

## Status

Accepted.

## Scope

`repository`

## Decision

Changes to enforcement and workflow files must include matching ADR or developer
documentation updates.

## Rules

### ADR-002-R1

Guardrail file changes must update docs/adr or the developer ADR enforcement
docs in the same change.

### ADR-002-R2

Commit messages and tracked text must not contain AI/agent promotional or
authorship attribution markers. Canonical Ground Control review, finding,
decision, readiness and final-report records, and the required factual review
attestation in a PR body's Ground Control Checks section, may identify the
reviewer engine. This narrow review exception does not permit branded branch or
issue/PR titles, promotional wording, generated-by footers or AI co-author
trailers.

### ADR-002-R3

The local pre-commit boundary is intentionally limited to commit-message policy,
file hygiene, private-key and gitleaks secret detection, and lightweight
language formatting/linting. Repository-wide type checks, architecture and
policy guards, IaC validation/security scanners, migration checks, and test
suites run as blocking CI quality gates instead of being repeated during commit.
Moving a guard out of pre-commit is valid only when CI executes the live
production check, not merely that guard's unit tests.

### ADR-002-R4

Each ADR in `docs/adr/index.yaml` has exactly one Markdown record,
`docs/adr/<NNN>-<slug>.md`. The index holds only the ADR identifier, the status,
and the rule identifiers with their check identifiers. The record holds the ADR
prose and one `### <rule-id>` heading with text for each indexed rule.

## Enforcement

- pre-commit
- ci
- agent-policy

## Evidence

- `docs/adr/README.md`
- `docs/technical/dev/adr-enforcement.md`
- `docs/design/adr-markdown-registry-preflight-2884.md`
- `scripts/adr_guard/_guard/checks/adr_records.py`
- `scripts/adr_guard/_guard/checks/adr_registry.py`
