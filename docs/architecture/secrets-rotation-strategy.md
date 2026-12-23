# Secrets rotation strategy

[ADR-073](../adr/073-github-less-aws-deployment.md) defines the accepted
automatic rotation policy. The proposed operator controls for
[#3032](https://github.com/OpenRAE/bigrae/issues/3032) are separate from that policy.

This document states the rotation policy for each AWS credential class. The
operator procedures are in the
[secrets rotation runbook](../dev/secrets-rotation-runbook.md).

## Scope

| Class | Examples |
| --- | --- |
| Platform secrets | RDS master, Django keys, Cognito client, Redis AUTH, Guacamole database login, Guacamole JSON-auth key, DC domain password |
| Range credentials | Management SSH keys, local account passwords and keys, domain account, authority, and DSRM passwords of a native EC2 range |
| Platform API tokens | `shared.api_tokens.ApiToken` |

The Django `field_encryption_key` rotates through a `MultiFernet` key ring
with bounded fallback keys (`FIELD_ENCRYPTION_KEY_FALLBACKS`) and batch
re-encryption (`cms/services/field_encryption_rotation.py`) before retiring old
keys (#3066). See [GCP portal controls](#gcp-portal-controls-3066) for the GCP
deployment policy.

## Principles

1. Each Secrets Manager secret that the product creates rotates automatically.
2. Each value has one canonical secret. No root copies another root's secret.
3. Pods read secrets at startup. Consumers that need the previous value must
   retain access until they adopt the new value.
4. No credential value appears in a log, a command line, a Terraform output, a
   result payload, or an issue comment.

## Policy

| Secret | Mechanism | Cadence | Overlap |
| --- | --- | --- | --- |
| RDS master | RDS manages the password (`manage_master_user_password`) | [7 days by default](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-secrets-manager.html) | Deploy Jobs read the current value at start. Runtime workloads use RDS IAM authentication. |
| Django keys | Shared rotation Lambda, `django-staged` strategy | 30 days | The staged key becomes the signing key. Pods accept the signing, staged, and previous keys. |
| Cognito client | Cognito rotation Lambda, `AddUserPoolClientSecret` | 30 days | The client holds two secrets. The previous secret stays valid until the next rotation. |
| Redis AUTH | Redis rotation Lambda, ElastiCache `ROTATE` | 90 days | ElastiCache keeps the previous token valid. |
| Guacamole database login | Alternating-users database Lambda | 30 days | The previous login stays valid until the next rotation. |
| Guacamole JSON-auth key | Shared rotation Lambda, `hex` strategy | 30 days | The daily refresh copies the key and restarts the portal and Guacamole together. |
| DC domain password | Shared rotation Lambda, `password` strategy | 30 days | Existing domain controllers still need the password that they received. |
| Range credentials | `range-credentials rotate` provisioner operation | 30 days after readiness or the last rotation | See [Range credentials](#range-credentials). |
| Platform API tokens | Token expiry and audited revoke | Token TTL, at most `API_TOKEN_MAX_TTL_DAYS` | Issue a replacement, update the client, then revoke the old token. |

## AWS portal controls (#3032)

The `environments/aws/portal` and `environments/aws/eks` roots replace the former development and production portal roots.
The deployment selects the AWS account, region and resources.
The browser selects only a target and an action.

| Target | Owner under `platform/terraform` | Default | Evidence that consumers still work |
| --- | --- | --- | --- |
| `database` | `modules/portal/rds` through the RDS master secret | 7 days | Migration and provisioning Jobs connect with fresh credentials. Runtime connections still use IAM. |
| `cognito` | `modules/portal/cognito/rotation.tf` | 30 days | Old and new pods complete sign-in with the same client ID. |
| `django` | `modules/portal/eks/app_secrets.tf` | 30 days | Sessions, continuation tokens and upload tokens survive a rolling restart. Encrypted fields remain readable. |
| `dc-domain-password` | `environments/aws/portal/main.tf` | 30 days | New ranges can join the domain. Existing ranges retain access through Remote Desktop Protocol (RDP). |

### Schedule ownership

The AWS settings in `bigrae.yaml` (`settings.secret_rotation`) supply the baseline for each target.
Omission selects the default in the table above. An explicit value selects a whole number of days (`1` to `365`, or `2` to `365` for `cognito` and `django`) or `never`.
The installer (`shifter/installation/secret_rotation.py`) and platform (`config/_secret_rotation_settings.py`) share the closed Pydantic contract at `shared/contracts/secret_rotation`.
The AWS adapter (`shared/cloud/secret_rotation.py`) uses deployment bindings for resource and Lambda ARNs.
The domain policy contains no provider identifiers.

Terraform establishes the initial bindings with matching deploy-time variables (`db_master_password_rotation_days`, `cognito_secret_rotation_days`, `django_secret_rotation_days`, and `dc_domain_password_rotation_days`).
After installation, the portal settings service (`cms/services/secret_rotation.py`) stores revisioned runtime overrides in `SecretRotationPolicyState` and reconciles the effective policy with AWS Secrets Manager.
Secrets Manager owns the timer.

The `never` setting stops automatic rotation only, per the amended ADR-073 rule.
An immediate rotation still runs and preserves the `never` setting.
Both the Cognito and generated-secret rotation Lambdas allow immediate rotation when automatic rotation is disabled, while still validating the rotation token and payload structure.
Checkov `CKV2_AWS_57` stays active.

The [RDS immediate rotation operation](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-secrets-manager.html) requires `ApplyImmediately`.
Refuse the request if it could also [apply pending database changes](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_ModifyInstance.ApplyImmediately.html).

### Authority and recovery

The portal uses an authenticated session with CSRF protection.
The owning service checks the registered installation action, live principal and credential ceiling for human and service callers (ADR-066).
The lease policy permission cannot authorize rotation.

The service checks the expected revision and commits the operation identity and strict audit event before an external effect.
Only one change per target can proceed at a time.
After a timeout, the service checks AWS before it retries.
Neither SQL nor the API needs a credential value.

AWS acceptance, version promotion and consumer readiness are separate outcomes.
The next rotation must preserve any version that a consumer still needs.
The Django strategy preserves the field encryption key and stages the next signing key.
`cms/assets/upload_token.py` verifies against `SECRET_KEY` and `SECRET_KEY_FALLBACKS`.
The Cognito function must identify the active client secret before it retires another.

Changing the stored bootstrap password does not change a running legacy domain controller.
`engine/services/_common.py` checks provider scoping and returns `DC_DOMAIN_PASSWORD`
for legacy compatibility; legacy `dc_setup.py` refuses AWS.
Live native EC2 RAES domain controllers rotate through `range-credentials rotate`
(`shifter/engine/provisioner/realization/ec2/rotation.py`) over the pinned management channel.
When `dc-domain-password` rotates, the portal queues exhaustive `range-credentials rotate`
runs across ready native EC2 RAES ranges and tracks their completion before reporting success.

## GCP portal controls (#3066)

GCP deployments reuse the same shared policy contract, CMS administration
service, durable reservation state, REST API, and portal settings UI as AWS
(#3032). The GCP adapter (`shared/cloud/gcp/secret_rotation.py`) manages
Secret Manager rotation metadata and schedules through exact resource IDs.
The [GCP secret rotation design](gcp-secret-rotation-design-3066.md) records the
full inventory, data flows, and security controls.

| Target | Capability | Default | Mechanism |
| --- | --- | --- | --- |
| `django` | `supported` | 30 days | Staged signing key rotation with `django_secret_key_fallbacks`. |
| `field-encryption` | `supported` | 90 days | `MultiFernet` key ring (`FIELD_ENCRYPTION_KEY_FALLBACKS`) and batch re-encryption via `MultiFernet.rotate()`. |
| `guacamole-json-auth` | `supported` | 30 days | 32-byte hex key rotation with coordinated `guacamole-runtime` refresh and restart. |
| `guacamole-db` | `supported` | 30 days | Cloud SQL `guacamole_admin` password rotation, Secret Manager update, and `guacamole-runtime` refresh. |
| `openfga-preshared` | `supported` | 30 days | Overlapping `OPENFGA_AUTHN_PRESHARED_KEYS` list rotation. |
| `redis` | `unsupported` | `never` | Standard Memorystore (`google_redis_instance`) has no dual-token rotation; toggling AUTH drops authentication and disconnects clients. |
| `dc-domain-password` | `unsupported` | `never` | Updating Secret Manager does not rotate live Windows domain controllers. |
| `db`, `db-provisioner`, `db-migration` | `not_applicable` | n/a | `settings_gcp.py` requires Cloud SQL IAM authentication; static SQL password bundles are dormant. |

Optional email API keys (`email`) use manual vendor-native overlap (SendGrid
parallel keys; Mailgun 48-hour grace period). OpenFGA TLS certificates and
OpenVPN PKI use separate certificate renewal workflows; `vpn-pool/release` is
deployment metadata. The initial operator bootstrap password stays `never` per
`NIST SP 800-63B`.

## Consumer refresh

`scripts/bootstrap/aws_rollout.py` enables `platformCredentialRefresh` and supplies the
Guacamole secret ARNs whenever the `platformCredentialRefresh` role and both secret ARNs
are present. The portal also enforces a 24-hour overlap window for `cognito` and `django`.
This stops a second immediate rotation before the daily refresh cycle runs.

When enabled, the `platform-credential-refresh` CronJob runs daily. It copies the
current Guacamole database login and JSON-auth key into the
`guacamole-runtime` Kubernetes Secret. It then requests a restart of the named Deployments.
A successful patch does not prove that the pods restarted.

The Kubernetes Role allows only `patch` on that Secret and those Deployments. The IAM role
reads only the two Guacamole secrets.

## Range credentials

The provisioner creates the per-range credentials of a native EC2 range. Only
the provisioner has the pinned management channel and the guest facts, so a
Secrets Manager rotation Lambda cannot change them.

1. The launcher loop queues a `range-credentials rotate` operation for each
   ready EC2 range whose credentials are due. It queues at most three for each
   pass.
2. The launch intent records a maintenance authority from the range's current
   admission. Dispatch rechecks it against unchanged range custody.
3. The provisioner stages each new value as `AWSPENDING`, applies it on the
   guest, and then makes it `AWSCURRENT`. The management key stays authorized
   beside the new key until the new key is proven and current.
4. The receipt sets `rotated_at`. A failed rotation stays due, and a later pass
   queues it again.

Guest SSH host keys do not rotate. They identify the guest, and the provisioner
and participants pin them. Rotation changes scenario account passwords during a
long exercise; each new value keeps its authored strength.

## Evidence

Each rotation Lambda writes to its CloudWatch log group. Each range rotation
writes an audit event against the range when it is queued, when it completes,
and when it fails. Audit events name the rotation and the operation, never the
value.

## References

- [Secrets rotation runbook](../dev/secrets-rotation-runbook.md)
- [GitHub-less AWS deployment design](github-less-aws-deployment-design-2573.md)
