# Developer environment setup

This page prepares a development environment and deploys it from a published
release. Neither cloud needs GitHub access to deploy.

- AWS: [Deploy BigRAE on AWS](../../dev/aws-deployment.md) (ADR-073).
- GCP: [Install on Google Cloud](../../getting-started/install-gcp.md) (ADR-070).

The GCP CI adapter is retained, but no GitHub workflow selects a deployment.

## Before You Start

Work through this checklist before running any command below. A fresh tenant
standup fails partway if an item is missing, so confirm all of them first.

### Local tooling

- Python 3.12+
- `uv`
- Terraform 1.7+
- GitHub CLI (`gh`) authenticated
- Docker
- **AWS**: AWS CLI v2 with credentials for a named operator principal, plus
  `kubectl`, `helm`, `oras`, and `trivy`
- **GCP**: `gcloud` CLI authenticated with appropriate project. A GCP deployment
  without GitHub runs the commands from the release's deployer image, which holds
  the other tools. Docker, `oras`, and `cosign` get and verify that image. See
  the [GitHub-less GCP deployment guide](../handbook/gcp-github-less-deployment.md).

### Accounts and access

- A cloud account (AWS or GCP) with billing enabled and permissions to create
  IAM, networking, compute, database, and storage resources.
- A domain you control, plus access to its DNS provider. It is required for
  certificate validation (ACM on AWS, managed TLS on GCP) and to point the
  hostname at the load balancer.

### Must already exist before deploy (AWS)

- **The foundation is applied** with `deploy.py aws-foundation`. It creates the
  state and config buckets and the deploy role.
- **The range AMIs are built** and their IDs are in the bundle's
  `range-images.json`.
- **The deployment input bundle is published** with `deploy.py aws-config`.

[Deploy BigRAE on AWS](../../dev/aws-deployment.md) gives each step.

### Must already exist before deploy (GCP)

