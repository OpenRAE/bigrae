# ADR-012: Python per-function complexity is bounded by Ruff C901

## Status

Accepted.

## Scope

`repository`

## Decision

Every lint-scoped Python package enforces a hard per-function McCabe complexity
limit via Ruff's C901 rule. The repo-wide threshold is 15 (matching SonarCloud's
default cognitive-complexity threshold). The repository-root `ruff.toml` sets
the rule and the threshold for the packages that extend it. Ruff enforces the
limit in CI and in the pre-commit hooks.

## Rules

### ADR-012-R1

The repository-root ruff.toml enables C901 and sets lint.mccabe.max-complexity
to the repo-wide threshold. Each package that uses the shared policy extends
this file and does not disable C901 or raise the limit. A package can set a
lower limit.

### ADR-012-R2

New violations are not exempted by default; they must be refactored or the gate
fails. A new per-function `# noqa: C901` exemption requires explicit reviewer
agreement. Code review enforces this rule.

### ADR-012-R3

A change to the repo-wide threshold updates lint.mccabe.max-complexity in the
repository-root ruff.toml.

## Enforcement

- pre-commit
- ci
- agent-policy

## Evidence

- `ruff.toml`
- `docs/architecture/root-ruff-config-design-3054.md`
- [Python Complexity Gate Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/python-complexity-gate-preflight.md)
- `shifter/shifter_platform/pyproject.toml`
- `shifter/engine/provisioner/pyproject.toml`
- `shifter/packer/pyproject.toml`
- `shifter/installation/pyproject.toml`
- `scripts/bootstrap/pyproject.toml`
- `scripts/gcp/pyproject.toml`
- `scripts/check_layer_imports/pyproject.toml`
- `scripts/check_rds_pending_modifications/pyproject.toml`
- `shifter/shifter_platform/cms/services.py`
- `shifter/shifter_platform/ctf/services/participant.py`
- `shifter/shifter_platform/ctf/services/submission.py`
- `shifter/shifter_platform/ctf/views.py`
- `shifter/engine/provisioner/main.py`
- `shifter/engine/provisioner/orchestrators/setup/orchestrator.py`
