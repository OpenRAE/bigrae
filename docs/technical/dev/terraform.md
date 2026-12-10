# Terraform

This reference describes current Terraform ownership and contributor command syntax.
Use [Install on Google Cloud](../../getting-started/install-gcp.md) for operator installation.
Use [deployment configuration and recovery](../../dev/deployment-configuration.md) for state selection and historical cleanup.

## Directory Structure

```
platform/terraform/
├── environments/
│   └── aws/                  # Parameterized AWS roots (ADR-073)
│       ├── core/             # ECR repositories and the cost budget
│       ├── range/            # Range VPC infrastructure
│       ├── portal/           # Portal data plane
│       └── eks/              # EKS control plane and workload identities
├── modules/                  # Reusable modules
│   ├── portal/
│   │   ├── backup-alerts/    # Backup failure alerting
│   │   ├── cognito/          # User pool, OIDC
│   │   ├── eks/              # Cluster, ingress, Guacamole, and workload identities
│   │   ├── eks-provisioner-env/ # Range and data-plane runtime metadata
│   │   ├── messaging/        # SNS/SQS for events
│   │   ├── rds/              # PostgreSQL database
│   │   ├── redis/            # ElastiCache Redis
│   │   ├── s3/               # User storage bucket
│   │   ├── secret-rotation/  # Shared Secrets Manager rotation function
│   │   ├── ses/              # Transactional email identities
│   │   ├── ssm/              # SSM parameters
│   │   └── vpc/              # Portal VPC, subnets, inspection firewall
│   ├── range/
│   │   └── vpc/              # Range VPC, Network Firewall
│   ├── engine-state/         # Engine state bucket and DynamoDB runtime locks
│   ├── log-aggregation/      # Centralized logging
│   └── ecr/                  # Container registries
└── global/
    └── iam/                  # AWS foundation: the operator-only deploy role
```

GCP work lives in a parallel tree so it cannot collide with the AWS deploy path:

```
platform/terraform/gcp/
├── environments/
│   └── platform/            # Shared execution root
└── modules/
    └── platform-core/       # VPC, GKE, Cloud SQL, Memorystore, Artifact Registry, Pub/Sub, GCS, ingress IP, Cloud Armor, optional DNS, secrets
```

Current source retains only the shared GCP execution directory.
An operator deployment keeps values in its private bundle.
Contributor CI would need an explicitly authorized target and value source.

The GCP control plane is packaged separately as a Helm chart:

```
platform/charts/shifter/
├── templates/              # Deployments, services, ingress, BackendConfig, RBAC
├── values.yaml             # Chart defaults
├── values-gcp-dev.yaml     # gcp-dev environment overrides
└── values-gcp-prod.yaml    # gcp-prod environment overrides
```

## State Management

Each component has its own state file:

| Component | State Key |
|-----------|-----------|
| Core (ECR) | `{env}/core/terraform.tfstate` |
| Range | `{env}/range/terraform.tfstate` |
| Portal | `{env}/portal/terraform.tfstate` |
| EKS | `{env}/eks/terraform.tfstate` |
| Foundation | `{env}/foundation/terraform.tfstate` |

Each AWS root has a partial S3 backend. `deploy.py` writes the bucket, the key,
and the region from the deployment input bundle. The Portal stack reads the Core
and Range state as remote-state data sources through those keys. State uses S3
native locking (`use_lockfile = true`) in the bucket that `aws-foundation`
creates.

The `engine-state` module creates a DynamoDB table for provisioner runtime
locks. It is not the Terraform backend lock.

## Working Locally

Obtain authority for the selected deployment before an apply, import, destroy, or state change.
Use the original private backend inputs and review the saved plan.
State and plan files can contain secrets; keep them in owner-only private storage.
These contributor examples do not authorize production changes.

### Initialize

An AWS root takes its backend and values from `deploy.py`. To plan an AWS
deployment without changes, run:

```bash
./scripts/bootstrap/deploy.py aws-deploy --store s3://<config-bucket> --dry-run
```

For credential-free local validation of an AWS root:

```bash
cd platform/terraform/environments/aws/portal
terraform init -backend=false -lockfile=readonly
terraform validate
```

For the staged GCP tree, local validation still runs without a remote backend:

```bash
cd platform/terraform/gcp/environments/platform
terraform init -backend=false -lockfile=readonly
terraform validate
```

`scripts/bootstrap/deploy.py gcp-deploy` creates and hardens the GCS backend
bucket `${project_id}-terraform-state` before it runs `terraform init`, for an
operator and for CI. A deployment that runs without GitHub keeps its Terraform
values in its deployment input bundle. Retained environment tfvars provide contributor examples.
No GCP target is currently selectable in `deploy.yml`.
A deployment bundle can contain these public edge and operator-access settings:

```hcl
public_hostname             = "shifter.example.com"
enable_managed_tls          = true
gke_master_authorized_cidrs = []
create_dns_managed_zone = false
dns_managed_zone_name   = ""
dns_zone_dns_name       = ""
dns_record_ttl          = 300
```

`gcp-deploy` sets `public_hostname` from `deployment.domain` and sets
`enable_managed_tls = true`; those values win over a tfvars value. It fails
before Terraform apply unless `gke_master_authorized_cidrs` is empty or holds
only connected RFC1918 networks. Applies of the GCP platform root run through `gcp-deploy`.

### Plan and apply

`deploy.py aws-deploy` plans each AWS root to a saved plan and applies exactly
that plan. Do not run a separate local apply against deployment state.

