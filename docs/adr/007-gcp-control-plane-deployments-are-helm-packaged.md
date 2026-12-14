# ADR-007: GCP control-plane deployments are Helm-packaged and bootstrap-managed

## Status

Accepted.

## Scope

`gcp`

## Decision

The GCP Shifter control plane is deployed through the Shifter Helm chart with
layered values files and command-generated runtime values. The chart is the only
GCP Kubernetes renderer: #2571 removed the Kustomize tree under platform/k8s/gcp
and its overlay-only renderers. One command, deploy.py gcp-deploy, installs and
updates a deployment for operators from a published release; no GitHub Actions
workflow deploys a GCP tenant (#2672, ADR-070).

## Rules

### ADR-007-R1

GCP profile defaults live in the chart values files (values-gcp-\<profile>.yaml,
selected by deployment.profile), with the values that the deploy command
generates layered last.

### ADR-007-R2

GCP bring-up and every update flow through operator-executed deploy.py
gcp-deploy (ADR-070). They never use ad hoc kubectl, Kustomize, or GitHub
Actions deploy workflows. Before the Helm upgrade, the command adopts the
rendered objects that exist without Helm ownership. After a successful upgrade,
it removes a closed list of retired Kustomize-only objects. It creates the
shifter-platform and shifter-jobs namespaces outside the release.

## Enforcement

- agent-policy
- pre-commit
- ci

## Evidence

- `platform/charts/shifter/Chart.yaml`
- `platform/charts/shifter/values.yaml`
- `platform/charts/shifter/values-gcp-dev.yaml`
- `platform/charts/shifter/values-gcp-prod.yaml`
- `scripts/bootstrap/deploy.py`
- `scripts/bootstrap/gcp_helm.py`
- `platform/terraform/gcp/README.md`
- `docs/technical/platform_infrastructure/gcp-infrastructure.md`
- `docs/technical/dev/ci-cd.md`
- `scripts/bootstrap/gcp_deploy.py`
- `scripts/bootstrap/gcp_deploy_stages.py`
- `scripts/bootstrap/tests/test_gcp_rollout_steps.py`
- `platform/charts/shifter/tests/test_chart_contract.py`
- `docs/architecture/github-less-gcp-deployment-design-2571.md`
- `docs/runbooks/rb023-gcp-deployment.md`
