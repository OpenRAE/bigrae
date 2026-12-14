# ADR-027: Remove legacy experiments in favor of a future RAES-backed design

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Shifter removes the half-built legacy `cms.experiments` feature instead of
completing or redesigning it in place. The removal deletes the Django app,
experiment/script UI and APIs, websocket/event/queue/runtime wiring, tests,
specs, UAT artifacts, and legacy database tables. Future experiment capability
must start from an accepted RAES-backed replacement design rather than reviving
the deleted runtime path or feature flag.

## Rules

### ADR-027-R1

The legacy `cms.experiments` app and its Mission Control script/file surfaces
must not be reintroduced without a new accepted ADR and replacement
product/security review.

### ADR-027-R2

Runtime, deployment, queue, websocket, API, navigation, and API-token scope
surfaces must not advertise or route legacy experiments after removal.

### ADR-027-R3

Future experiment capability starts from an RAES-backed contract and must not
reuse `EXPERIMENTS_ENABLED`, `EXPERIMENT_PAYLOAD`, or the removed
`cms.experiments` data model as the implementation shortcut.

## Enforcement

- agent-policy
- ci

## Evidence

- `docs/architecture/experiments-removal-adr.md`
- `docs/architecture/raes-migration-adr.md`
- `shifter/shifter_platform/cms/migrations/0034_remove_legacy_experiments.py`
- `shifter/shifter_platform/tests/cms/test_experiments_removed.py`
- `shifter/shifter_platform/config/settings.py`
- `shifter/shifter_platform/config/_cloud.py`
- `shifter/shifter_platform/config/asgi.py`
- `shifter/shifter_platform/config/urls.py`
- `shifter/shifter_platform/mission_control/urls.py`
- `shifter/shifter_platform/mission_control/api/urls.py`
- `platform/terraform/gcp/modules/platform-core/main.tf`
- `scripts/gcp/render_runtime_env.py`
- `.github/workflows/deploy.yml`
