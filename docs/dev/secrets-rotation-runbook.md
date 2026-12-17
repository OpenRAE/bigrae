# Secrets rotation runbook

Part of the BigRAE deploy and operations docs; start at the [documentation home](../index.md).

These are the operator procedures for the mechanisms in the
[secrets rotation strategy](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/secrets-rotation-strategy.md).
Every mechanism is automatic. Use these procedures to force a rotation, to
check a rotation, or to recover from a failure.

Never put a secret value in argv, a log, a Terraform output, or an issue
comment.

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
