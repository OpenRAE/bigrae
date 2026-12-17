# GitHub-less AWS deployment design (#2573)

Status: implementation design. Date: 2026-11-29.

This design records the decisions for issue #2573. The work lands with #2563 in
one pull request. An operator stands up, updates, and tears down an AWS
deployment with no dependency on GitHub. A new AWS deployment needs no change to
this repository. ADR-073 records the binding decision.

The GCP counterpart is [ADR-070](../adr/070-github-less-gcp-deployment.md) and its
[design](./github-less-gcp-deployment-design-2571.md). This design reuses the
GCP model where the providers allow it.

## Context

Before this change, an AWS deployment depended on this repository and on GitHub:

| Dependency | Mechanism before this change |
| --- | --- |
| Deployment definition | Committed `platform/terraform/environments/{dev,prod}` roots, with committed tfvars, backend files, regions, and names. |
| Foundation | `global/iam` trusted GitHub OIDC subjects and held committed GitHub repository and owner IDs. |
| Execution | `deploy.yml` called `_core.yml`, `_range.yml`, `_shifter-engine.yml`, and `_shifter-platform.yml` on a self-hosted runner. |
| Execution host | `global/github-runner` ran an EC2 runner in a VPC peered to the EKS VPC. |
| Images | Each deploy built the control-plane images and pushed them to ECR. |
| Guest images | `packer.yml` built AMIs in the account and wrote `/shifter/ami/*` pointers. |
| Teardown | `aws-env-destroy.yml` ran `aws_env_destroy.py` under the GitHub deploy role. |
| Secrets | Six Secrets Manager secrets had no rotation, under a repository-wide Checkov skip. The EKS root copied four portal secrets into its own containers. |
| Range credentials | The provisioner created per-range credentials in Secrets Manager. Nothing rotated them. |

## Decision summary

1. Four parameterized roots replace the committed environment roots. The deploy
   command supplies every value from the deployment input bundle.
2. The foundation root creates one deploy role. Only named operator principals
   can assume it. The foundation holds no GitHub trust.
3. One deploy command and one destroy command serve every AWS deployment. They
   reuse the GCP deploy stages, process runner, release manifest, provenance
   verification, scan gate, and rollout checks.
4. A deployment copies the published release images into its own ECR
   repositories. A deploy builds no image.
5. Each deployment keeps its inputs in an S3 deployment config bucket. Secret
   values stay in Secrets Manager.
6. Every Secrets Manager secret that the product creates has rotation. Each
   value has one canonical secret. The repository-wide `CKV2_AWS_57` skip is
   removed. The provisioner rotates the per-range credentials of each ready
   native EC2 range through a `range-credentials rotate` operation.
7. The GitHub AWS deploy workflows, the AWS runner, and the AWS Packer
   workflows are removed.

## Architecture

### Terraform roots

| Root | Path | Content |
| --- | --- | --- |
| Foundation | `platform/terraform/global/iam` | Deploy role, permissions boundary, deploy policies, operator tunnel policy, outbound web identity federation. |
| Core | `platform/terraform/environments/aws/core` | ECR repositories and the S3 cost budget. |
| Range | `platform/terraform/environments/aws/range` | Range VPC, engine state, SSM export, and the range guest AMI pointers. |
| Portal | `platform/terraform/environments/aws/portal` | Portal data plane: VPC, RDS, Redis, Cognito, messaging, storage, mail, and logs. |
| EKS | `platform/terraform/environments/aws/eks` | EKS control plane, workload identities, edge, and the platform secrets. |

Each root takes `environment` and `aws_region` as required inputs. The
`environment` value is a 3-20 character slug. It prefixes every resource name.
Each root has a partial S3 backend. The deploy command supplies the bucket,
the key `<environment>/<root>/terraform.tfstate`, and the region. The portal
root reads the core and range state through those keys.

The range root writes `/shifter/ami/<role>` from the `range_ami_ids` input. The
provisioner reads those pointers. An operator builds the AMIs with the shipped
Packer templates and records the IDs in the bundle.

### Identity

The foundation creates `shifter-<environment>-deploy`. Its trust admits only
the ARNs in `operator_principal_arns`. An IAM user must sign in with MFA and set
its user name as the source identity. A role is trusted by its exact ARN, and
its identity provider enforces MFA. The role keeps the existing deploy policies
and the permissions boundary for the roles that it creates.

The operator reaches the private EKS API through the operator access node and
Session Manager port forwarding. No VPC peering to a runner remains.

### Secrets and rotation

Pods read secrets only at start. After a rotation, old and new pods can run at
the same time. Each rotation therefore keeps both generations working until all
consumers restart.

| Secret | Owner | Rotation | Overlap |
| --- | --- | --- | --- |
| RDS master | RDS (`manage_master_user_password`) | RDS-managed | Deploy Jobs read the current value when they start. |
| Django app keys | EKS module | Shared rotation Lambda, `django-staged` strategy | Each rotation promotes the staged key and stages a new one. Pods accept the current, staged, and previous keys. The field encryption key never rotates. |
| Cognito client | Cognito module | Client secret Lambda (`AddUserPoolClientSecret`) | The previous client secret stays valid until the next rotation. |
| Redis AUTH | Redis module | Existing Lambda, ElastiCache `ROTATE` | ElastiCache keeps the previous token valid. |
| Guacamole database login | EKS module | Existing alternating-users database Lambda | The previous login stays valid until the next rotation. |
| Guacamole JSON-auth key | EKS module | Shared rotation Lambda, `hex` strategy | The credential refresh copies the key and restarts the portal and Guacamole together. |
| DC domain password | Portal root | Shared rotation Lambda, `password` strategy | The provisioner reads the password once for each range. |

