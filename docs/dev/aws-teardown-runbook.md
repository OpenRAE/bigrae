# AWS deployment teardown

Part of the BigRAE deploy and operations docs; start at the [documentation home](../index.md).

Use this runbook to tear down one AWS deployment and to recover from an
incomplete teardown. `deploy.py aws-destroy` is the supported path (ADR-073).
Obtain approval for the exact deployment before any destructive step.

## 1. Run the teardown

Assume the deploy role, then run:

```bash
./scripts/bootstrap/deploy.py aws-destroy --store s3://<config-bucket> --confirm <environment> --profile <deploy-profile>
```

`--confirm` must equal the deployment name. `--dry-run` shows the steps without
changes. The command takes the deployment lock and then, for each root in the
order EKS, portal, range, core:

1. It skips a root whose state is empty, so a rerun after a partial teardown is
   safe.
2. It lifts deletion protection with a targeted apply. On the portal root this
   covers the RDS instances, Cognito, and the inspection Network Firewall. On
   the range root it covers the range Network Firewall. It lifts protection only
   on resources whose live tags prove the deployment owns them.
3. It empties the S3 buckets that the root's state owns, after a tag ownership
   check. It never empties the state bucket.
4. Before the core destroy, it empties the core ECR repositories.
5. It destroys the root with the deployment var file.

After the last root, it runs the `account-recovery` sweep and fails if any
resource tagged with the deployment remains.

The command keeps the state bucket, the config bucket, and the foundation root
(`platform/terraform/global/iam`), because the deploy role runs the teardown.

## 2. Retire the foundation

To retire the deployment completely, use administrator credentials:

1. Destroy the foundation root. Use the backend key
   `<environment>/foundation/terraform.tfstate` in the state bucket and pass
   `environment`, `aws_region`, and `operator_principal_arns`.
2. Empty and delete the config bucket, then the state bucket. Both are
   versioned: delete every object version and delete marker, then the bucket.

Destroy the foundation before you delete the state bucket, which holds its
state. Otherwise a later foundation apply collides with the surviving deploy
role and boundary policy (`EntityAlreadyExists`).

## Known destroy stalls

Confirm current ownership and stopped writers before a direct cleanup action.
These patterns do not authorize broad deletion or changes to another deployment.

- **A rotation Lambda ENI blocks a security group or subnet.** A VPC rotation
  function's ENI can remain for over 20 minutes after the function is deleted.
  Confirm its ownership and `Status=available`, then delete it:

  ```bash
  aws ec2 describe-network-interfaces \
    --filters Name=description,Values="AWS Lambda VPC ENI-*rotation*" \
    --query 'NetworkInterfaces[?Status==`available`].NetworkInterfaceId' --output text
  aws ec2 delete-network-interface --network-interface-id <eni-id>
  ```

- **Log buckets refill during the destroy.** Log writers can refill a bucket
  after it is emptied, so the destroy returns `BucketNotEmpty`. Stop the
  writers, run `aws-destroy` again, and it empties and deletes the bucket.
- **Log groups survive the range destroy.** In-flight log delivery can recreate
  range flow-log, Network Firewall, or Route 53 resolver log groups. A later
  apply then fails with `ResourceAlreadyExistsException`. Delete the groups that
  remain:

  ```bash
  for lg in $(aws logs describe-log-groups \
    --query 'logGroups[?contains(logGroupName,`<environment>-range`)||contains(logGroupName,`<environment>-portal`)].logGroupName' \
    --output text); do aws logs delete-log-group --log-group-name "$lg"; done
  ```

A KMS or deletion-protection failure requires investigation of the exact owned
resource and state address. AWS keys use scheduled deletion. Do not remove
state merely to report success.

## Leftovers that block a fresh apply

`account-recovery` finds the leftovers of an incomplete teardown:

```bash
# Read-only detection:
./scripts/bootstrap/deploy.py account-recovery --env <environment> --region <region> --profile <profile>
# Detect and delete the owned leftovers:
./scripts/bootstrap/deploy.py account-recovery --env <environment> --region <region> --profile <profile> --sweep
```

It refuses a live deployment and requires matching names plus `Project=shifter`
and `Environment=<environment>` tags. It never deletes data-bearing resources.
See `scripts/bootstrap/README.md` for the full safety model.

These classes stay manual. Run them after `account-recovery` reports clean, and
delete only what discovery lists:

- **RDS DB subnet groups** (`<environment>-portal-db-subnet`,
  `<environment>-portal-guacamole-db-subnet`):

  ```bash
  aws rds describe-db-subnet-groups \
    --query "DBSubnetGroups[?starts_with(DBSubnetGroupName, '<environment>-portal')].DBSubnetGroupName" --output text
  aws rds delete-db-subnet-group --db-subnet-group-name <name>
  ```

- **ElastiCache subnet group** (`<environment>-portal-redis`):

  ```bash
  aws elasticache delete-cache-subnet-group --cache-subnet-group-name "<environment>-portal-redis"
  ```

- **Security groups** (`<environment>-portal*`, tagged `Project=shifter`). A
  leftover group usually lingers because an ENI still references it. Never
  delete a VPC `default` group:

  ```bash
  aws ec2 describe-security-groups \
    --filters "Name=tag:Project,Values=shifter" "Name=tag:Environment,Values=<environment>" \
    --query "SecurityGroups[?GroupName!='default' && starts_with(GroupName, '<environment>-portal')].[GroupId,GroupName]" --output text
  aws ec2 delete-security-group --group-id <sg-id>
  ```
