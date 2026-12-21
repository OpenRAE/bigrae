# ADR-018: Portal channel-layer backend is explicit and decoupled from autoscaling

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

The portal Django Channels backend follows an explicit, environment-owned
posture, independent of the compute-topology flag `enable_autoscaling` (#849).
The Terraform flag `var.enable_redis` controls Redis provisioning and wiring.
It controls module existence and publication of the `redis-endpoint` SSM parameter.
The always-written `channel-layer-backend` SSM parameter records `redis` or `in_memory`.

The portal runtime reads `CHANNEL_LAYER_BACKEND` through
`shifter/shifter_platform/config/_channels.py`.
The `redis` posture requires `REDIS_HOST` and raises `ImproperlyConfigured` when it is absent.
The `in_memory` posture uses `InMemoryChannelLayer` even when `REDIS_HOST` is present.
An unset backend preserves the host-presence heuristic for local development and pytest.
ASGI startup logs the active backend once per process with non-secret fields only.

Amendment for #3034: disabled Redis creates no Redis module resources.
Enabled Redis uses the existing replication group with AUTH, encryption in
transit, and encryption at rest under its dedicated customer-managed KMS key.
There is no plaintext single-node alternative. The shared AWS portal root
defaults `enable_redis` to true; deployment inputs own the selected posture.
The shared runtime TLS validation remains unchanged.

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
- `platform/terraform/environments/aws/portal/main.tf`
- `platform/terraform/environments/aws/portal/variables.tf`
- `platform/terraform/modules/portal/redis/main.tf`
- `platform/terraform/modules/portal/eks/portal_channels.tf`
- `.github/workflows/_quality.yml`
- `docs/architecture/portal-channel-layer-backend.md`
- [AWS Portal Redis Channel-Layer Preflight (#849)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aws-portal-redis-channel-layer-preflight-849.md)