A release-driven GCP installation needs only the
[installation prerequisites](../../getting-started/install-gcp.md#before-you-start).
The retained GCP CI adapter prerequisites are in
[Retained GCP CI deploy adapter](../../dev/gcp-ci-adapter.md).

### Configuration values

- An AWS deployment keeps its values in its deployment input bundle. The
  [AWS guide](../../dev/aws-deployment.md#3-write-the-deployment-input-bundle)
  lists them.
- The retained GCP CI adapter's secrets and variables are in
  [`deploy-secrets.md`](../../dev/deploy-secrets.md).

## Root Installation Config

Scaffold, edit, then validate `bigrae.yaml` before deployment. `init` copies the
checked example for your backend to `./bigrae.yaml` (local-only: it writes no
secrets and calls no cloud API):

```bash
# Scaffold ./bigrae.yaml (run `init` with no --backend to list the available backends).
uv run --project shifter/installation bigrae-config init --backend aws

# Edit bigrae.yaml for your deployment, then validate its shape.
uv run --project shifter/installation bigrae-config validate bigrae.yaml
```

Use `--backend gcp` for GCP. See [Installation Config](installation-config.md) for the
field reference.

## Doctor

Once `bigrae.yaml` is filled in, run `doctor` to validate the *selected backend* (in addition to the config shape) before applying infrastructure. It runs the checks the backend
bundle declares (required tools on PATH, secret references, generated outputs, owned
repository paths, and the bundle's credential-free validation checks) and labels each
check as local-only, cloud-read-only, or deployment-mutating. It is non-mutating by default and reports the selected backend/profile. Its output identifies failed readiness checks directly.

```bash
# Local-only checks (default): config, tools, secret references, non-mutating validation.
uv run --project shifter/installation bigrae-config doctor bigrae.yaml

# Additionally run read-only health probes of the deployment endpoint (post-deploy).
uv run --project shifter/installation bigrae-config doctor bigrae.yaml --checks cloud
```

`doctor` exits `1` when any blocking check fails. It is a pre-mutation readiness signal;
the deploy preflight below, Terraform, and runtime health gates remain authoritative for
their own layers.

## Preflight

The deploy preflight is the shared, fail-safe check that every prerequisite is in
place before any change is made. Local and CI entrypoints reuse the prerequisite checks. Missing secrets, tools, or configuration produce one report before Terraform apply.

Run it on demand before deploying:

```bash
# Validate the AWS deploy tools and the deployment name
./scripts/bootstrap/deploy.py preflight --cloud aws --env <environment>

# Validate a GCP deployment input bundle (or pass --inputs <dir>)
./scripts/bootstrap/deploy.py preflight --cloud gcp --env <environment> --store gs://<deployment-config-bucket>
```

The preflight is interactive by default: it prints the results and asks you to
confirm the manual prerequisites it cannot verify (cloud authentication, DNS
access). Pass `--headless` (or run without a TTY, as CI does) to skip the prompts
and fail on any missing required prerequisite instead.

In CI, the first Identity Platform operator credentials
(`GCP_BOOTSTRAP_ADMIN_EMAIL` / `GCP_BOOTSTRAP_ADMIN_PASSWORD`) are required. To
deliberately skip operator creation, set the `SHIFTER_SKIP_OPERATOR_BOOTSTRAP`
repository variable to `true`; the skip is logged, never silent. A GCP
deployment without GitHub declares the operator in
`settings.operator_bootstrap`; set `enabled: false` to skip it.

## Environments and Terraform Layout

GCP uses one execution root, `platform/terraform/gcp/environments/platform/`.
Deployment input bundles supply GCP values; no tenant values directories remain in this tree.
AWS uses four parameterized roots under `platform/terraform/environments/aws/`.
`deploy.py aws-deploy` supplies their values from the deployment input bundle.

### Terraform directories

```text
platform/terraform/
  environments/aws/core/          AWS Core stack (ECR, budget)
  environments/aws/range/         AWS Range stack
  environments/aws/portal/        AWS services and data plane
  environments/aws/eks/           AWS Kubernetes control plane
  gcp/environments/platform/      Shared GCP execution root
  global/iam/                     AWS foundation (deploy role)
  modules/                        Reusable AWS modules
  gcp/global/                     Independent GCP foundation and runner roots
  gcp/modules/                    Reusable GCP modules
```

### Deployment selection

No GitHub workflow deploys a deployment. Pushes and pull requests run
validation only. Each deployment installs from a release with its own command.
See [CI/CD](../platform_infrastructure/cicd.md) for the trigger matrix.

### Adding a GCP environment

A GCP deployment without GitHub needs no change to this repository. Apply its
foundation, publish its deployment input bundle, and deploy a release
([GitHub-less GCP deployment guide](../handbook/gcp-github-less-deployment.md)).

A future GCP CI deployment needs reviewed repository changes. See
[Retained GCP CI deploy adapter](../../dev/gcp-ci-adapter.md).

## AWS Deployment

AWS platform workloads run on EKS through the shared Helm chart. Terraform owns
cloud infrastructure. Helm owns namespaced platform workloads. One command
installs and updates a deployment:

```bash
./scripts/bootstrap/deploy.py aws-deploy --store s3://<config-bucket> --profile <deploy-profile>
```

[Deploy BigRAE on AWS](../../dev/aws-deployment.md) covers the foundation, the
bundle, the deploy, and the teardown. Follow the
[AWS EKS bundle](../platform_infrastructure/aws-eks-bundle.md) and
[EKS operations](../../ops/portal-eks-operations.md) for workload identities,
ingress, and deployment checks.

### AWS environment operations

| Doc | Read this when |
|---|---|
| [Deploy BigRAE on AWS](../../dev/aws-deployment.md) | You stand up, update, or tear down an AWS deployment. |
| [Portal on EKS operations](../../ops/portal-eks-operations.md) | You monitor, scale, deploy, troubleshoot, or roll back the portal on EKS. |
| [AWS native identity](../../ops/aws-native-identity.md) | You enable the AWS policy service, admit an AWS service principal, open operator access, or rotate the datastore. |
| [Secrets rotation](../../dev/secrets-rotation-runbook.md) | You force, check, or recover a secret or range credential rotation. |
| [Service Discovery ForceNew](../../dev/service-discovery-forcenew.md) | You hit a Service Discovery replacement. |
| [Disaster recovery](../../ops/disaster-recovery.md) | You recover the AWS portal stack after a failure. |
| [AWS environment teardown](../../dev/aws-teardown-runbook.md) | You tear down an AWS environment. |

## Existing Environment Setup

To inspect an existing AWS deployment without changes, run
`deploy.py aws-deploy --store s3://<config-bucket> --dry-run`. It plans each
root against the deployment state and applies nothing.

A no-change plan shows agreement within the provider reads and inputs that Terraform checked.
It does not prove application readiness, range containment, or recovery.

## Common Issues

Use the [runbook operating contract](../../runbooks/index.md#shared-operating-contract) for recovery authority and evidence handling.
A state lock can belong to an active process.
Confirm its owner has stopped before unlocking.
Preserve state and private inputs before changing local metadata.

### State Lock Error

Someone else is running Terraform, or a previous run crashed:

```bash
# Check who has the lock, then force unlock if needed
terraform force-unlock <LOCK_ID>
```

### Provider Cache Issues

```bash
rm -rf .terraform
terraform init
```

### ACM Validation Timeout

If Terraform times out waiting for ACM:

```bash
# 1. Get the validation records again (EKS root output)
terraform output -json bundle_outputs

# 2. Check if DNS is propagated (replace with your actual record name)
dig CNAME _abc123.shifter.yourdomain.com

# 3. If DNS is correct, rerun the reviewed apply
terraform apply
```

Common issues:
- **Trailing dot**: Some DNS providers need the trailing `.` removed from the value
- **Wrong record type**: Must be CNAME, not TXT
- **Propagation delay**: Wait 5-10 minutes after adding records

### Container Pull Failures

Check ECR repo exists and has images:

```bash
aws ecr describe-images --repository-name shifter-<environment>-portal
```

If empty, run `aws-deploy` again; it copies the release images into ECR.

## GCP Deployment

GCP provisions with Terraform (`platform/terraform/gcp/`, rooted at
`environments/platform`, whose main module is `modules/platform-core/`). The
Helm chart `platform/charts/shifter/` is the only Kubernetes renderer. The
`deploy.py gcp-deploy` command runs the first install and every update
(ADR-070).

| Task | Page |
| --- | --- |
| Install, update, or remove a deployment from a release | [Install on Google Cloud](../../getting-started/install-gcp.md) |
| Commands, inputs, deploy stages, and retained resources | [GCP deployment handbook](../handbook/gcp-github-less-deployment.md) |
| Failures | [RB023](../../runbooks/rb023-gcp-deployment.md) |
| Releases, checkout deploys, and test deploys | [Contributor GCP releases and test deploys](../../dev/gcp-contributor-deploy.md) |
| The retained GitHub CI adapter (`_gcp-dev.yml`) | [Retained GCP CI deploy adapter](../../dev/gcp-ci-adapter.md) |
| Participant OpenVPN access | [Participant OpenVPN access](../../dev/gcp-range-cell-deploy.md#participant-openvpn-access) |
