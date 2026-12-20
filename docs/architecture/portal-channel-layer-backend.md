# Portal channel-layer backend posture

Status: accepted ([ADR-018](../adr/018-portal-channel-layer-backend-is-explicit-and.md)).

This explanation includes the architecture preflight for [issue #3034](https://github.com/OpenRAE/bigrae/issues/3034).
It records source behavior and verification boundaries, not an implementation plan or live deployment evidence.
Source baseline: `574771b09`, reviewed on 2026-12-19.

## Decision

The environment-owned `enable_redis` flag controls both Redis provisioning and runtime wiring.
Disabled means no Redis module resources and an explicit `CHANNEL_LAYER_BACKEND=in_memory` posture.
Enabled means the existing encrypted ElastiCache replication group and `CHANNEL_LAYER_BACKEND=redis`.
Compute topology does not select the backend.
The shared AWS portal root defaults the flag to true; deployment inputs own the selected posture.

## Why

Backend selection was originally coupled to autoscaling, which silently changed channel behavior with compute topology.
ADR-018 separated those decisions.
Issue #3034 removes the unencrypted provisioning alternative without changing that separation.

The issue description predates current source.
Commit `29b792541` removed the plaintext single-node resource and its encryption exception through PR #3036.
Later AWS work consolidated deployment roots and made the Redis module conditional.
The current module has no `aws_elasticache_cluster.single_node`, no `enable_replication` input, and no encryption skips.
Do not recreate those concepts to implement the old issue text.

## Contract

The paths below are relative to the repository root.
Each row names the existing owner and the behavior that changes must preserve.

| Layer | Canonical owner | Required behavior |
| --- | --- | --- |
| Provisioning and input validation | `platform/terraform/environments/aws/portal/{main,variables,outputs}.tf`; `platform/terraform/modules/portal/redis/{main,variables,outputs}.tf` | Keep `enable_redis` as the existence boundary. Preserve ingress-source and KMS preconditions, explicit `apply_immediately`, typed inputs, and guarded outputs. Disabled outputs are an empty endpoint and null port. |
| Encryption and persistence | Redis module `main.tf` | Keep transit and at-rest encryption unconditional on the replication group. Keep AUTH and the dedicated cache-storage CMK, including snapshot encryption. The secret-encryption key has a separate duty. |
| Secret payload and ownership | Redis module `main.tf`, `rotation.tf`, and `lambda/redis_rotation.py` | One canonical Secrets Manager secret contains JSON with `password`. AWS uses system CA trust without `server_ca_cert`. Preserve bootstrap ordering and rotation-owned `ignore_changes` fields. |
| Non-secret configuration | `platform/terraform/modules/portal/ssm/{main,variables}.tf` | Always publish `channel-layer-backend`. Publish endpoint, secret ARN, TLS flag, and CA mode for the enabled path. SSM String values contain references and posture, never the token. |
| Cross-stack binding | `platform/terraform/modules/portal/eks/{portal_channels,kms_secrets,outputs}.tf` | Read portal posture from SSM. Disabled Redis needs no Redis parameter lookups or secret entry. Enabled Redis resolves the canonical secret ARN and endpoint. Missing parameters fail the plan. |
| Workload authentication and authorization | `platform/terraform/modules/portal/eks/iam.tf`; Redis `rotation.tf` | Reuse workload identities, exact secret permissions, and KMS access. Preserve workload `kms:ViaService`, permissions boundaries, rotation invocation scoping, and signed Lambda packages. Redis AUTH is separate from application user authorization. |
| Deployment environment shape | `shifter/installation/runtime_inventory_aws.py`; `scripts/bootstrap/aws_rollout.py` | Reuse `AWS_CHANNEL_RUNTIME_ENV_KEYS` and `_validated_runtime_env`. Terraform runtime output maps strings to strings. Preserve renderer-owned keys and required-key checks. The six channel keys already exist; no parallel schema is needed. |
| Chart configuration shape | `platform/charts/shifter/values.schema.json`, `templates/_helpers.tpl` | `runtimeEnv` accepts uppercase environment names with scalar values. Keep hydrated credentials out of these values and generated ConfigMaps. No new chart value is needed. |
| Secret hydration and OS exposure | `shifter/shifter_platform/entrypoint.sh`, `entrypoint-lib.sh` | Pass the reference to `fetch_runtime_secret`; parse the payload through stdin. Keep the token out of argv, shell tracing, generated files, and logs. Fetch or parse failures stop startup. |
| Shared connection validation | `shifter/shifter_platform/config/_redis.py`, `_channels.py` | Reuse `resolve_redis_connection`, `redis_tls_ssl_kwargs`, and backend resolution. AWS requires `REDIS_TLS=true`, a hydrated password, and `REDIS_CA_MODE=system`. Certificate and hostname verification remain enabled. |
| Errors and observability | `_channels.py`; `shared/log_sanitize.py`; `shared/cloud/platform_credential_refresh.py` under `shifter/shifter_platform` | Retain `ImproperlyConfigured` for invalid startup posture and existing bounded refresh errors. Reuse `log_channel_layer_posture` and `safe_log_value`. Never serialize client configuration or secret-bearing URLs. No new API error envelope or exception hierarchy is needed. |
| Network reachability | Redis security groups; `platform/terraform/modules/portal/vpc/aws-endpoints.tf`; `platform/charts/shifter/templates/networkpolicies.yaml` | Preserve private EKS-to-portal reachability, routes, DNS, and TCP 6379 for AWS TLS. Rotation needs TCP 6379 to Redis and HTTPS to existing interface endpoints. An allowed port does not establish encryption. |
| Rotation and consumer refresh | Redis `rotation.tf`, `lambda/redis_rotation.py`; `platform/charts/shifter/templates/platform-credential-refresh.yaml` | Preserve the four-step Secrets Manager `ROTATE` protocol. `ROTATE` retains the previous token until the next rotation without a separate `SET` revocation step. `platformCredentialRefresh.enabled` defaults to `false` in `values.yaml` and is not enabled by `aws_rollout.py`, so running pods hydrate `REDIS_PASSWORD` only at startup. |

Runtime backend resolution remains explicit:

- `CHANNEL_LAYER_BACKEND=redis` requires `REDIS_HOST`; missing hosts fail startup.
- `CHANNEL_LAYER_BACKEND=in_memory` selects in-memory channels even with a stray host.
- An unset backend preserves the host-presence heuristic for local development and tests.

The connection helper serves both Channels and the launch-admission cache.
Channels uses logical database 0; the cache uses database 1 and its own key prefix.
Do not merge these namespaces or create a second Redis client configuration.
The plaintext helper branch supports other existing contexts; this AWS issue does not authorize changing all providers or local tests.

## Observability

ASGI startup calls `log_channel_layer_posture` once per process.
Its record includes backend, explicit backend, host presence, port, TLS selection, and CA mode.
It excludes hostname, password, CA material, and connection URLs.
CloudWatch metrics and rotation logs complement this posture record; they do not prove that clients connected securely.

## Operating

Use the existing deployment bundle and AWS rollout procedure for the selected environment.
Review the saved plan before changing provisioning posture.
The portal stack publishes posture before EKS reads it; reconcile both stacks and their consumers after a change.
Source inspection does not authorize an apply or establish a running deployment's security posture.

## Issue #3034 acceptance risks

- **Disabling Redis changes behavior.** In-memory Channels cannot provide cross-pod fan-out.
  The launch-admission cache also falls back to process-local state without `REDIS_HOST`.
  The AWS renderer derives live-notification capability from the shared Redis host under ADR-072.
  A multi-pod deployment must not claim equivalent behavior after disabling Redis.
- **State movement is not data migration.** The root already moves `module.redis` to `module.redis[0]`.
  This preserves addresses for surviving resources; it does not convert an old cache-cluster resource into a replication group.
  It does not preserve deleted cache data. Keep saved plans and state in private storage because they can contain credentials.
  Redis carries advisory channels and cache counters, not durable lifecycle truth.
- **Stack order matters.** A stale ConfigMap can retain a removed host until rollout.
  A Terraform-only change does not establish runtime acceptance.
- **Runtime validators are conditional.** `_redis.py` enforces password and trust requirements when TLS is selected.
  It does not require every caller to select TLS.
  Preserve the AWS root's enabled-to-TLS wiring and SSM binding; helper tests alone cannot prove transport security.
- **Rotation is active in source, but consumer refresh is disabled by default.** The portal module-call comment says rotation is off, but `rotation.tf` creates rotation unconditionally using ElastiCache `ROTATE`, which keeps the previous token valid until the next rotation.
  `platformCredentialRefresh.enabled` defaults to `false` in `values.yaml` and is not enabled by `aws_rollout.py`.
  Hydration happens once per process; changing `AWSCURRENT` alone does not refresh running clients or revoke a leaked previous token.
- **Some source descriptions are stale.** Redis and SSM comments still mention the removed single-node path or retired ASG topology.
  They do not authorize plaintext provisioning or an EC2/ECS rollout mechanism.
- **Alarm dimensions need scrutiny.** Existing CPU, memory, and connection alarms use the replication-group ID as `CacheClusterId`.
  Verify actual metric dimensions before claiming that these alarms observe individual nodes.

## Verification boundaries

Checkov remains the policy owner for encryption.
Reuse `platform/terraform/.checkov.yaml`, the blocking `security-iac` workflow, and the existing Checkov invocation-parity checks.
Prove `CKV_AWS_30` and `CKV_AWS_31` pass on the enabled replication group without skips.
An empty scan after disabling a caller does not establish encryption on the enabled path.
Keep unrelated rotation exceptions; they are distinct from the removed single-node encryption exception.

Reuse `.tflint.hcl`, `scripts/terraform/validation_inventory.py`, and `platform/terraform/validation-inventory.yaml` for native Terraform checks.
Redis currently has a deferred contract-test entry; this is not passing contract-test evidence.
Neighboring portal modules show the existing `terraform test` mock-provider pattern.
Behavioral evidence should cover enabled and disabled consumers, encryption, safe outputs, and preserved state addresses.
Do not create a regex-based Terraform security checker.

Reuse `tests/config/test_channel_layers.py`, `tests/test_entrypoint_lib.sh`, and the rotation Lambda tests for their existing boundaries.
Those platform test paths are under `shifter/shifter_platform`; Lambda tests are beside the rotation handler.
Reuse `scripts/bootstrap/tests/test_aws_rollout.py` for inventory and rendered notification posture.
Real Redis integration tests demonstrate fan-out; their plaintext local service does not prove AWS TLS, IAM, or rotation.
Cloud qualification requires separate authorized deployment evidence.

The architecture check remains `python3 scripts/adr_guard/adr_guard.py --all --level ci`.
Documentation checks use explicit changed paths as specified in `CONTRIBUTING.md`.

## Out of scope

The module currently fixes two cache nodes, automatic failover, and Multi-AZ operation.
Encryption, availability, and runtime backend selection are separate concepts.
If an encrypted one-node option is later requested, node-count and failover inputs belong in the existing Redis module.
That variation must preserve the endpoint, secret, and TLS contracts without re-editing deployment renderers.
Do not introduce that option for #3034.

This issue adds no application endpoint, controller, DTO, database migration, repository layer, or tenant permission model.
It does not redesign Channels, durable messaging, rate limiting, cloud adapters, or secret rotation.
It introduces no Redis Cluster mode, serverless Redis, new credential store, or rollout service.
It does not authorize infrastructure apply, import, state mutation, destruction, or publication of deployment evidence.
