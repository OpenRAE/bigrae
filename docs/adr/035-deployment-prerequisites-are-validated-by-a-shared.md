# ADR-035: Deployment prerequisites are validated by a shared fail-safe preflight

## Status

Accepted.

## Scope

`repository`

## Decision

A single shared preflight (scripts/bootstrap/preflight.py) is the authoritative
check that operator deployment prerequisites -- tools and external deployment
input bundle configuration -- are present before any Terraform apply or account
side effect, rather than failing lazily mid-run. The operator CLI runs it
interactively by default (confirming the manual prerequisites it cannot
machine-verify, such as cloud authentication and DNS access) and headlessly off
a TTY or with --headless, and `shifter-config doctor` runs it in local headless
mode. GitHub Actions tenant deploy preflight (`--mode ci`) is retired with the
AWS (#2573, ADR-073) and GCP (#2672, ADR-070) workflow deploy paths and fails
closed.

## Rules

### ADR-035-R1

Deployment prerequisites are declared once in the shared preflight spec
(scripts/bootstrap/preflight.py) and enforced by the deploy CLI
(`preflight_gate` at the start of bootstrap/terraform/full and `deploy.py
preflight`) and `shifter-config doctor`. A deploy path must not reintroduce a
parallel, divergent prerequisite check. For GCP, local preflight validates the
deployment input bundle (--store or --inputs) with the same loader that
deploy.py gcp-deploy uses (ADR-070).

### ADR-035-R2

A missing required prerequisite fails the deploy up front (non-zero exit);
optional prerequisites warn. Prerequisite opt-outs are explicit and logged in
the deployment bundle (for example `settings.operator_bootstrap.enabled:
false`), never silent.

### ADR-035-R3

Since AWS (#2573, ADR-073) and GCP (#2672, ADR-070) retired GitHub Actions
tenant deployments, `scripts/bootstrap/preflight.py` checks zero CI deploy
secrets on both clouds, defaults standalone CLI execution to `local` mode, fails
closed in `ci` mode, and validates operator CLI tools plus the external
deployment input bundle (`scripts/bootstrap/tests/test_preflight.py`).

## Enforcement

- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1575`
- `scripts/bootstrap/preflight.py`
- `scripts/bootstrap/tests/test_preflight.py`
- `docs/dev/deploy-secrets.md`