### RDS Change Application

An RDS apply is incomplete while AWS reports pending modifications for the affected instance. This includes instance class, storage, engine, and dynamic parameter changes. For dev-only RDS resources, prefer explicit
`apply_immediately` module inputs that default to applying intended changes
during the current deploy. Production must keep change timing deliberate:
either pass an explicit maintenance-window choice through the same module
surface or use a separate reviewed change flow.

`apply_immediately` does NOT remediate every RDS change. Static parameters and major version upgrades can require a reboot. Class changes can retain `PendingModifiedValues` until maintenance completes. Plan that completion explicitly. The post-apply check will surface that residual state, but it does
not by itself drive a reboot. When you change one of those fields, plan a
follow-up reboot (or a maintenance-window-gated path) explicitly.

Post-apply checks run in `deploy.py aws-deploy` after the portal apply, where
the AWS credentials and the deployment context are already present. They read
the Terraform outputs to identify the managed DB instances; no checker hardcodes
an instance name. When the bundle sets `db_apply_immediately = true`, a
successful apply that leaves non-empty `PendingModifiedValues` is an incomplete
deploy and fails the run. Without it, RDS changes follow the maintenance window
and the check does not run.

## Configuration vs Secrets

### In the deployment input bundle

The AWS roots commit no tfvars. Each root gives product defaults. The bundle's
`terraform.tfvars.json` holds the deployment values:

```json
{
  "terraform_state_bucket": "<state-bucket>",
  "domain_name": "portal.your-domain.example",
  "ses_domain": "your-domain.example",
  "alarm_email": "your-team@your-domain.example",
  "allowed_email_domains": ["your-domain.example"],
  "user_storage_bucket": "<globally-unique-bucket>"
}
```

[Deploy BigRAE on AWS](../../dev/aws-deployment.md#3-write-the-deployment-input-bundle)
lists every deployment value. Current AWS application workloads deploy through
the shared Helm chart. The portal root supplies persistent services; it does
not run the application containers. Use
[EKS operations](../../ops/portal-eks-operations.md) for deployment and recovery.

### In Cloud Secret Managers (Runtime)

Database passwords, API keys, and runtime signing keys are stored in the cloud
secret manager and accessed at runtime. For the current `gcp-dev` slice,
Terraform seeds the app, DB, and Guacamole runtime bundles needed for first
boot. GCP provisions Identity Platform directly. Bootstrap seeds the first provider account. There is no separate OIDC runtime secret for this path. The secure portal flow uses browser-side
Google auth and app-side verified-token exchange rather than server-side
password handling in Django.

## Module Patterns

### Input Validation

```hcl
variable "environment" {
  type = string
  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "Environment must be dev or prod."
  }
}
```

### Consistent Tagging

```hcl
locals {
  common_tags = {
    Project     = "shifter"
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}

resource "aws_instance" "example" {
  # ...
  tags = merge(local.common_tags, {
    Name = "${var.environment}-example"
  })
}
```

### Resource Naming

Pattern: `shifter-{environment}-{component}`

Examples:
- `shifter-dev-portal-ec2`
- `shifter-prod-range-vpc`
- `shifter-dev-user-storage`

## Provider Configuration

```hcl
terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "shifter"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}
```

## Common Operations

### Import Existing Resource

```bash
AWS_PROFILE=$PANW_SHIFTER_DEV_PROFILE terraform import \
  aws_instance.example i-1234567890abcdef0
```

### Remove Resource from State

```bash
AWS_PROFILE=$PANW_SHIFTER_DEV_PROFILE terraform state rm \
  aws_instance.example
```

### View Current State

```bash
AWS_PROFILE=$PANW_SHIFTER_DEV_PROFILE terraform state list
AWS_PROFILE=$PANW_SHIFTER_DEV_PROFILE terraform state show aws_instance.example
```

### Format All Files

```bash
terraform fmt -recursive
```

## Adding New Infrastructure

1. Create module in `platform/terraform/modules/` if reusable
2. Add it to the root under `platform/terraform/environments/aws/`
3. Give each new variable a product default, or add it to the bundle values in
   [Deploy BigRAE on AWS](../../dev/aws-deployment.md)
4. Test in a development deployment first

For GCP work:

1. Add reusable modules under `platform/terraform/gcp/modules/`
2. Wire them into `platform/terraform/gcp/environments/platform/`
3. Provision provider-native shared services there first: Pub/Sub, GCS, Secret Manager, Cloud SQL, Memorystore, ingress IPs
4. Stage the matching chart changes under `platform/charts/shifter/`; the chart is the only GCP Kubernetes renderer
5. Keep the remote backend, deploy credentials, and rendered runtime config aligned with the Terraform outputs
6. Do not weaken or replace the AWS roots while expanding GCP

## Debugging

### Enable Logging

```bash
export TF_LOG=DEBUG
terraform plan
```

### Common Issues

**State Lock Error**
```bash
# Force unlock (use carefully)
terraform force-unlock LOCK_ID
```

**Provider Cache Issues**
```bash
rm -rf .terraform
terraform init
```

**Plan Drift**
- Someone made manual changes in console
- Run `terraform plan` to see differences
- Either import or recreate the resource

## Don'ts

- do not use `terraform apply -auto-approve` locally
- do not hardcode values that vary by environment
- do not store state locally (use the existing remote backend for the target environment)
- do not skip `terraform plan` review
- do not apply prod changes without PR review
