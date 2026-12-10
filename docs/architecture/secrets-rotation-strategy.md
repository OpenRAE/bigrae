# Secrets rotation strategy

Status: accepted strategy. Issue #159 set the first strategy. Issues #3032,
#3034, and #2573 replaced the manual and conditional mechanisms with automatic
rotation. [ADR-073](../adr/073-github-less-aws-deployment.md) records the
binding rules.

This document states the rotation policy for each AWS credential class. The
operator procedures are in the
[secrets rotation runbook](../dev/secrets-rotation-runbook.md).

## Scope

| Class | Examples |
| --- | --- |
| Platform secrets | RDS master, Django keys, Cognito client, Redis AUTH, Guacamole database login, Guacamole JSON-auth key, DC domain password |
| Range credentials | Management SSH keys, local account passwords and keys, domain account, authority, and DSRM passwords of a native EC2 range |
| Platform API tokens | `shared.api_tokens.ApiToken` |

The Django `field_encryption_key` does not rotate. A change makes the encrypted
fields unreadable without a re-encryption migration. GCP secrets are out of
scope.

## Principles

1. Each Secrets Manager secret that the product creates rotates automatically.
2. Each value has one canonical secret. No root copies another root's secret.
3. Pods read secrets once at start. Each rotation therefore keeps the previous
   value valid until all consumers restart.
4. No credential value appears in a log, a command line, a Terraform output, a
   result payload, or an issue comment.

## Policy

| Secret | Mechanism | Cadence | Overlap |
| --- | --- | --- | --- |
| RDS master | RDS manages the password (`manage_master_user_password`) | RDS default | Deploy Jobs read the current value at start. Runtime workloads use RDS IAM authentication. |
| Django keys | Shared rotation Lambda, `django-staged` strategy | 30 days | The staged key becomes the signing key. Pods accept the signing, staged, and previous keys. |
| Cognito client | Cognito rotation Lambda, `AddUserPoolClientSecret` | 30 days | The client holds two secrets. The previous secret stays valid until the next rotation. |
| Redis AUTH | Redis rotation Lambda, ElastiCache `ROTATE` | 90 days | ElastiCache keeps the previous token valid. |
| Guacamole database login | Alternating-users database Lambda | 30 days | The previous login stays valid until the next rotation. |
| Guacamole JSON-auth key | Shared rotation Lambda, `hex` strategy | 30 days | The daily refresh copies the key and restarts the portal and Guacamole together. |
| DC domain password | Shared rotation Lambda, `password` strategy | 30 days | The provisioner reads the password once for each range. |
| Range credentials | `range-credentials rotate` provisioner operation | 30 days after readiness or the last rotation | See [Range credentials](#range-credentials). |
| Platform API tokens | Token expiry and audited revoke | Token TTL, at most `API_TOKEN_MAX_TTL_DAYS` | Issue a replacement, update the client, then revoke the old token. |

## Consumer refresh

The `platform-credential-refresh` CronJob runs daily on AWS. It copies the
current Guacamole database login and JSON-auth key into the
`guacamole-runtime` Kubernetes Secret. It then restarts the named Deployments,
so each pod reads the current value of every rotated secret. Its Kubernetes
Role allows only `patch` on that Secret and those Deployments. Its IAM role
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
- [API token authentication](api-token-authentication-677.md)
