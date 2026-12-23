# GCP deployment secret rotation design (#3066)

## Purpose and status

This document defines the architecture for operator-controlled secret rotation
on GCP deployments ([issue #3066](https://github.com/OpenRAE/bigrae/issues/3066)).
It builds on the [preflight constraints](gcp-secret-rotation-preflight-3066.md)
and the merged #3032 rotation framework at baseline `6d03645ea`.

Implementation reuses the #3032 policy contract, CMS administration service,
durable reservation model, REST API, and `PlatformSettingsPage` UI.

## Approved GCP secret inventory and policy

The table below records the approved policy for every GCP secret class.

| Logical key | Source | Strategy and capability | Default |
| --- | --- | --- | --- |
| `django` (`app` bundle) | `platform/terraform/gcp/modules/portal/secrets/main.tf` | `supported`: staged signing rotation with `django_secret_key_fallbacks`. | 30 days |
| `field-encryption` (`field-encryption` secret) | Dedicated Secret Manager secret + `shared/field_encryption.py` | `supported`: `MultiFernet` key ring and `MultiFernet.rotate()` CAS re-encryption before retiring old keys. | 90 days |
| `guacamole-json-auth` | Same module | `supported`: hex key rotation with coordinated `guacamole-runtime` refresh and restart. | 30 days |
| `guacamole-db` | Same module + `portal/cloud-sql/main.tf` | `supported`: Cloud SQL `guacamole_admin` password update, Secret Manager version, `guacamole-runtime` refresh, and restart. | 30 days |
| `openfga-preshared` | `scripts/bootstrap/gcp_policy.py` | `supported`: `OPENFGA_AUTHN_PRESHARED_KEYS` list overlap (add new, roll clients, drop old). | 30 days |
| `db`, `db-provisioner`, `db-migration` | `portal/secrets/main.tf` + `portal/cloud-sql/main.tf` | `not_applicable`: `settings_gcp.py` enforces `cloud_sql_iam_auth: true`. Google recommends IAM auth over static passwords. | n/a |
| `redis` | Same module + `portal/redis` | `unsupported`: `google_redis_instance` has no dual-token rotation. Toggling AUTH drops auth briefly and disconnects clients. Migrate to Memorystore for Redis Cluster with IAM auth separately if needed. | `never` |
| `dc-domain-password` | Same module | `unsupported`: updating Secret Manager leaves live Windows domain controllers unchanged. | `never` |
| `email` (optional) | `platform-core/main.tf` | `never` / manual: vendor-native overlap avoids storing admin API keys in the portal. | `never` |
| OpenFGA TLS certs and OpenVPN PKI | `gcp_policy.py`, `vpn-pool/main.tf` | Separate PKI renewal lifecycle (rolling restart / cross-signed CA). `vpn-pool/release` is metadata. | n/a |
| Initial operator password | `scripts/bootstrap/gcp_install.py` | Bootstrap only. `NIST SP 800-63B` advises against arbitrary periodic password expiration. | `never` |
| External static and dynamic range secrets | `provisioner_static_secret_refs`, dynamic project | Out of scope. Never enumerate or rotate through deployment-secret administration. | n/a |

## Architecture and #3032 reuse

### Shared contract generalizations

1. `shared/contracts/secret_rotation/policy.py` adds the provider-neutral GCP
   targets (`field-encryption`, `guacamole-json-auth`, `guacamole-db`,
   `openfga-preshared`, `redis`), `AWS_ROTATION_TARGETS`,
   `GCP_ROTATION_TARGETS`, and `TargetCapability`.
2. `shared/cloud/secret_rotation.py` moves `boto3` and `botocore` imports into
   `AwsSecretRotationAdapter` methods so GCP images do not import AWS SDKs.
3. `SecretRotationAdapter` adds `targets()` and `capability_for(target)` so
   the CMS service, API, and UI show backend-accurate targets and capabilities.

### Logical credential binding seam

Each deployment binds logical targets to exact deployment-owned resource IDs
via environment variables rendered from validated Terraform outputs:

- `APP_SECRET_ID`: `django` (`app` bundle)
- `FIELD_ENCRYPTION_SECRET_ID`: `field-encryption` (dedicated key-ring bundle)
- `GUACAMOLE_SECRET_ID`: `guacamole-json-auth`
- `GUACAMOLE_DB_SECRET_ID`: `guacamole-db`
- `OPENFGA_RUNTIME_SECRET_ID` / `OPENFGA_ADMIN_SECRET_ID`: `openfga-preshared`
- `SECRET_ROTATION_SUBSCRIPTION_ID`: authenticated worker Pub/Sub pull subscription
- `REDIS_SECRET_ID`: `redis` (reported `unsupported`)
- `DC_DOMAIN_PASSWORD_SECRET_ID`: `dc-domain-password` (reported `unsupported`)

Callers cannot pass arbitrary Secret Manager paths or execution credentials.

### GCP Terraform and notification topology

`platform/terraform/gcp/modules/portal/secrets/` defines
`secret_rotation_days` (derived from `settings.secret_rotation` by
`scripts/bootstrap/gcp_terraform.py`) with defaults: `app = 30`,
`field-encryption = 90`, `guacamole-json-auth = 30`, `guacamole-db = 30`, and
`null` for all other keys.

Terraform unconditionally creates:

- One dedicated CMEK-encrypted Pub/Sub topic and pull subscription for rotation
  events so secrets deployed as `never` can enable rotation later in the UI.
- A `roles/pubsub.publisher` binding strictly for the Secret Manager service
  agent on that single topic, and `roles/pubsub.subscriber` for `workers` on
  the pull subscription.
- `topics` attachments on every rotatable `google_secret_manager_secret.runtime`
  resource and conditional `rotation` blocks (`lifecycle { ignore_changes = [rotation] }`
  so portal overrides survive redeploy).

Secret Manager schedules emit `SECRET_ROTATE` Pub/Sub notifications only.
An authenticated subscriber invokes the GCP rotation executor after checking
`eventType`, project ID, and allow-listed secret ID.

### MultiFernet field-encryption key ring

`shared/field_encryption.py` uses `cryptography.fernet.MultiFernet`:

- `FIELD_ENCRYPTION_KEY` remains the primary key for new writes and for
  HKDF derivation in `engine/services/_runtime_plugin_operations/preparation.py`.
- `FIELD_ENCRYPTION_KEY_FALLBACKS` holds up to 5 previous Fernet keys parsed
  from the `app` secret's `field_encryption_key_fallbacks` array.
- `encrypt_value` encrypts with the primary key only.
- `decrypt_value` tries the primary key and then each fallback key in order.
- `rotate_encrypted_value` uses `MultiFernet.rotate(token)` to re-encrypt rows
  under the primary key while preserving the token timestamp.
- `cms/services/field_encryption_rotation.py` re-encrypts registered
  `EncryptedStringField` and `EncryptedJSONField` rows in bounded batches.
- Retire a fallback key only after zero rows require it.

### GCP rotation adapter and executor

- `shared/cloud/gcp/secret_rotation.py` implements `GcpSecretRotationAdapter`
  for metadata observation (`get_secret`, `list_secret_versions`) and schedule
  updates (`update_secret` with explicit `update_mask`).
- It rejects intervals under 1 day (Google minimum `3600s`) and sets
  `next_rotation_time` at least 5 minutes ahead in RFC3339 UTC.
- Transient Google API errors raise `RotationOutcomeUncertainError` so CMS
  reconciles before retrying.
- `shared/cloud/gcp/secret_rotation_executor.py` provides pure, tested payload
  rotators for `django-staged`, `field-encryption`, `guacamole-json-auth`,
  `guacamole-db`, and `openfga-preshared`, plus strict Pub/Sub notification
  parsing that ignores non-`SECRET_ROTATE` events to prevent version loops.

## Policy, persistence, and concurrency

The system reuses #3032's four-part separation:

1. **Baseline policy**: deploy-time values from `settings.secret_rotation` and
   Terraform `secret_rotation_days`.
2. **Portal override**: runtime interval changes persisted by CMS with
   optimistic revision CAS. Overrides survive redeploy.
3. **Observed schedule**: live `rotation_period` and `next_rotation_time`
   from Secret Manager.
4. **Operation state**: durable reservation in `SecretRotationPolicyState`.

CMS writes never hold a database transaction across cloud API calls.
Immediate rotation under `never` executes once without enabling a schedule.
Scheduled notifications received after setting `never` are skipped.

## Systems security engineering

| Asset or threat | Trust boundary | Control | Verification |
| --- | --- | --- | --- |
| Secret payload disclosure in API, logs, or argv | Portal API to adapter; executor to Secret Manager | Metadata only in adapter; never log payloads or raw provider text; pass secrets via stdin or Secret references. | Unit tests checking sanitized errors and no payload leaks. |
| Unauthorized schedule change or forced rotation | Browser to CMS API | Require `installation.manage_secret_rotation`, live credential check, and session CSRF. | API tests for denied principal and missing CSRF. |
| Spoofed or looping Pub/Sub notification | Pub/Sub to executor | Require `eventType == "SECRET_ROTATE"`, exact project, and exact allow-listed secret ID. | Unit tests rejecting `SECRET_VERSION_ADD`, wrong project, and unknown secrets. |
| Over-privileged portal workload identity | GKE portal SA to GCP APIs | Separate metadata/schedule control from privileged payload rotation and SQL updates; scope publisher IAM to one topic. | Terraform tests and Checkov GCP IAM resource-scope policy. |
| Silent data loss from `field_encryption_key` rotation | Executor to `app` bundle and DB | `MultiFernet` key ring, byte-for-byte preservation of non-target keys, and batch re-encryption before retiring old keys. | Round-trip decrypt and `MultiFernet.rotate()` tests. |
| Unintended Memorystore AUTH downgrade | Executor to `google_redis_instance` | Report `redis` as `unsupported` and default to `never`. | Policy, adapter, and UI capability tests. |
| Concurrent or uncertain mutation | CMS DB to Secret Manager | Reservation lock before call; classify transient errors as `RotationOutcomeUncertainError`. | Service and adapter error-classification tests. |

### Residual risks

- Standard Memorystore (`google_redis_instance`) AUTH strings do not rotate
  until migrated to Memorystore for Redis Cluster with IAM authentication.
- Live Windows domain controllers require Engine-level guest rotation.
- Optional email API keys require vendor-native manual rotation.
- OpenFGA TLS certificates and OpenVPN PKI use separate certificate renewal
  workflows.

## Data flow diagram

```mermaid
flowchart LR
  subgraph TB_OP["Operator Trust Boundary"]
    OP["Platform Operator"]
    CFG["bigrae.yaml / Terraform vars"]
  end

  subgraph TB_PORTAL["Portal Runtime Trust Boundary (GKE)"]
    UI["PlatformSettingsPage UI"]
    API["CMS Rotation API"]
    SVC["CMS Rotation Service"]
    DB[("Platform DB\n(Policy + Reservations)")]
    ADP["GcpSecretRotationAdapter"]
  end

  subgraph TB_GCP["GCP Control Plane Trust Boundary"]
    TF["Terraform Apply"]
    SM["Secret Manager\n(Metadata + Versions)"]
    PS["Pub/Sub Rotation Topic\n(CMEK Encrypted)"]
  end

  subgraph TB_EXEC["Rotation Executor Trust Boundary"]
    EXEC["GCP Rotation Executor"]
    FER["MultiFernet Re-encryption"]
    K8S["Consumer Refresh\n(data-only VAP)"]
    CON["Portal, Guacamole & OpenFGA Pods"]
  end

  OP -->|"HTTPS + Session + CSRF"| UI
  OP -->|"Deploy command"| CFG
  CFG -->|"secret_rotation_days"| TF
  TF -->|"secret + rotation block + topic"| SM
  TF -->|"topic + publisher IAM"| PS

  UI -->|"GET/PUT interval, POST rotate"| API
  API -->|"authorized logical target"| SVC
  SVC <-->|"CAS revision + reservation"| DB
  SVC -->|"observe / update_schedule / rotate_now"| ADP
  ADP -->|"get/update secret metadata"| SM

  SM -->|"SECRET_ROTATE event"| PS
  PS -->|"authenticated delivery"| EXEC
  EXEC -->|"rotate payload (preserve sibling keys)"| SM
  EXEC -->|"MultiFernet.rotate() batches"| FER
  FER -->|"re-encrypted rows"| DB
  EXEC -->|"patch data keys + rollout restart"| K8S
  K8S -->|"read active version"| CON
```

## Sequence diagram

```mermaid
sequenceDiagram
  autonumber
  participant Trigger as Portal UI or Pub/Sub
  participant CMS as CMS Rotation Service
  participant DB as Platform DB
  participant Adapter as GcpSecretRotationAdapter
  participant SM as Secret Manager
  participant Exec as GCP Rotation Executor
  participant Cons as Portal / Guacamole / OpenFGA

  Trigger->>CMS: Request rotation (logical target)
  CMS->>DB: Acquire durable reservation (CAS lock)
  CMS->>Adapter: capability_for(target) + observe(target)
  Adapter->>SM: get_secret + list_secret_versions
  SM-->>Adapter: Metadata only (no payload)
  Adapter-->>CMS: RotationObservation
  CMS->>Exec: Execute target strategy
  Exec->>SM: Publish new version (preserve sibling fields)
  Exec->>Cons: Refresh runtime data and restart affected workloads
  Cons-->>Exec: Ready with new version
  Exec->>DB: Record succeeded phase and rotated_at
  CMS-->>Trigger: Safe status envelope (no secret value)
```

## Operation state diagram

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Reserved: Acquire DB lock
  Reserved --> Skipped: Policy is never on scheduled event
  Reserved --> Mutating: Execute strategy
  Mutating --> PendingObservation: Uncertain provider error
  PendingObservation --> Adopting: Reconcile finds new version
  PendingObservation --> Failed: Reconcile timeout
  Mutating --> Adopting: New version published
  Adopting --> Verifying: Consumers restarted
  Verifying --> Retiring: Ready and re-encrypted
  Verifying --> Failed: Adoption timeout (keep old key)
  Retiring --> Succeeded: Old key retired
  Skipped --> Idle
  Succeeded --> Idle
  Failed --> Idle
```

## Cross-cutting gates and ADR alignment

- **ADR-001**: Shared policy lives in `shared/contracts/secret_rotation`.
  CMS owns administration and reservations. Cloud calls stay behind adapters.
- **ADR-005**: GCP extends the #3032 adapter seam without duplicating CMS, API,
  or UI code.
- **ADR-008**: Workload identity is keyless. IAM grants bind exact secret
  resources and one Pub/Sub topic. No payload enters argv, logs, or outputs.
- **ADR-040**: OpenAPI schema and generated frontend client stay synchronized.
- **ADR-066**: Endpoints check live credential authority and preserve CSRF.
- **ADR-070**: Deploy-time settings stay in `bigrae.yaml` and Terraform vars.
