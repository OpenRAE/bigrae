# Bootstrap Scripts

Command reference for contributor bootstrap and release-driven GCP and AWS operations.
For GCP operator installation, use [Install on Google Cloud](../../docs/getting-started/install-gcp.md).
The AWS commands follow [ADR-073](../../docs/adr/073-github-less-aws-deployment.md).

Run checkout commands from the repository root with the bootstrap dependency project:

```bash
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py <command>
```

Examples below abbreviate that prefix as `./scripts/bootstrap/deploy.py`.
The release deployer image supplies its own dependencies and entrypoint.
Confirm cloud/repository authority, billing, state selection, and private input handling before mutation.

## Features

**AWS (ADR-073):**

- `aws-foundation` creates the private, versioned, encrypted state and
  deployment config buckets, turns on EBS encryption by default, and applies
  `platform/terraform/global/iam`. The root creates the
  `shifter-<environment>-deploy` role. Only the named operator principals can
  assume it.
- `aws-config` validates a local deployment input bundle and publishes it to
  the deployment config bucket.
- `aws-deploy` installs or updates one deployment from a published release and
  the bundle. `aws-destroy` tears it down after `--confirm <environment>`.
- `account-recovery` finds and optionally removes leftovers of an incomplete
  teardown.

**GCP:**

- `gcp-foundation` applies the foundation: the state bucket, the purpose
  identities, the release-evidence bucket, the foundation bucket keys, and
  optionally the image-build network. Without GitHub, it also creates the
  deployment config bucket.
- `gcp-deploy`, `gcp-release-scan`, `gcp-smoke`, `gcp-destroy`, and `gcp-config`
  stand up, update, scan, smoke-test, and tear down one deployment from a
  published release, and manage its inputs (ADR-070). The control plane uses GKE
  and the shared Helm chart. GCE range cells are the default guest backend.
- `gcp-images` imports the base guest images from an explicit registry.
- `gdc-bootstrap` builds only the legacy GDC VM Runtime substrate. The following
  operations apply only to the `gdc` range backend:

- required GDC/GKE/GCP APIs and IAM bindings
- the custom VPC/subnet/firewall substrate for the eval cluster
- the Compute Engine admin workstation and cluster nodes
- the rendered `bmctl` cluster config and bootstrap bundle
- the hybrid GDC cluster plus VM Runtime enablement
- the inotify hardening needed to keep `macvtap-deviceplugin` stable
- admin workstation helpers for repeatable kubeconfig access
- the `shifter-gcp-dev-gdc-access` Secret Manager bundle consumed by the provisioner for GDC range-plane access

## Non-interactive use

`account-recovery` accepts `--yes` for its routine confirmation prompts. `--yes`
does NOT authorize destructive cleanup: the sweep still requires its own
explicit `--sweep` flag. `--headless` governs only the preflight prerequisite
gate.

The CLI sets `AWS_PAGER=""` for every `aws` call it runs, so the AWS CLI v2
pager never blocks under a non-TTY or PTY.

## Commands

Bootstrap has no default GitHub repository (ADR-069). Commands that act on the
repository read the target from the `gh` default repository of this clone. Set
the default once in each clone with `gh repo set-default <owner>/<repo>`.

Bootstrap reads the repository and owner IDs from the GitHub API and shows the
identity before it writes. When no default is set, the command stops. The
`gcp-foundation` command reads the repository from its inputs file instead.

The
GCP and AWS lifecycle commands and `gcp-images` use no GitHub service.

### GCP lifecycle commands (ADR-070)

