# Secrets rotation runbook

Part of the BigRAE deploy and operations docs; start at the [documentation home](../index.md).

These are the operator procedures for the mechanisms in the
[secrets rotation strategy](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/secrets-rotation-strategy.md).
Every mechanism is automatic. Use these procedures to force a rotation, to
check a rotation, or to recover from a failure.

Never put a secret value in argv, a log, a Terraform output, or an issue
comment.

## Configure rotation intervals at deploy time

Set `settings.secret_rotation` in `bigrae.yaml` to define the deployment
baseline for each AWS portal secret. Each value is a whole number of days from
`1` to `365` (`2` to `365` for startup-bound `cognito` and `django`, so the
daily credential refresh cycle adopts each version), or `"never"` to disable
automatic rotation:

```yaml
settings:
  secret_rotation:
    database: 7
    cognito: 30
    django: 30
    dc-domain-password: 30
```

| Secret target | Default interval | Terraform variable |
| --- | --- | --- |
| `database` | 7 days | `db_master_password_rotation_days` |
| `cognito` | 30 days | `cognito_secret_rotation_days` |
| `django` | 30 days | `django_secret_rotation_days` |
| `dc-domain-password` | 30 days | `dc_domain_password_rotation_days` |

When you omit a key or omit the `settings.secret_rotation` block, the default
interval applies. Setting a value to `"never"` (or `null` in Terraform) stops
automatic rotation only. You can still start an immediate rotation. For
`database: "never"`, the AWS rollout step cancels the default 7-day rotation
that RDS creates automatically when `manage_master_user_password` is enabled.

AWS ranges use the native `ec2` backend, so live domain controllers rotate
through `range-credentials rotate`. Rotating `dc-domain-password` in the portal
refuses while any legacy non-RAES AWS range is active and queues immediate
`range-credentials rotate` runs for ready native EC2 RAES ranges.

## GCP secret rotation (#3066)

Set `settings.secret_rotation` in `bigrae.yaml` to define the single
deploy-time baseline for GCP Secret Manager rotation. The GCP deployer derives
Terraform's `secret_rotation_days` directly from that block and renders
`SECRET_ROTATION_POLICY_JSON` for the portal. Each value is a whole number of
days from `1` to `365` (`2` to `365` for startup-bound secrets), or `"never"`
to disable automatic rotation.

| Target | Terraform secret | Default | Notes |
| --- | --- | --- | --- |
| `django` | `app` | 30 days | Uses `django_secret_key_fallbacks` and retires old keys after adoption. |
| `field-encryption` | `field-encryption` | 90 days | Independent secret; uses `MultiFernet` key ring and CAS re-encryption. |
| `guacamole-json-auth` | `guacamole-json-auth` | 30 days | Refreshes `guacamole-runtime` and restarts portal and Guacamole. |
| `guacamole-db` | `guacamole-db` | 30 days | Rotates `guacamole_admin` SQL password and refreshes `guacamole-runtime`. |
| `openfga-preshared` | OpenFGA runtime/admin | 30 days | Uses overlapping `OPENFGA_AUTHN_PRESHARED_KEYS` and retires old keys after adoption. |
| `redis` | `redis` | `never` | Unsupported on Standard Memorystore Redis (no dual-token rotation). |
| `dc-domain-password` | `dc-domain-password` | `never` | Unsupported for live Windows domain controllers. |
| `db`, `db-provisioner`, `db-migration` | `db*` | n/a | Not applicable under mandatory Cloud SQL IAM authentication. |

Terraform always creates one CMEK-encrypted Pub/Sub topic and pull subscription
and attaches the topic to every rotatable secret. This keeps runtime schedule
enablement working even when a deployment starts with `"never"`. Terraform
ignores subsequent changes to `rotation` so portal overrides survive redeploy.

After deploy, platform superusers manage supported GCP targets in **Administer >
Platform settings > Secret rotation**:

1. Choose **Rotate every (days)** or **Never**, then select **Save interval**.
2. Select **Reset to default** to remove a UI override and return to the
   deployment baseline.
3. Select **Rotate now** to start an immediate rotation. Immediate rotation
   works even when automatic rotation is set to **Never** and keeps the
   configured schedule unchanged.

Unsupported and not-applicable targets display the reason in the UI and keep
mutating buttons disabled.

To re-encrypt existing database rows after rotating `field_encryption_key`,
run `cms.services.field_encryption_rotation.rotate_encrypted_model_fields()`
before removing the old key from `field_encryption_key_fallbacks`.

## Manage rotation in the portal UI

Platform superusers can change intervals and start rotations from **Administer >
Platform settings > Secret rotation**:

1. To change an interval, choose **Rotate every (days)** and enter a whole
   number from `1` to `365`, or choose **Never**. Select **Save interval**.
2. To remove a UI override and return to the deployment default, select **Reset
   to default**.
3. To rotate a secret immediately, select **Rotate now**. This works even when
   the interval is set to **Never** and preserves the current interval.

The portal records each change and immediate rotation in the audit log without
recording any secret value.

To apply a changed deployment baseline (including `"never"` for a fresh RDS
database) when a target has no UI override, call the audited reconcile
endpoint:

```bash
POST /api/v1/administer/secret-rotation/<target>/reconcile/
```

Reconcile preserves any existing UI override (`effective_source: "runtime"`).
Read requests (`GET /api/v1/administer/secret-rotation/`) never modify provider
schedules.

## Force a platform secret rotation

1. List the product secrets, and select the one that names the deployment:
   `aws secretsmanager list-secrets --filters Key=name,Values=shifter --query 'SecretList[].[Name,ARN]'`.
   Names start with `shifter-<environment>-` or `shifter/<environment>/`.
2. Start the rotation:
   `aws secretsmanager rotate-secret --secret-id <secret-arn>`.
3. Watch the CloudWatch log group of the rotation function. The function logs
   the step names only, never a value.
4. Confirm the rotation:
   `aws secretsmanager describe-secret --secret-id <secret-arn> --query LastRotatedDate`.

The RDS master password rotates under RDS. Use
`aws secretsmanager rotate-secret` on the RDS-managed secret to force it.

## Refresh consumers now

The `platform-credential-refresh` CronJob runs daily. To refresh at once after a
forced rotation, start a Job from it:

```bash
kubectl -n <platform-namespace> create job --from=cronjob/platform-credential-refresh refresh-now
kubectl -n <platform-namespace> wait --for=condition=complete job/refresh-now --timeout=15m
```

## Rotation failure

Secrets Manager does not promote a new value when a step fails. The previous
value stays `AWSCURRENT`, and consumers keep working.

1. Read the rotation function's log group for the failed step.
2. Correct the cause, for example a network path or an IAM grant.
3. Force the rotation again. A pending version from the failed attempt is
   replaced.

## Range credentials

The launcher loop rotates the credentials of each ready native EC2 range 30
days after readiness or the last rotation. No operator step is necessary.

To check a range, read its rotation record in the Django shell:

```python
from engine.models import RangeCredentialRotation
row = RangeCredentialRotation.objects.get(range__request__request_id="<request-id>")
row.rotated_at, row.operation_failed
```

A failed rotation stays due, and the next pass queues it again. If rotations of
one range keep failing, read the provisioner Job log for that operation. The log
names the error type only.

## Platform API tokens

Platform API tokens (`shared.api_tokens.ApiToken`) expire and are revoked. They
do not use Secrets Manager. Issue each token with a bounded TTL
(`API_TOKEN_MAX_TTL_DAYS`, default 365). To rotate one, issue a replacement,
update the client, and then revoke the old token. `shared.api_tokens` audits
each create and revoke in `AuditLog`. The raw token is shown once and never
logged.
