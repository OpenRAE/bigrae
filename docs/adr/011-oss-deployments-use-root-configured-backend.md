# ADR-011: OSS deployments use root-configured backend bundles

## Status

Accepted.

## Scope

`repository`

## Decision

OSS Shifter deployment intent is selected by a root installation configuration
and a backend bundle. A backend bundle is the public OSS unit of backend
selection and owns its runtime settings, infrastructure entrypoints, validation
checks, required secrets, health checks, and setup documentation. Branch names
must not be the architectural source of deployment target selection.

## Rules

### ADR-011-R1

One root installation config is the authoritative source for backend selection
and deployment-level settings.

### ADR-011-R2

Backend bundles are the default OSS selection unit; low-level provider
capability composition remains an internal implementation detail unless a later
ADR introduces an advanced public mode.

### ADR-011-R3

Branch names must not determine deployment targets. CI may validate backend
bundles, but deployment behavior is selected by explicit config or invocation.

### ADR-011-R4

Runtime provider and capability adapter selection must be derived from validated
backend configuration while preserving shared service boundaries and adapter
protocols. Per-range provision/destroy/pause/resume uses ADR-039's single
bundle-selected range-substrate adapter; backend-bundle metadata, task dispatch,
and the runtime substrate implementation remain distinct concerns.

### ADR-011-R5

AWS and GCP backend migrations must preserve existing security controls,
identity boundaries, network isolation, and architecture guardrails unless a
later ADR records an intentional change.

### ADR-011-R6

This repository models one standalone OSS Shifter deployment; cross-install
orchestration concepts are outside the OSS app model.

### ADR-011-R7

\[Retired by #2573: no GitHub workflow deploys AWS and no committed AWS
terraform.tfvars exists. deploy.py aws-deploy reads the deployment values from
the deployment bundle (ADR-073).] AWS deploy workflows whose committed
terraform.tfvars is an example.com baseline must render the deployment-owned
override from GitHub Actions secrets into a gitignored local.auto.tfvars before
terraform init/validate/plan/apply. Committed AWS terraform.tfvars files remain
non-operational example baselines; the render step fails loud when the active
environment's secret is missing.

### ADR-011-R8

The backend-bundle contract is published as a committed, versioned artifact
generated from the Pydantic contract and registry
(shifter/installation/published_contract/), never hand-maintained. The published
JSON schema encodes the contract's security-relevant validators (identifier
grammars, safe argv tokens, repository-relative paths, the secret-value
destination rule) and installation.validate_published_bundle is the
parity-complete portable validator that additionally enforces the
cross-collection invariants JSON Schema cannot express, so a bundle a downstream
author validates cannot pass while the internal contract would reject it. The
installation test lane fails on drift between the artifact and the code, on a
backward-incompatible change anywhere on the published validation surface
(bundle schema or a backend settings schema) that lacks a contract_version bump
plus a migration note, and on a published backend that does not validate against
the published schema. Published per-version snapshots
(backend-bundle-contract.v\<N>.json) are append-only: the
published-contract-snapshots-immutable adr_guard check rejects modifying or
deleting a snapshot already published on the base branch, and fails closed
(ADR_GUARD_SNAPSHOT_ENFORCE) in the CI lane that fetches base history. The
published contract_version is independent of RootConfig.version and the
installation package version.

### ADR-011-R9

Mission Control lease configuration uses one typed provider-neutral policy. Root
installation settings are validated at installation/runtime composition and
delivered through the existing backend renderers as the deployment fallback,
defaulting to 30/30/365 whole days. A CMS-owned, strict-audited runtime tenant
replacement may supersede all four fallback fields without redeploy; complete
policies for administrator-controlled, policy-eligible Django RBAC groups
restrictively compose beneath the tenant and are never workspace, organization,
raw provider/self-service claim, CTF-team, or cloud authority. Durations resolve
when a user lease is first assigned, including warm claims, and each generation
retains its deadlines and extension increment. Effective tenant/group
extension-admission switches remain live and may deny further extensions without
rewriting bounds or disabling cleanup. The owner control remains the empty-body,
server-increment extension bounded by the persisted generation maximum; callers
never select deadlines or increments. CTF event deadlines and warm-pool idle
expiry retain their own owners. Existing CMS lease, workspace authorization,
transactional extension, canonical system destruction, audit and API projection
boundaries remain authoritative. Design and executable evidence are recorded in
[Configurable range leases preflight (#27)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/configurable-range-leases-preflight-27.md),
[Runtime Mission Control lease policy preflight (#2169)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/runtime-mission-control-lease-policy-preflight-2169.md),
and the registered CMS/API/UI/test paths.

## Enforcement

- agent-policy
- ci

## Evidence

- `docs/architecture/root-configured-backend-bundles.md`
- `docs/architecture/provider-neutral-range-substrate.md`
- [AWS Deploy Tfvars Preflight (#1249 / PLAT-005)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aws-deploy-tfvars-preflight-1249.md)
- [Configurable range leases preflight (#27)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/configurable-range-leases-preflight-27.md)
- `https://github.com/Brad-Edwards/bigrae/issues/2169`
- [Runtime Mission Control lease policy preflight (#2169)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/runtime-mission-control-lease-policy-preflight-2169.md)
- `docs/adr/index.yaml`
- `shifter/shifter_platform/cms/models/lease_policy.py`
- `shifter/shifter_platform/cms/services/_range_lease_policy.py`
- `shifter/shifter_platform/cms/services/_range_lease_policy_support.py`
- `shifter/shifter_platform/config/api_administer_leases.py`
- `shifter/shifter_platform/frontend/src/features/administer/PlatformSettingsPage.tsx`
- `shifter/shifter_platform/tests/cms/test_runtime_lease_policy.py`
- `shifter/shifter_platform/tests/cms/test_runtime_lease_policy_concurrency_postgres.py`
- `shifter/shifter_platform/tests/config/test_mission_control_lease_admin_api.py`
- `docs/features/ranges.md`
- `docs/technical/shifter_platform/cms.md`
- `shifter/installation/__init__.py`
- `shifter/installation/schema.py`
- `shifter/installation/contract.py`
- `shifter/installation/registry.py`
- `shifter/installation/publication.py`
- `shifter/installation/published_contract/backend-bundle-contract.json`
- `shifter/installation/published_contract/MIGRATIONS.md`
- `shifter/installation/README.md`
- `shifter/shifter_platform/shared/cloud/__init__.py`
- `shifter/engine/provisioner/cloud/__init__.py`
- `.github/workflows/deploy.yml`
- `docs/dev/deploy-secrets.md`
- `docs/technical/dev/ci-cd.md`
- `docs/technical/architecture.md`
