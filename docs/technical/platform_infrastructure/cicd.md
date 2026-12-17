# CI/CD

GitHub Actions validates every change. No workflow deploys a deployment: AWS
(ADR-073) and GCP (ADR-070) deployments install a published release with
`deploy.py`.

## Workflow Structure

```
.github/workflows/
├── deploy.yml              # Validation orchestrator (change detection, Quality, PR Gate)
├── _quality.yml            # Linting, security scanning
├── release-gcp.yml         # GCP release: images, attestations, deployer image (release-please.yml calls it)
├── packer-gcp.yml          # GCP guest image build, validation call, and publication
└── packer-gcp-validate.yml # GCP guest candidate-boot validation (packer-gcp.yml calls it)
```

## Change Detection

| Job | Triggers On |
|-----|-------------|
| **shifter_engine** | `shifter/engine/provisioner/**`, `platform/terraform/modules/ecr/**`, `platform/terraform/environments/aws/core/**` |
| **shifter_platform** | `platform/terraform/modules/portal/**`, `platform/terraform/environments/aws/portal/**`, `platform/terraform/environments/aws/eks/**` |
| **portal_image** | `shifter/shifter_platform/**`, `shifter/installation/**` (stack smoke) |

Each filter selects validation only.

## Environment Targeting

- Pull request → Quality only
- Push to `dev` / `main` → Quality only
- Manual dispatch → full validation only

## Authentication

GitHub reaches only developer GCP guest-image build projects through OIDC federation. No long-lived credentials exist.

| Secret | Purpose |
|--------|---------|
| `GCP_PACKER_BUILD_SERVICE_ACCOUNT` | Purpose-scoped GCE image build service account email (`gcp-image-build`) |
| `GCP_PACKER_BUILDER_VM_SERVICE_ACCOUNT` | Service account with no IAM role that the GCE builder VM runs as (`gcp-image-build`) |
| `GCP_PACKER_VALIDATE_SERVICE_ACCOUNT` | Purpose-scoped GCE image validation service account email (`gcp-image-validate`) |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | GCP Workload Identity Federation provider |

AWS has no GitHub trust: only named operator principals assume the deploy role
in `platform/terraform/global/iam/deploy-role.tf` (ADR-073). The GCP WIF provider and the purpose identities come from the
`platform/terraform/gcp/global/cicd-oidc` root. GitHub federation is optional
there: a GCP tenant deployment has no WIF provider, and its operators
impersonate the purpose identities instead (ADR-070).

## GCP Current State

No GCP tenant deploys or tears down through GitHub Actions (#2668, #2672). GCP
tenants install, update, and tear down published releases with
`scripts/bootstrap/deploy.py` (ADR-070).

The developer build project holds the only GitHub Actions WIF identities in use.
`packer-gcp.yml` builds in the `gcp-image-build` Environment and calls
`packer-gcp-validate.yml` in the `gcp-image-validate` Environment (see
`docs/architecture/gcp-guest-images.md`).

All GCP deployments use the shared Terraform root `environments/platform` with
the deployment's own state prefix. The command keeps `TF_DATA_DIR` in a private
directory for each run. The AWS application lifecycle uses EKS and the shared
Helm chart through `deploy.py aws-deploy`.

The deploy command sets `public_hostname` from `deployment.domain` and sets
`enable_managed_tls = true`. It fails closed unless
`gke_master_authorized_cidrs` is empty for Connect Gateway or contains only
connected RFC1918 networks.

A GCP deployment can also run without GitHub: an operator runs the same
commands from the deployer image of a published release. See the
[GitHub-less GCP deployment guide](../handbook/gcp-github-less-deployment.md).
`gdc-bootstrap` builds only the legacy GDC VM Runtime substrate for the `gdc`
range backend.
