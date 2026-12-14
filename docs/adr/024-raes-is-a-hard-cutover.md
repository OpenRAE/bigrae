# ADR-024: RAES is a hard cutover

## Status

Accepted.

## Scope

`repository`

## Decision

Shifter cuts directly to the exact released RAES contract pair. The current
application has one package, catalog, transport, configuration, API, event,
persistence, and provisioning vocabulary. There is no parallel path, old
transport reader, fallback, alias, redirect, dual configuration read,
compatibility view/model, or runtime selector. Existing content is republished
as a current environment pack. LilRAE (formerly APTL) is one continuous identity
across a rename, while TechVault is only a scenario pack and creates no separate
product or runtime boundary. The #1311 whole-feature retirement removes the
legacy Scenario Editor API namespace and rollout feature-flags projection under
ADR-040; the SPA consumes the additive canonical /api/v1/cms/scenarios/ resource
surface. Deployment fails closed until all retired-version provisioning work is
terminal; old package and sidecar rows are removed rather than relabeled, while
terminal opaque plan and envelope bytes remain factual and inert.

## Rules

### ADR-024-R1

Current code and deployed contracts use RAES only. A fallback import, old-name
alias, old transport reader, dual configuration read, redirect, compatibility
API/model/view, runtime selector, or parallel package/catalog/provisioning path
is prohibited.

### ADR-024-R2

The cutover migration must not recursively rewrite authored JSON, relabel a
payload produced under another versioned contract, or feed that payload to the
RAES 2.0.0 consumer. It must abort while matching range, instance, launch,
result, or event work remains active.

### ADR-024-R3

Rows whose contract bytes are not RAES are removed from current package and
sidecar stores rather than exposed through RAES models or APIs. Existing
scenario content must be republished and registered as a current environment
pack.

### ADR-024-R4

Rollback is a coordinated restore of the pre-cutover database backup and
preceding release with workers stopped. The current release must not contain an
in-process, mixed-schema, or feature-selector rollback path.

### ADR-024-R5

The legacy /api/v1/cms/scenario-editor/ API namespace and
Bootstrap.feature_flags projection are whole-feature retirements recorded
exactly in openapi/v1.retirements.json. Current SPA reads and metadata writes
use /api/v1/cms/scenarios/; compatibility routes or response aliases are
prohibited.

### ADR-024-R6

Current architecture prose treats LilRAE and former-name APTL as one continuous
identity and treats TechVault only as a scenario pack. Retired TechVault
implementation evidence must be explicitly bounded as historical; exact
historical commands, paths, symbols, image keys, workflow names, changelog
entries, and external aptl:\* locators remain factual.

## Enforcement

- agent-policy
- ci

## Evidence

- `docs/architecture/raes-migration-adr.md`
- [RAES hard-cutover architecture preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-hard-cutover-preflight-1862.md)
- [APTL/LilRAE identity and TechVault boundary preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aptl-lilrae-techvault-identity-preflight-2062.md)
- [RAES legacy-surface archive preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-legacy-surface-archive-preflight-1311.md)
- `shifter/shifter_platform/cms/migrations/0041_raes_hard_cutover.py`
- `shifter/shifter_platform/engine/migrations/0048_raes_hard_cutover.py`
- `shifter/shifter_platform/shared/migrations/0008_raes_hard_cutover.py`
- `shifter/shifter_platform/shared/migrations/0009_raes_hard_cutover_cleanup.py`
- `shifter/shifter_platform/openapi/v1.retirements.json`
- `shifter/shifter_platform/tests/shared/test_api_contract.py`
- `scripts/adr_guard/_guard/checks/documentation.py`
- `scripts/adr_guard/tests/test_adr_guard.py`
