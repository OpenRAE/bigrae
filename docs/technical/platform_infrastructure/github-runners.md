# GitHub Actions Self-Hosted Runners

No GitHub Actions workflow deploys an AWS (#2573, ADR-073) or GCP (#2668, #2672,
ADR-070) tenant. AWS removed its runner root, network module, and health alarms
in #2573. GCP retains the optional `global/github-runner/` root for dedicated
private runner hosts if a repository explicitly provisions one, while every
current workflow runs on GitHub-hosted `ubuntu-latest`.

## Scheduling policy

GitHub Actions does not provide native fallback from `ubuntu-latest` to
self-hosted runners or a priority order across those runner classes.
Workflow jobs must choose a concrete scheduling target.

Every quality, release, and guest-image job in `.github/workflows/` runs on
`ubuntu-latest`.

## GCP-native runners (optional isolated runner root)

Issue #1546 added an isolated GCP-native runner root (`ADR-053-R3`, carried from
`ADR-033-R2`).

A GCP tenant deployment runs without GitHub and needs no runner. An operator runs the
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

- No GitHub Actions workflow deploys an AWS (#2573) or GCP (#2668, #2672)
  tenant, so no self-hosted runner label is in use.
- The ADR-003-R5 exposure checker and ADR-037-R1 SHA-pinning checker evaluate
  every workflow in `.github/workflows/`. Any non-GitHub-hosted or computed
  `runs-on` selector fails closed as self-hosted-class.
- The Checkov policies CKV_SHIFTER_10 to CKV_SHIFTER_12 (ADR-008-R8) pin the
  network isolation: a dedicated custom VPC, never the default network, with
  IAP-only SSH.

### Custom actionlint label

Literal custom labels are declared in `.github/actionlint.yaml`. No custom
label is currently configured.
