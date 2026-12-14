# ADR-005: Cloud expansion must preserve provider seams and AWS continuity

## Status

Accepted.

## Scope

`repository`

## Decision

New cloud-provider support must go through the shared cloud abstraction layers
and must not silently change the current AWS deployment paths. The original
deploy-branch routing rules are superseded by ADR-011; provider selection for
new OSS architecture work is driven by root configuration and backend bundles.

## Rules

### ADR-005-R1

Shared cloud factories must route supported providers through adapter packages
rather than provider-specific call sites in domain code. Whole-range
provision/destroy/pause/resume is governed by ADR-039's bundle-selected
range-substrate adapter, not exposed as a composition of public low-level cloud
factories.

### ADR-005-R2

Superseded by ADR-011: branch names are no longer the architectural source of
deployment target selection for OSS Shifter.

### ADR-005-R3

Superseded by ADR-011: backend validation should move to explicit backend-bundle
checks rather than provider-local deploy-branch fast paths.

### ADR-005-R4

Portal application code uses cloud services only through the cloud adapters
(#2871). Only `shared.cloud` and `shared.contracts.cloud` import `boto3`,
`botocore`, `google`, or `firebase_admin`. Repository-root `.importlinter`
enforces this with the `cloud-sdk-confined-to-adapters` protected contract. An
AWS-only or GCP-only integration stays a single module in `shared.cloud` instead
of a provider directory pair.

## Enforcement

- agent-policy
- ci

## Evidence

- `shifter/shifter_platform/shared/cloud/__init__.py`
- `shifter/engine/provisioner/cloud/__init__.py`
- `docs/architecture/unified-cloud-adapters-preflight-3058.md`
- `docs/architecture/cloud-sdk-confinement-preflight-2871.md`
- `.importlinter`
- `shifter/shifter_platform/config/settings.py`
- `shifter/shifter_platform/entrypoint.sh`
- `.github/workflows/deploy.yml`
- `platform/terraform/gcp/modules/platform-core/main.tf`
- `docs/architecture/root-configured-backend-bundles.md`
- `docs/architecture/provider-neutral-range-substrate.md`
- `platform/terraform/gcp/README.md`
- `docs/architecture/github-less-gcp-deployment-design-2571.md`
- `docs/technical/dev/ci-cd.md`
