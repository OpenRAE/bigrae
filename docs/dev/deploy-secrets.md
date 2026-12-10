# Deploy secrets and repository variables

Part of the BigRAE deploy and operations docs; start at the [documentation home](../index.md).

This file lists the GitHub secrets and variables of the retained workflows:
the GCP CI adapter, the GCP guest image builds, and the quality gate. No
GitHub workflow deploys AWS. An AWS deployment keeps its values in its
deployment input bundle and in Secrets Manager; see
[Deploy BigRAE on AWS](aws-deployment.md) (ADR-073).

A GCP deployment without GitHub keeps its values in its deployment config
bucket and in Secret Manager. See
[GCP deployment inputs without GitHub](#gcp-deployment-inputs-without-github)
and the [GitHub-less GCP deployment guide](../technical/handbook/gcp-github-less-deployment.md).
The retained GCP CI adapter keeps its values in GitHub. Its CI adapter renders
them into the same deployment input bundle, and the jobs run the same deploy
commands. See [Retained GCP CI deploy adapter](gcp-ci-adapter.md).

Set values under **Settings → Secrets and variables → Actions**, separated by:

- **Secrets**: sensitive values.
- **Variables**: non-sensitive parameters.

The shared deploy preflight (`scripts/bootstrap/preflight.py`) checks the
retained GCP CI values before any Terraform apply. Validate a deployment at any
time without making changes:

```bash
./scripts/bootstrap/deploy.py preflight --cloud aws --env <environment>
./scripts/bootstrap/deploy.py preflight --cloud gcp --env <environment> --store gs://<deployment-config-bucket>
```

For GCP, the local preflight checks the tools and validates the deployment
input bundle. The CI preflight checks the GitHub values. The retained CI preflight requires first-operator credentials unless its explicit skip setting is enabled. The skip is logged. Release-driven deployment uses `settings.operator_bootstrap` instead.

## Repository-wide secrets

| Secret | Populated by | Notes |
|---|---|---|
| `SONAR_TOKEN` | manual | SonarCloud analysis token for the PR quality gate. The project key and organization come from repository variables: see [SonarCloud project identity](#sonarcloud-project-identity). |
| `PLATFORM_BOOTSTRAP_STAFF_EMAILS` | manual | Comma-separated emails elevated to Django `is_staff` on first sign-in, for the retained GCP CI adapter. |
| `PLATFORM_BOOTSTRAP_SUPERUSER_EMAILS` | manual | Comma-separated emails elevated to `is_superuser`, for the retained GCP CI adapter. |

## SonarCloud project identity

Two repository **variables**, not secrets, identify the SonarCloud project
(ADR-003-R7). They are repository-wide and set once:

| Variable | Value | Notes |
|---|---|---|
| `SONAR_PROJECT_KEY` | `Brad-Edwards_shifter` | Carries the project's entire measure history and new-code baseline. The spelling and case must not change. A different key starts an empty project and loses the baseline. |
| `SONAR_ORGANIZATION` | `brad-edwards` | SonarCloud organization owning the project. |

The `SonarQube Cloud scan` step in `.github/workflows/_quality.yml` passes both to
the scanner; the values are public, so they are safe on the command line while
`SONAR_TOKEN` stays in the step's `env:`. Everything else the scan needs (sources,
exclusions, suppressions, coverage report paths) is shared analysis configuration
and stays committed in `sonar-project.properties`.

The scan is gated on immutable `github.repository_id` and `github.repository_owner_id` from `docs/adr/repository-identity.json`.
It is not gated on scanner-variable presence. A missing or renamed variable therefore fails the scanner and the job,
rather than skipping the scan and quietly removing the SonarCloud quality gate
from `PR Gate`.

Two cases skip the scan on purpose:

- **Runs outside the recorded upstream repository identity.** SonarCloud is this project's tooling
  choice, not a dependency imposed on anyone who cloned the repository and ran
  the workflow as-is. Their runs skip it; to analyse their own fork they set
  these two variables plus a `SONAR_TOKEN` of their own.
- **Fork-origin pull requests.** They execute in the base repository's context,
  so the identity test passes, but GitHub withholds secrets from them. Scanning
  would fail on an empty `SONAR_TOKEN` and give an outside contributor a red
  check they cannot fix. Their code is analysed on the `dev` run after merge, so
  nothing reaches a release unanalysed.

## GCP deployment inputs without GitHub

A GCP deployment without GitHub needs no GitHub secret, variable, or
Environment (ADR-070). Each input has one home outside GitHub: the deployment
input bundle in the deployment config bucket, and Secret Manager. See
[Author and publish the deployment input bundle](../technical/handbook/gcp-github-less-deployment.md#author-and-publish-the-deployment-input-bundle),
[Create the initial secrets](../technical/handbook/gcp-github-less-deployment.md#create-the-initial-secrets),
and the [installation config reference](../technical/dev/installation-config.md).

## GCP (gcp-dev)

The retained GCP CI adapter inputs are in
[Retained GCP CI deploy adapter](gcp-ci-adapter.md).

## GitHub Actions WIF trust (ADR-004-R23)

This procedure applies to a foundation with GitHub federation, which after #2668
is a developer build project. A deployment without GitHub sets an empty
`purpose_contexts`, so the module creates no Workload Identity pool or provider.
Its operators impersonate the purpose identities instead (see the
[GitHub-less GCP deployment guide](../technical/handbook/gcp-github-less-deployment.md#prerequisites-and-roles)).

The `cicd-oidc-identity` module federates GitHub Actions into GCP with an
**exact-subject** trust. The provider `attribute_condition` admits only this
repository and its immutable IDs, an exact protected `assertion.ref`, the exact
workflow, and an allow-listed `assertion.sub`. Each purpose identity is bound only
to its pairwise-disjoint purpose subjects, never to a repository-wide
`principalSet`.

1. **Verify the OIDC subject format first.** Run
   `REPO="$(gh repo set-default --view)"`. Then
   `gh api "repos/$REPO/actions/oidc/customization/sub"` must return
   `use_default: true`, `use_immutable_subject: true`. The `sub_claim_prefix`
   must be `repo:<owner>@<owner_id>/<repo>@<repository_id>` with the observed
   owner and repository IDs. The inputs default to
   `github_subject_format = "immutable"`. A repository that still uses the old
   subject shape must select `github_subject_format = "default"`. Do not change
   GitHub customization or admit both formats to fit a stale policy.
2. **Run the foundation bootstrap.** `deploy.py gcp-foundation` checks project and repository identities, then compares the saved plan with the authorized input trust. Any difference stops before apply. For build
   contexts it then writes the `gcp-image-build` and `gcp-image-validate`
   Environments with their protected branches, secrets, and variables.
3. **Read back.** Confirm the exact `attributeCondition` with `gcloud iam
   workload-identity-pools providers describe`, and confirm with each identity's
   `get-iam-policy` that it holds only its purpose subject. Run one protected
   build and confirm that a feature ref fails before cloud authentication.

The `check-tf-gcp-wif-trust` guard reconciles provider subjects with the purpose map and inventories callers. It rejects overlapping subjects, broad validate/deploy/destroy image/evidence grants, and project-wide release-scan grants. Deploy/destroy use network and security administration roles for compute.

Their storage roles are conditioned on deterministic platform assets, audit-log, and GDC-image buckets. They do not receive project-wide Storage Admin. The state bucket is
included automatically.

Pass each non-empty `raes_package_bucket_name` or `ctf_content_bucket_name` to foundation input `platform_external_bucket_names`. Foundation grants IAM administration on those exact buckets. Platform-core can then maintain their workload bindings.

## GCP guest image builds (developer build project)

A developer builds, validates, and publishes the guest images in a build project
that they supply (#2668, ADR-070 decision 8). `deploy.py gcp-foundation` with the
build-only inputs (`scripts/bootstrap/gcp-image-builder.example.tfvars.json`)
creates the project resources and writes the two Environments of the developer
repository. Do not set these values by hand unless the bootstrap can not reach
GitHub.

Consumed by `.github/workflows/packer-gcp.yml` (build and publish) and
`.github/workflows/packer-gcp-validate.yml` (validation, called by the build).
The jobs run on `ubuntu-latest` with Workload Identity Federation and no
long-lived service-account key. Variables reach Packer as `PKR_VAR_*`
environment values, never `-var` CLI flags.

| Name | Type | Environment | Purpose |
|------|------|-------------|---------|
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | secret | `gcp-image-build`, `gcp-image-validate` | Foundation output `workload_identity_provider`. |
| `GCP_PROJECT_ID` | secret | `gcp-image-build`, `gcp-image-validate` | The build project. |
| `GCP_PACKER_BUILD_SERVICE_ACCOUNT` | secret | `gcp-image-build` | WIF caller and the only identity of the Packer VM, the Cloud Build export, and the export worker. It alone creates the immutable `packer-builds/<numeric-image-id>/build-evidence.json` records. |
| `GCP_PACKER_VALIDATE_SERVICE_ACCOUNT` | secret | `gcp-image-validate` | WIF caller for the no-SA validation VM, the credentialless SBOM scanner, the read-only candidate disk, and the evidence labels. It reads only build records and creates only validation records. |
| `GCP_REGION` | variable | both | Build region. Default `us-central1`. |
| `GCP_PACKER_NETWORK` | variable | both | Foundation output `image_build_network_name`. |
| `GCP_PACKER_NETWORK_ID` | variable | both | Server-assigned VPC ID. Foundation publishes it after verifying the network, subnet, and external IPv4 policy. |
| `GCP_PACKER_SUBNETWORK` | variable | both | Foundation output `image_build_subnetwork_name`. |
| `GCP_PACKER_USE_INTERNAL_IP` | variable | `gcp-image-build` | `true`: builds have no external IP and reach the builder over IAP. |
| `GCP_GCE_BASE_IMAGE_BUCKET` | variable | `gcp-image-build` | Foundation output `image_export_bucket_name`: the staging bucket of the disk export. |
| `GCP_PACKER_ZONE` | variable | optional | Build zone. Default `${GCP_REGION}-a`. |
| `GCP_PACKER_MACHINE_TYPE` | variable | optional | Builder machine type. Default `e2-standard-2`. |
| `GCP_VALIDATE_MACHINE_TYPE` | variable | optional | Validation VM machine type. Default `e2-standard-4`. |

### Private export qualification

The image foundation apply creates the network and export bucket before it
publishes the protected Environment bindings. To qualify the export worker,
export a disposable image from the build project to a new object under
`qualification/` in that bucket. Use the foundation network, subnet, and
region. Pass the foundation build service account to both
`--cloudbuild-service-account` and `--compute-service-account`.

Set `image_export_qualification_build_id` to the Cloud Build ID in the
foundation input JSON. If the build location differs from the VPC region,
set `image_export_qualification_location` to the location in the build
record, which can be `global`.

Foundation checks the build identity and arguments. It reads the exporter
log for the retry without external IPv4 and checks that Cloud Storage
contains the disk archive. Keep the qualification archive and build log
available for foundation readback.

Foundation publishes `GCP_PACKER_EXPORT_QUALIFICATION` in the build
Environment. The export job compares its current placement, builder,
bucket, and effective IP policy against this binding. Repeat qualification
when those settings change.
[Google Cloud image export command](https://docs.cloud.google.com/sdk/gcloud/reference/compute/images/export)


The publish job exports and pushes an image only after the validation job of the
same run passes for the exact numeric image ID. For Windows-family builds, the
workflow generates a throwaway `winrm_bootstrap_password` for each run, and the
pre-promoted `dc-prebaked` build also generates a DSRM password
(`PKR_VAR_dc_dsrm_password`). Nothing is committed.

Validation reads the immutable build record for the exact numeric image ID. It checks repository, protected ref, source revision, name, ID, family, image type, and Environment. Any mismatch is rejected.

A separate credentialless Ubuntu scanner collects the SBOM from a candidate-derived disk. The disk is attached read-only and mounted `ro,nosuid,nodev,noexec`. The candidate cannot run the scanner or write its output.

Raw validation evidence and the SBOM stay in the private evidence
bucket; only a redacted verdict is uploaded.

### Release-evidence bucket

The foundational identity root also creates `<project>-release-evidence` with
public access prevention, uniform access, versioning, and an intentionally
locked 90-day retention policy. Locking is irreversible; confirm the project
and retention period in the reviewed Terraform plan before applying. Objects
age out after 365 days.

IAM conditions separate evidence by prefix. Build creates `packer-builds/` source bindings. Validation reads those bindings and creates `packer-validation/` evidence.

Release scan writes `release-scans/`; deployment writes `deployments/`. The
scan and deployment verdicts
(`verdict.json`, with an opaque locator and the evidence digest) are stored next
to their raw evidence; CI uploads no deploy verdict artifact. The image
validation verdict stays a redacted Actions artifact.

## GCP range (`gcp-dev`)

The range egress allowlist and the GCE range-cell settings, with their CI
variable names, are in the
[GCP GCE range-cell deploy runbook](gcp-range-cell-deploy.md#range-egress-allowlist).
The CI adapter inputs are in [Retained GCP CI deploy adapter](gcp-ci-adapter.md).

## Local development

An AWS root takes its values from the deployment input bundle. Plan an AWS
deployment without changes with `deploy.py aws-deploy --dry-run`; see
[Deploy BigRAE on AWS](aws-deployment.md). For event-sized EKS capacity, set
the node bounds in the bundle and the replicas and resources in the selected
chart values; see
[EKS scaling operations](../ops/portal-eks-operations.md#3-scaling-operations).

For local `terraform plan` against your own GCP project:

```sh
# GCP: keep the values in an operator-owned directory outside the repository
values_dir="<operator values directory>"
cat > "$values_dir/local.auto.tfvars" <<EOF
project_id                    = "your-gcp-project-id"
dynamic_secret_project_id     = "your-gcp-range-secret-project-id"
environment                   = "<deployment>"
region                        = "us-central1"
artifact_registry_location    = "us-central1"
public_hostname               = "shifter.your-domain.example"
enable_managed_tls            = true
identity_allowed_email_domain = "your-domain.example"
gke_subnet_cidr               = "10.40.0.0/20"
gke_pods_cidr                 = "10.44.0.0/16"
gke_services_cidr             = "10.45.0.0/20"
gke_master_ipv4_cidr          = "172.16.0.0/28"
gke_master_authorized_cidrs   = []
range_network_cidr            = "10.50.0.0/16"
EOF

export TF_DATA_DIR="$values_dir/.terraform"
root=platform/terraform/gcp/environments/platform
terraform -chdir="$root" init -reconfigure \
  -backend-config="bucket=<existing-state-bucket>" \
  -backend-config="prefix=shifter/<deployment>/platform-core"
terraform -chdir="$root" plan -var-file="$values_dir/local.auto.tfvars"
```

The other platform variables have defaults in
`platform/terraform/gcp/environments/platform/variables.tf`. Never commit a
`local.auto.tfvars`. A full GCP deploy uses
`gcp-deploy` instead (see the
[GitHub-less GCP deployment guide](../technical/handbook/gcp-github-less-deployment.md)); it writes
its var files and its `TF_DATA_DIR` into a private temporary directory.
