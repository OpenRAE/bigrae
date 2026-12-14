# ADR-019: Tests mock external boundaries, not first-party topology

## Status

Accepted.

## Scope

`repository`

## Decision

New tests shall patch only real process, network, cloud, or framework transport
boundaries. First-party service functions, views, model helpers,
render/logging/transaction aliases, and other internal callables are observable
behavior dependencies and must not be patched as topology seams. Existing
internal patch debt is tracked in a committed baseline that may shrink but not
grow.

## Rules

### ADR-019-R1

Python tests must not introduce new first-party internal `patch()` or statically
resolvable `patch.object()` targets. The `boundary-mock-policy` ADR guard check
compares current internal patch counts against
`scripts/adr_guard/boundary_mock_baseline.json` and rejects baseline allowance
growth against the branch reference; process/network/cloud boundary patches
remain allowed. Orchestrators expose explicit high-level operation ports for
tests instead of requiring first-party monkeypatches. Issue #202 applied this
pattern to bootstrap CLI dispatch, GCP Terraform, and the GDC substrate and
reduced the ratchet from 618 to 465 without a replacement exception.

## Enforcement

- pre-commit
- ci
- agent-policy

## Evidence

- `scripts/adr_guard/adr_guard.py`
- `scripts/adr_guard/boundary_mock_baseline.json`
- `scripts/adr_guard/tests/test_adr_guard.py`
- `scripts/bootstrap/cli.py`
- `scripts/bootstrap/gcp_control_plane.py`
- `scripts/bootstrap/tests/test_cli.py`
- `scripts/bootstrap/tests/test_gcp_control_plane.py`
- `docs/adr/README.md`
- `docs/technical/dev/adr-enforcement.md`
