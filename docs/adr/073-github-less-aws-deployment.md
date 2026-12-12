# ADR-073: AWS deployments run from published releases without GitHub

## Status

Accepted 2026-11-30. Confirmed 2026-12-11 by
[#2672](https://github.com/OpenRAE/bigrae/issues/2672): neither AWS nor GCP
retains a GitHub Actions deploy-to-tenant path. Issue
[#2573](https://github.com/Brad-Edwards/bigrae/issues/2573) records the work.

It lands with #2563, #3032, #3033, and #3034. Retires ADR-004-R20, ADR-004-R22,
ADR-004-R26, and ADR-011-R7. Amends ADR-003-R2, ADR-003-R5, ADR-004-R15,
ADR-004-R18, ADR-004-R23, and ADR-006-R1. The
[design](https://github.com/Brad-Edwards/bigrae/blob/dev/docs/architecture/github-less-aws-deployment-design-2573.md)
records the architecture, the data flows, and the security controls.

## Context

Before #2573, each AWS deployment depended on this repository and on GitHub:

- Committed `platform/terraform/environments/dev` and `prod` roots held the
  deployment names, regions, backends, and tfvars.
- The foundation root trusted GitHub OIDC subjects.
- `deploy.yml` and its reusable AWS workflows deployed from a self-hosted
  runner that `platform/terraform/global/github-runner` created.
- Each deploy built the control-plane images. `packer.yml` built the guest AMIs.
- `aws-env-destroy.yml` tore a deployment down.
- Six Secrets Manager secrets had no rotation under a repository-wide Checkov
  skip. The provisioner's per-range credentials had no rotation.

[ADR-070](070-github-less-gcp-deployment.md) removed the same dependencies for
GCP.

## Decision

1. **Parameterized roots.** `platform/terraform/environments/aws/{core,range,portal,eks}`
   replace the committed environment roots. Each root takes `environment` and
   `aws_region`. Each root has a partial S3 backend with the key
   `<environment>/<root>/terraform.tfstate`. No tfvars or backend values are
   committed.
2. **Operator-only foundation.** `deploy.py aws-foundation` creates the state
   and config buckets and applies `platform/terraform/global/iam`. The root
   creates `shifter-<environment>-deploy`. Only the exact ARNs in
   `operator_principal_arns` can assume it. An IAM user needs MFA and a source
   identity equal to its user name. The role has no GitHub trust.
3. **One deploy command.** `deploy.py aws-deploy` installs and updates a
   deployment from a published release and a deployment input bundle. It
   verifies the release provenance through `settings.release_trust`. It scans
   each exact image digest and copies each image into the deployment's ECR by
   digest. It plans each root to a saved plan, applies that exact plan, and
   rolls out the Helm chart. `deploy.py aws-destroy` tears the deployment down after the
   operator confirms the deployment name.
4. **Inputs outside the repository.** A deployment keeps `bigrae.yaml`,
   `terraform.tfvars.json`, and `range-images.json` in its S3 deployment config
   bucket. `deploy.py aws-config` validates and publishes them. Secret values
   stay in Secrets Manager. A per-deployment lock object serializes deploys.
5. **Rotation on every product secret.** Each Secrets Manager secret that the
   product Terraform creates has a rotation resource. RDS manages its master
   password. Each value has one canonical secret. The `CKV2_AWS_57` skip is
   removed. A daily CronJob refreshes the Kubernetes copies and restarts the
   consumers that read secrets at start.
6. **Range credential rotation.** The launcher loop queues a
   `range-credentials rotate` operation for each ready native EC2 range whose
   credentials are 30 days old. The operation records a maintenance authority
   derived from the range's current admission. The provisioner stages each new
   value, applies it on the guest over the pinned management channel, and then
   promotes it. Guest SSH host keys do not rotate.
7. **Removed GitHub paths.** The AWS deploy workflows and the AWS teardown
   workflow are removed. The AWS runner, its network module, the AWS Packer
   workflows, and the IAM drift workflow are also removed.
   This retirement includes cross-account AMI promotion through GitHub Actions.
   [#3047](https://github.com/OpenRAE/bigrae/issues/3047) removes the
   `build_ami` and `promote_ami` MCP ops tools and the `promote_ami` approval rule.
   Operator AMI inputs, runtime SSM pointers, and GCE image builds stay.
   The [promotion retirement boundary](../architecture/aws-ami-promotion-retirement-3047.md)
   records the shared dependencies and startup constraints.

## Consequences

- A new AWS deployment needs no repository change.
- An operator must have AWS credentials for a named principal. CI cannot
  deploy AWS.
- An operator builds the range AMIs and records their IDs in the bundle.
- A rotation interrupted after a guest change and before promotion leaves one
  credential that does not match the guest until the next pass.
- GCP range credentials do not rotate.