The EKS root no longer copies portal secrets. Each workload identity reads the
canonical secret and its key directly.

A credential refresh CronJob runs daily. It copies the current values into the
Kubernetes Secrets that consumers mount, and it restarts the Deployments that
read secrets at start. Each secret rotates every 30 days.

### Range credential rotation

The provisioner creates the per-range credentials of a native EC2 range in
Secrets Manager. A Secrets Manager rotation Lambda cannot change them: only the
provisioner has the pinned management channel and the guest facts. A scheduled
range operation therefore rotates them.

| Step | Owner | Action |
| --- | --- | --- |
| Select | Launcher loop | Each pass queues at most three ready EC2 ranges whose credentials are 30 days old or older. |
| Admit | Portal | The launch intent records a maintenance authority from the range's current admission. Dispatch rechecks it against unchanged range custody. |
| Rebuild | Provisioner | It finds each running guest by its ownership tags and reads the management facts from the immutable RAES input and Secrets Manager. |
| Rotate | Provisioner | Each credential is staged as `AWSPENDING`, applied on the guest, and then made `AWSCURRENT`. |
| Record | Portal | The receipt sets `rotated_at`. A failure leaves the credentials due for the next pass. |

| Credential | Guest change |
| --- | --- |
| Management SSH key | Authorize the new key beside the current key, prove the new key, promote it, and then remove the old key. |
| Local account password or key | Run the existing account plan with the staged value. |
| Domain account and authority passwords | Run the existing directory plans with the staged value. |
| DSRM password | Copy the staged value from a temporary disabled account with `ntdsutil`, then remove the account. |

The Windows startup script keeps a provisioner-owned management key set, so a
guest reboot does not restore the old key. Guest SSH host keys do not rotate:
they identify the guest, and the provisioner and participants pin them. GCP
ranges are out of scope.

### Commands

| Command | Identity | Purpose |
| --- | --- | --- |
| `aws-foundation` | Operator | Create the state bucket and apply the foundation root. |
| `aws-config` | Operator | Publish the deployment input bundle to the deployment config bucket. |
| `aws-deploy` | Deploy role | Install or update a deployment from a release and a bundle. |
| `aws-destroy` | Deploy role | Tear down a deployment after an explicit confirmation. |

`aws-deploy` runs these stages: inputs, infrastructure, images, scan, rollout,
and verify. They reuse the GCP stage modules for the release manifest,
provenance, scan, and rollout checks.

### Deployment input bundle

| Object | Content |
| --- | --- |
| `bigrae.yaml` | Root installation config. Secrets appear only as references. |
| `terraform.tfvars.json` | Values for the four roots. |
| `range-images.json` | AMI IDs for the `kali`, `ubuntu`, `windows`, and `dc` roles. |
| `locks/deploy.lock` | Per-deployment lock. |

## Systems security engineering

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Deploy role | A GitHub job or an unnamed principal deploys | Trust admits only named operator ARNs; users need MFA | `deploy-trust.tftest.hcl` |
| Platform secrets | A leaked value stays valid | Rotation on every secret with overlap | Terraform contract tests and Lambda unit tests |
| Secret copies | A copy keeps a stale or unrotated value | One canonical secret per value | EKS security test |
| Release images | A tampered image reaches the cluster | Exact-digest copy, provenance check, scan gate | GCP gate modules and their tests |
| Deployment inputs | A per-tenant value lands in the repository | Bundle in the deployment config bucket | Roots have no committed tfvars or backends |
| Range credentials | A leaked guest credential stays valid for the range lifetime | Scheduled staged rotation over the pinned channel | `test_raes_ec2_rotation.py`, `test_range_credentials.py` |
| Rotation operation | A rotation runs without authority or after custody changes | Maintenance authority from the range admission, rechecked at dispatch | `test_range_credentials.py` |

Residual risks:

- The Guacamole JSON-auth key has no dual-key support. A pod that starts after
  a rotation and before the next refresh can disagree with its peer.
- A rotation interrupted after a guest change and before promotion leaves one
  credential that does not match the guest. The next pass converges it.
- Rotation changes scenario account passwords during a long exercise.
- A static scan does not prove a live install. Issue #2572 is the live test
  model.

## Data flow

```mermaid
flowchart LR
  op[Operator] -->|assume role, MFA| role[Deploy role]
  op -->|publish| bundle[(Deployment config bucket)]
  rel[(Release registry)] -->|copy by digest| ecr[(Deployment ECR)]
  role -->|read| bundle
  role -->|apply| tf[Core, range, portal, EKS roots]
  role -->|Helm release| eks[EKS cluster]
  sm[(Secrets Manager)] -->|rotate| lambda[Rotation Lambdas]
  eks -->|read at start| sm
  refresh[Credential refresh CronJob] -->|copy and restart| eks
  launcher[Launcher loop] -->|range-credentials rotate| prov[Provisioner Job]
  prov -->|stage and promote| sm
  prov -->|pinned SSH| guests[Range guests]
```

Trust boundaries: the operator workstation, the AWS account, the EKS cluster,
and the release registry.

## Document review

This document uses ASD-STE100 Simplified Technical English. Each sentence states
one fact. Descriptions stay within 25 words. The document describes the system
and its decisions.
