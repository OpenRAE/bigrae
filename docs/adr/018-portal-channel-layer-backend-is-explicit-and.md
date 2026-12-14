# ADR-018: Portal channel-layer backend is explicit and decoupled from autoscaling

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

The portal Django Channels backend is selected by an explicit, environment-owned
posture, not by the compute-topology flag `enable_autoscaling` (#849). A single
Terraform knob `var.enable_redis` (independent of `enable_autoscaling`,
defaulting dev=false / prod=true to preserve current effective behavior) governs
Redis wiring: it controls whether the `redis-endpoint` SSM parameter is written
and is reflected in an always-written `channel-layer-backend` SSM parameter
(`redis` or `in_memory`). The portal runtime reads one contract,
`CHANNEL_LAYER_BACKEND`, resolved in
shifter/shifter_platform/config/\_channels.py: `redis` requires `REDIS_HOST` and
fails closed (ImproperlyConfigured) when absent; `in_memory` uses
InMemoryChannelLayer even if a stray `REDIS_HOST` is present; unset preserves
the legacy `REDIS_HOST`-presence heuristic for local dev and pytest. The active
backend is logged once per process at ASGI startup with non-secret fields only.
The ElastiCache resource remains always-provisioned; `enable_redis` governs
wiring, not existence. AWS Redis AUTH/TLS hardening is out of scope (the
ADR-008-R6 TLS path is unchanged).

## Rules

### ADR-018-R1

Channel-layer backend selection must be driven by the explicit
`CHANNEL_LAYER_BACKEND` runtime contract (environment-owned via
`var.enable_redis`), and must not be derived from `enable_autoscaling`.
enable_autoscaling is compute topology only.

### ADR-018-R2

A `redis` channel-layer posture must require `REDIS_HOST` and fail closed
(ImproperlyConfigured) when it is absent, never silently fall back to
InMemoryChannelLayer. Enforced by
shifter/shifter_platform/tests/config/test_channel_layers.py in CI.

### ADR-018-R3

The active channel-layer backend must be observable at runtime via a single
non-secret startup log record (no hostname, password, CA, or connection URL).
Enforced by shifter/shifter_platform/tests/config/test_channel_layers.py in CI.

## Enforcement

- ci
- agent-policy

## Evidence

- `shifter/shifter_platform/config/_channels.py`
- `shifter/shifter_platform/config/asgi.py`
- `shifter/shifter_platform/tests/config/test_channel_layers.py`
- `platform/terraform/modules/portal/ssm/main.tf`
- `platform/terraform/environments/dev/portal/main.tf`
- `platform/terraform/environments/dev/portal/variables.tf`
- `platform/terraform/environments/dev/portal/terraform.tfvars`
- `platform/terraform/environments/prod/portal/main.tf`
- `platform/terraform/environments/prod/portal/variables.tf`
- `platform/terraform/environments/prod/portal/terraform.tfvars`
- `.github/workflows/_shifter-platform.yml`
- `docs/architecture/portal-channel-layer-backend.md`
- [AWS Portal Redis Channel-Layer Preflight (#849)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aws-portal-redis-channel-layer-preflight-849.md)