The [lifecycle command table](../../docs/technical/handbook/gcp-github-less-deployment.md#lifecycle-commands)
lists each GCP lifecycle command, its use, and the check after it.
Run `deploy.py <command> --help` for every flag. Failure handling is in
`docs/runbooks/rb023-gcp-deployment.md`.

## Fresh AWS Account Order

On a **re-used** account (one that previously ran Shifter and was torn down), run
`account-recovery --env <environment> --region <region> --profile <profile>`
first. See the Account Recovery command below.

1. With administrator credentials in the target account, run
   `aws-foundation --environment <environment> --region <region> --state-bucket <state-bucket> --config-bucket <config-bucket> --operator-principal-arn <arn>`.
   Repeat `--operator-principal-arn` for each operator. An IAM user must sign in
   with MFA.
2. Build the range guest AMIs with the shipped Packer templates under
   `shifter/packer` (see its README). The Kali build requires the target account to accept the
   free AWS Marketplace terms for product code `7lgvy7mt78lgoi4lant0znp5h`.
3. Write the deployment input bundle in a private local directory:

   | File | Content |
   | --- | --- |
   | `bigrae.yaml` | Root installation config with `backend: aws`, `deployment.name`, `settings.region`, and `settings.release_trust`. Secrets appear only as references. |
   | `terraform.tfvars.json` | Values for the core, range, portal, and EKS roots, including `terraform_state_bucket`. |
   | `range-images.json` | AMI IDs for the `kali`, `ubuntu`, `windows`, and `dc` roles. |

4. Run `aws-config --inputs <directory> --store s3://<config-bucket>`.
5. Assume the deploy role, then run `aws-deploy --store s3://<config-bucket>`.
   The command verifies and scans the release images and copies them into ECR
   by digest. It applies each root from a saved plan and rolls out the chart.
6. Publish the DNS records for ACM and SES validation in the authoritative DNS
   zone. ACM records come from `ingress_certificate_dns_records` in the EKS root
   output `bundle_outputs`.
   SES records come from `aws ses get-identity-verification-attributes` and
   `aws ses get-identity-dkim-attributes`. In Cloudflare, keep ACM and DKIM
   CNAMEs DNS-only.
7. Point the public hostname at the EKS ingress target, then verify DNS, ACM,
   and HTTPS health.

The portal VPC supplies private endpoints for the EKS and range services. These
include ECR, S3, CloudWatch Logs, Secrets Manager, SSM, STS/KMS, ECS/EC2/ELB,
SNS, SQS, and DynamoDB.

## Fresh GCP Account Order

GCP standup follows the same order: apply the foundation first, then prepare the
inputs and images, then deploy. Follow
[Install on Google Cloud](../../docs/getting-started/install-gcp.md) and the
[GCP deployment handbook](../../docs/technical/handbook/gcp-github-less-deployment.md),
which also gives the project and Vertex AI model prerequisites.

No secret payload belongs in a foundation inputs file.

For a developer build project (#2668), copy
`gcp-image-builder.example.tfvars.json` to an operator-owned file outside the
repository. It has only the `build` and `validate` contexts. Each context names
the `gcp-image-build` or `gcp-image-validate` Environment, protected
`refs/heads/dev` or `refs/heads/main`, and the `packer-gcp.yml` workflow ref.
Bootstrap rejects any other image context before writes. After the apply, it
writes the two Environments of the GitHub repository with their branch
policies, secrets, and variables. See `docs/architecture/gcp-guest-images.md`.

```bash
./scripts/bootstrap/deploy.py gcp-foundation --inputs /path/to/foundation.tfvars.json --dry-run
./scripts/bootstrap/deploy.py gcp-foundation --inputs /path/to/foundation.tfvars.json --yes
```

Foundation enables required APIs, including Cloud KMS, and creates a private versioned state bucket. It applies independent `cicd-oidc` from a saved plan under operator credentials. After an IAM propagation error,
it makes and checks a new saved plan and applies again. The root creates one
customer-managed key for each foundation bucket.

After the apply, the command
rewrites the live objects of each foundation bucket with its key, except in the
retention-locked evidence bucket. Without GitHub, the root creates no Workload Identity pool
or provider, and it creates the deployment config bucket. The evidence bucket
has an irreversible 90-day retention lock. `enable_image_build_network=true` creates a foundation-owned custom VPC,
private subnet, Cloud NAT, and IAP-only build/validation ingress before any
platform deployment.

It has no peering to runner or runtime networks. For a
developer build project, bootstrap writes its network and subnet outputs to the
image Environments as `GCP_PACKER_NETWORK` and `GCP_PACKER_SUBNETWORK`, and sets
`GCP_PACKER_USE_INTERNAL_IP=true` in the build Environment.
`enable_image_export_storage=true` creates the export storage that the build
workflow uses. Existing foundations keep this network disabled by default; their
state addresses and existing image network remain unchanged.

The image-build network's Terraform resources live in
`platform/terraform/gcp/modules/image-build-network`, instantiated by the
foundation root. Six `moved` blocks keep existing networks in the same
`cicd-oidc` state when upgrading from the former root-level resource addresses. For the Linux management SSH port migration, put reviewed non-secret foundation JSON in the bundle as `foundation-inputs.json`. Run `gcp-deploy --reconcile-foundation-image-network`.
The command uses the existing deploy identity to apply only an
action-allowlisted saved plan; all other foundation resources must remain
no-op. The stage checks the live image-build network and firewall before and
after, retains the existing `cicd-oidc` backend, and is skipped for ordinary
deployments.

Its plan uses
`-refresh=false` so the deploy identity does not need read access to the
foundational Workload Identity pool; the live image-build resources are checked
separately. Do not use this narrowly gated migration stage for general
foundation identity changes.

### Preflight (validate prerequisites, no changes)
```bash
./scripts/bootstrap/deploy.py preflight --cloud aws --env <environment>
./scripts/bootstrap/deploy.py preflight --cloud gcp --env <environment> --store gs://<bucket>
# --headless : non-interactive; fail on any missing required prerequisite, no prompts
```
The shared, fail-safe prerequisite gate (`preflight.py`) checks tools, secrets,
and config and reports every gap before any change. For AWS, it checks the
deploy tools and the deployment name. For GCP, it checks the deploy tools and
validates the deployment input bundle from `--store` or `--inputs`. In the GCP
CI adapter, the first Identity Platform operator credentials are required unless
`SHIFTER_SKIP_OPERATOR_BOOTSTRAP=true` is set (the skip is logged, never silent).

### Account Recovery (fresh-account leftover detect / sweep)
```bash
# Read-only detection (default): report leftovers that would block a fresh apply.
./scripts/bootstrap/deploy.py account-recovery --env dev --region <region> --profile <your-dev-profile>

# Delete the owned leftovers (explicit destructive opt-in).
./scripts/bootstrap/deploy.py account-recovery --env dev --region <region> --profile <your-dev-profile> --sweep

# Preview the sweep without deleting anything.
./scripts/bootstrap/deploy.py account-recovery --env dev --region <region> --profile <your-dev-profile> --sweep --dry-run
```
When an account is re-used after an incomplete prior teardown, orphaned control-plane
residue collides with a fresh `terraform apply` one resource at a time
(`AlreadyExists` / `ResourceAlreadyExistsException`). This is the #1472 leftover set.
`account-recovery` finds it up front instead of collision-by-collision (issue #1639 / #1618).

Detection always runs first and is read-only. It reports state-absent ECR repositories, Network Firewall rule groups, EventBridge schedules, RDS event subscriptions/parameter groups, KMS aliases, and AWS Budgets. It also checks portal SSM parameters under `/shifter/<env>/portal`. Network Firewall deletion is asynchronous, so the sweep waits for completion.

Safety model:
- **Live-tenant refusal.** If a running tenant still occupies the environment (a portal
  ASG carrying instances, or an RDS instance for the env), the tool refuses entirely and
  tells you to `terraform destroy` first. It fails closed: if it cannot confirm the
  account is torn down, it treats the account as live.
- **Name plus ownership.** A resource is a candidate only when its name matches the
  environment naming AND its ownership tags agree (`Project=shifter`,
  `Environment=<env>`). A canonically named resource whose tags disagree is surfaced as
  `blocked` and never deleted; remove those by hand after review.
- **No data-bearing deletes.** Only the residue classes above are ever touched. KMS
  keys, S3 buckets, databases, snapshots, and secret values are never deleted (the tool
  deletes KMS aliases, not keys, and RDS parameter groups, not instances).
- **Explicit destructive opt-in.** Detection never deletes. The sweep needs `--sweep`
  AND a confirmation naming the account; `--yes` satisfies the confirmation but does not
  replace `--sweep`, so a non-TTY run alone never deletes.
- **Fail loud.** If any discovery call errors, detection is incomplete, so the tool
  reports the failure and refuses to sweep rather than certify a partial picture. Deletes
  are idempotent, so a partial or retried run is safe.

RDS DB subnet groups, the ElastiCache subnet group, EC2 key pairs, and security groups still require reviewed manual cleanup. See `docs/dev/aws-teardown-runbook.md`.

### GCP: running Terraform locally needs an ADC quota project

A GCP root that manages Identity Platform (`google_identity_platform_config`)
fails under local Application Default Credentials with a 403 whose `reason` is
`SERVICE_DISABLED`, even when `identitytoolkit.googleapis.com` is enabled:

```
Error when reading or editing IdentityPlatformConfig "projects/<project>/config":
googleapi: Error 403: Your application is authenticating by using local
Application Default Credentials. The identitytoolkit.googleapis.com API
requires a quota project, which is not set by default.
```

The message is misleading: the API is enabled, but user ADC carries no billing
or quota project, and `identitytoolkit` refuses to serve without one. CI does
not hit this because it authenticates through Workload Identity Federation with
a service account, which supplies its own quota project.

Set the quota project on ADC **and** tell the provider to use it. Both are
required: setting the quota project alone does not change provider behavior.

```bash
gcloud auth application-default set-quota-project <gcp-project>

export USER_PROJECT_OVERRIDE=true
export GOOGLE_BILLING_PROJECT=<gcp-project>
terraform plan   # or apply / destroy
```

This applies to any local `terraform plan`, `apply`, or `destroy` against a GCP
environment root, including teardown.

### GCP runners (provision + auto-register self-hosted runners)
```bash
# GCE runner into the target GCP project, over IAP. Uses the operator's default
# gcloud/ADC identity.
./scripts/bootstrap/deploy.py runners --env <environment> --project-id <gcp-project>
# --region / --zone      : GCP region/zone (default us-central1 / us-central1-a)
# --labels               : custom runner label(s) (default: the env name)
# --runner-count N       : override runner_count for this apply
```
Provisions the GCP runner fleet in a dedicated runner VPC and registers each
runner (issue #1546). Registration tokens are minted per runner and never
persisted to Terraform state, instance metadata, a secret store, or logs. The
token is delivered over the `gcloud compute ssh` stdin stream. The path fails
closed unless each runner is online with the expected label. AWS has no runner.

### Bootstrap a Repeatable GDC VM Runtime Cluster

`gdc-bootstrap` builds only the legacy GDC VM Runtime substrate for the `gdc`
range backend. It deploys no control plane; `gcp-deploy` deploys the control
plane for every range backend.

```bash
./scripts/bootstrap/deploy.py gdc-bootstrap \
  --project-id example-gcp-project --cluster-id cluster1 \
  --docker-package-version "$DOCKER_PACKAGE_VERSION" \
  --kubectl-version "$KUBECTL_VERSION" --kubectl-sha256 "$KUBECTL_SHA256" \
  --bmctl-sha256 "$BMCTL_SHA256"
```

Supply the four tool pins from an approved inventory before bootstrap.
The Docker version identifies an exact `docker.io` package from the host's signed Ubuntu repository.
The kubectl version must include its `v` prefix and exact major, minor, and patch numbers.
Both SHA-256 values must contain 64 lowercase hexadecimal characters.

Obtain them through the approved artifact review, independently of the bootstrap download.
Missing or invalid pins fail before infrastructure mutation.
The workstation checks kubectl and bmctl bytes before installation; staging also checks bmctl before upload.
The command does not execute a remote convenience script or select a moving `stable.txt` release.

This follows the official Google Distributed Cloud on Compute Engine evaluation path, but bakes in the
repo-specific fixes from the live spike:
- custom VPC/subnet instead of relying on `default`
- `multipleNetworkInterfaces: true` in the cluster config
- a deterministic `vxlan0` underlay for later shared-L2 scenario networks
- the persistent inotify sysctl fix before VM Runtime workloads are enabled

## Options

Run `deploy.py <command> --help` for the options of each command. Shared
options:

- `--dry-run`: show what would happen without making changes
- `--profile` (AWS commands): AWS CLI profile name
- `--cloud` (preflight): `aws` or `gcp`
- `--store` / `--inputs`: the deployment input bundle
- `--headless` (preflight): non-interactive; fail on missing prerequisites without prompting (auto-detected off a TTY)
- `--yes` (account-recovery): assume "yes" for routine confirmation prompts. Does not authorize the destructive sweep
- `--sweep` (account-recovery): delete the owned leftovers found by detection
- `--project-id` (GCP runners and GDC): GCP project ID, defaults to `PANW_GCP_DEV` or repo-root `.env`
- `--cluster-id` (GDC only): Cluster name / asset prefix, defaults to `cluster1`
- `--google-account-email` (GDC only): Optional Google identity to grant cluster-admin in cluster YAML

## Help

```bash
./scripts/bootstrap/deploy.py --help
./scripts/bootstrap/deploy.py aws-foundation --help
./scripts/bootstrap/deploy.py aws-config --help
./scripts/bootstrap/deploy.py aws-deploy --help
./scripts/bootstrap/deploy.py aws-destroy --help
./scripts/bootstrap/deploy.py preflight --help
./scripts/bootstrap/deploy.py account-recovery --help
./scripts/bootstrap/deploy.py runners --help
./scripts/bootstrap/deploy.py gdc-bootstrap --help
./scripts/bootstrap/deploy.py gcp-foundation --help
./scripts/bootstrap/deploy.py gcp-images --help
./scripts/bootstrap/deploy.py gcp-deploy --help
./scripts/bootstrap/deploy.py gcp-destroy --help
./scripts/bootstrap/deploy.py gcp-config --help
```

`gcp-deploy`, `gcp-destroy`, `gcp-install`, and the `onprem-*` commands verify the checkout before they import repository modules.
They stop when the checkout has local changes or untracked files, or when `PYTHONPATH` is set.
This verification also applies to `--help`.

## Shared deployment configuration and retained callers

GCP platform Terraform runs from `platform/terraform/gcp/environments/platform`.
`gcp-deploy` passes the bundle's Terraform values and its generated var files explicitly.
Each run uses a private `TF_DATA_DIR` and the existing `shifter/<environment>/platform-core` state prefix.

AWS roots run from `platform/terraform/environments/aws/{core,range,portal,eks}`.
`aws-deploy` writes each root's backend config and var file from the bundle.
Each root uses the state key `<environment>/<root>/terraform.tfstate`.
See `docs/dev/deployment-configuration.md` for state selection and archived cleanup procedures.
