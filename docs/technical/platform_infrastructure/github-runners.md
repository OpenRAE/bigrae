# GitHub Actions Self-Hosted Runners

Only GCP has self-hosted runners. A configured GCP CI tenant uses its own
deployment label and runner fleet. AWS has no runner: an AWS deployment runs
from `deploy.py aws-deploy` without GitHub (ADR-073). #2573 removed the AWS
runner root, its network module, and its health alarms.

## Scheduling policy

GitHub Actions does not provide native fallback from `ubuntu-latest` to
self-hosted runners or a priority order across those runner classes.
Workflow jobs must choose a concrete scheduling target.

Portable quality jobs and the GCP image jobs run on `ubuntu-latest`. The
retained GCP deploy jobs run on the GCP runner whose label is the deployment
name.

## GCP-native runners (dev-tenant containment)

GCP-dev CI historically ran on an AWS fleet, so a GCP dev tenant could not stand
up without an AWS one. Issue #1546 added GCP-native runners. This is the
dev-tenant amendment to the runner-isolation rule (ADR-053-R3, carried from
ADR-033-R2).

The runner serves only the GCP deployments that GitHub CI deploys. A GCP
deployment that runs without GitHub needs no runner. An operator runs the
deployer image of a published release (ADR-070, see the
[GitHub-less GCP deployment guide](../handbook/gcp-github-less-deployment.md)).

| Parameter | Value |
|-----------|-------|
| **Terraform root** | `platform/terraform/gcp/global/github-runner/` (dedicated GCS state prefix, separate from the platform root) |
| **Network module** | `platform/terraform/gcp/modules/github-runner-network/` |
| **Instance** | private-only Shielded VM (no external IP), OS Login, dedicated least-privilege service account |
| **Network** | Dedicated custom VPC and private subnet with flow logs. Cloud NAT egress allows only public TCP 80 and 443, above a deny-all egress rule. SSH ingress comes only from Google's IAP range (`35.235.240.0/20`). |
| **Label** | Deployment name (registered with `--no-default-labels`, so it never matches bare `runs-on: self-hosted`) |

### Provisioning + registration

Runners are provisioned and registered by the bootstrap CLI, using the
operator's default gcloud/ADC identity (no service account key):

```bash
./scripts/bootstrap/deploy.py runners --env <environment> --project-id <gcp-project>
```

The flow applies Terraform and creates a single-use registration token per runner through `gh api`. Tokens remain in memory until delivery over `gcloud compute ssh --tunnel-through-iap` stdin. The host receives a root-only `0600` temporary file.

The token is kept out of the operator's argv/logs, a
Terraform input/output/state value, instance metadata, and Secret Manager. Non-interactive `config.sh` requires `--token`; it has no stdin/file/env input. Its `Console.ReadKey` prompt fails with redirected stdin.

The isolated runner briefly passes `--token "$(cat "$TOKFILE")"` in process arguments. The temporary file is then removed and the single-use token expires. The command fails
closed unless every runner registers cleanly AND the GitHub API reports it online
with the requested deployment label.

The GCE startup script installs a pinned, checksum-verified runner but never
registers it (no token on the host), so registration stays entirely on the
out-of-band IAP path.

### Isolation and scheduling

- Each GCP deployment label keeps its CI off every other tenant's runner. `_gcp-dev.yml` selects the allowlisted deployment
  input as `runs-on`. No CI-deployed GCP tenant exists after #2668, so no
  deployment label is in use.
- The ADR-003-R5 exposure checker treats the dynamic GCP deployment selector as
  self-hosted-class, so the cut-over jobs keep their pull-request-reachability
  gate (no fork PR can reach a self-hosted runner). New dynamic self-hosted
  selectors must be added to that checker.
- Network isolation is pinned by `check-tf-gcp-runner-network` (ADR-008-R8):
  a dedicated custom VPC (never the default network) with IAP-only SSH.

### Custom actionlint label

Literal custom labels are declared in `.github/actionlint.yaml`. The reusable GCP
workflow selects its label through an expression, which actionlint validates as
an expression rather than a literal runner label.
