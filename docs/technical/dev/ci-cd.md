# CI/CD Pipeline

How GitHub Actions validates and deploys BigRAE.

## Overview

All CI/CD runs through GitHub Actions. The main orchestrator is `deploy.yml`,
which coordinates:

1. **Quality** - Linting, tests, security scanning
2. **Core** - ECR repositories (foundation)
3. **Range** - Range VPC infrastructure
4. **BigRAE Engine** - Container build
5. **BigRAE Platform** - Application infrastructure, containers, deployment

## Trigger Rules

No GitHub workflow deploys a deployment. AWS (ADR-073) and GCP (ADR-070)
deployments install a published release with `deploy.py`. Push, pull_request,
and manual dispatch run validation only.

| Event | What Runs |
|-------|-----------|
| Pull request | Quality only; no deploy |
| Merge group in the `dev` merge queue | `CodeQL`, `Lint PR title`, `GitGuardian scan`, and PR Gate with Quality; no deploy |
| Push to `dev` / `main` | Quality only; no deploy |
| Manual dispatch of `deploy.yml` | Full validation; no deploy |
| Release Please release on `main` | GCP release (`release-gcp.yml`) for the tagged commit; no deploy |
| Manual dispatch of `packer-gcp.yml` on `dev` or `main` | Build, validate, and publish one GCP guest image; no deploy |

No GitHub Actions workflow deploys an AWS (ADR-073) or GCP (ADR-070, #2672)
tenant. `dev` is the integration branch (Quality only).

## Merge Queue

Pull requests to `dev` merge through a GitHub merge queue (ADR-003-R9).
`main` does not use a merge queue and keeps strict status checks.

The `dev` repository ruleset is in `docs/adr/dev-ruleset.json`.
GitHub configures a merge queue only through a ruleset.
The ruleset requires the `Lint PR title`, `PR Gate`, and `GitGuardian scan` contexts and CodeQL code scanning results.
It does not require strict status checks, because the queue tests each pull request against the latest `dev`.
The queue squash-merges (ADR-042-R4) and can put more than one pull request in a merge group.

A pull request must pass the required checks before it enters the queue.
The queue then makes a merge group commit that contains `dev`, the queued pull requests in front, and the pull request.
Each required context runs again on the `merge_group` event for that commit.
When a check fails, the queue removes the pull request, and the pull request does not merge.

On a merge group, the workflows have no pull request payload:

- Quality change detection compares with the queue base branch. The SonarQube Cloud scan uses the same base, so tests and coverage run for all new code in the merge group.
- The other change detection and the diff-based gates compare with `merge_group.base_sha`.
- `Lint PR title` reads the current titles of the queued pull requests in the merge group.
- `GitGuardian scan` runs `ggshield` on the merge group commits. The GitGuardian App does not report on a merge group.
- The SonarQube Cloud scan is a pull request analysis of the queued pull request against the queue base branch.
- CodeQL gates `dev` through a `code_scanning` ruleset rule. The code scanning check run does not report on a merge group, so it cannot be a required status check.

The composite action `.github/actions/merge-group-prs` reads the queued pull requests from the GraphQL merge queue.
The `dev-merge-queue` ADR guard fails when a required producer does not run on `merge_group`.

A repository administrator applies the ruleset:

```bash
gh api -X POST "repos/{owner}/{repo}/rulesets" --input docs/adr/dev-ruleset.json
```

The ruleset replaces the classic branch protection for `dev`.
Remove the classic `dev` protection after the ruleset is active.

## Workflow Files

```
.github/workflows/
├── deploy.yml              # Main validation orchestrator
├── _quality.yml            # Linting, tests, Checkov
├── packer-gcp.yml          # GCP guest image build, validation call, and publication
├── packer-gcp-validate.yml # GCP guest candidate-boot validation (packer-gcp.yml calls it)
└── release-gcp.yml         # GCP release images and deployer image (release-please.yml calls it)
```

Underscore prefix (`_*.yml`) indicates reusable workflows called by `deploy.yml`.

## Change Detection

The orchestrator uses path filters to run only relevant jobs:

| Filter | Triggers When |
|--------|--------------|
| `shifter_engine` | BigRAE Engine code, the ECR module, and the AWS core root; selects validation only |
| `shifter_platform` | Portal Terraform and the AWS portal and EKS roots; selects validation and the stack smoke |
| `quality_relevant` | Any non-docs change, plus guardrail docs; controls whether Quality runs without launching deploy or Terraform plan jobs |
| `portal_image` | Portal image build inputs (`shifter/shifter_platform/**`, `installation`, `.dockerignore`); triggers the portal image build/deploy on a deploy dispatch without running Terraform |
| `gcp` | GCP Terraform, the Helm chart, GCP scripts, the GCP deploy command modules in `scripts/bootstrap`, GCP cloud adapters |
| `mcp` | MCP package changes, routed to Quality only |
| `quality_only` | Non-deploy test-support and guardrail surfaces (`scripts/stack-smoke/**`, each development pack under `shifter/environment-packs/`, `_quality.yml`, ADR/guardrail checker paths), routed to Quality only. Shipped environment packs route to `portal_image` |

## Quality Gate

Runs on every PR, merge group, direct push to `dev`/`main`, and every manual
deploy dispatch (the safety gate before an apply) unless the diff is ordinary
docs-only.
Guardrail docs such as `.github/pull_request_template.md`,
`.github/copilot-instructions.md`, `docs/adr/**`, and the ADR enforcement
guide are quality-relevant and still run Quality.

The deploy workflow exposes one `quality_relevant` output for this decision.
Non-docs changes and guardrail docs make it true.
Ordinary docs-only changes make it false. PR Gate accepts
a skipped Quality job only when `quality_relevant` is false.

Inside `_quality.yml`, the always-run path-detection job runs
`scripts/quality_ownership/classify_paths.py`, which reads the versioned
quality-ownership contract at `.github/quality-path-filters.yaml` and rejects
any unclassified changed path before it selects jobs. That contract also maps
every production path to its blocking lint, security, and test jobs; the
`quality-path-ownership` ADR guard (ADR-004-R24) enforces that ownership.
See `docs/technical/dev/adr-enforcement.md` for how to add a quality unit or
record a gap.

Repeated Python package jobs call one reusable workflow for each job type:
`_python-lint.yml`, `_python-sast.yml`, and `_python-tests.yml`.
Each caller job keeps its job ID, path condition, and dependencies.
Typed inputs select the package directory and the named package-specific checks, including pinned Helm, Packer, and OpenBao test binaries.
Each package keeps its Bandit skips and exclusions in the `[tool.bandit]` table of its `pyproject.toml`.

The blocking repository-wide owners include:

- ADR tooling: Ruff plus medium-and-higher Bandit findings.
- Stack smoke: Ruff, medium-and-higher Bandit findings, and ShellCheck.
- Standalone deployment utilities: one blocking Bandit job for each package,
  for findings of all severities, in addition to their package-local Ruff and
  test jobs.
- MCP packages: one npm workspace with one lock. ESLint security rules are
  errors, with zero warning tolerance. The tests of every package run, including
  `mcp/shared`. OSV scans the lock.
- Container inputs: BuildKit Dockerfile checks, entrypoint ShellCheck, and
  high/critical Trivy configuration policy; the Guacamole authority test job
  builds both customized runtime images. The root `.dockerignore` is a separate
  portal-image-context owner whose test route builds and boots the production
  portal image through stack smoke.
- Helm charts: lint and render every supported values profile, then scan the
  rendered manifests with kube-linter.


The BigRAE Engine reusable workflow has an additional blocking provisioner
pytest gate before local Docker validation, credentialed image build, and ECS
deploy. This keeps a deploy dispatch from building or deploying the provisioner
image when the top-level Quality job is legitimately skipped.

- **ADR conformance**: `python3 scripts/adr_guard/adr_guard.py --all --level ci`
  Includes `adr-registry`, `installed-apps-classified`, `import-graph-coverage`,
  and `cloud-factory-seam` (ADR-005-R1 cloud adapter parity).
- **Workflow linting**: `actionlint`
- **Terraform linting**: `tflint` with `tflint-ruleset-google` plugin
  The repo currently runs a narrow TFLint profile that excludes existing
  version/provider and unused-declaration debt until that backlog is burned down.
  The Google plugin adds GCP-specific rules (invalid machine types, deprecated
  attributes, etc.).
- **Python import contracts**: `lint-imports --config ../../.importlinter` for the platform, `lint-imports --config .importlinter` for the provisioner, and `lint-imports` for the packer preparation worker. These contracts enforce every layer import rule (ADR-001).
- **Python linting**: `ruff check`, `ruff format --check`, and isolated `ruff check --select PLC0415 --ignore-noqa` checks (no function-local import in the platform packages or the provisioner, ADR-001-R5 and ADR-001-R6)
- **K8s schema validation**: `kubeconform` validates Kubernetes manifests against
  official schemas, pinned to the target GKE version.
- **K8s security and best practices**: `kube-linter` enforces security contexts,
  resource limits, privilege escalation prevention, and other best practices
  via `.kube-linter.yaml`.
- **K8s security scanning**: Checkov with the `kubernetes` framework. Current
  soft-fail is scoped to Kubernetes manifest hardening and does not justify
  Terraform soft-fail.
- **Tests**: package-local Python, JavaScript, and harness suites, including
  `shifter_platform`, `shifter/engine/provisioner`, `packer`,
  `installation`, `scripts/bootstrap`, `scripts/gcp`, `scripts/stack-smoke`, the Postgres migration proof, and the tests
  of every MCP workspace package.
- **IaC scanning**: Checkov for Terraform is a **blocking gate** under
  ADR-004-R11. Pre-commit and CI share the same config at
  `platform/terraform/.checkov.yaml`; `--soft-fail` is off. Accepted-risk
  waivers (Checkov `skip-check` entries or inline `# checkov:skip=…`
  comments) require a matching entry in `docs/adr/exceptions.yaml` with
  owner, reason, expiry, affected paths, and the Checkov policy ID.
- **Secret scanning**: gitleaks on newly introduced commits
- **Coverage**: `shifter_platform` and provisioner test jobs emit XML coverage
  reports

Commit-message or label-based test skips are not accepted by `deploy.yml`.

## Terraform Flow

Authorized deployment jobs initialize and validate the selected root before creating a saved plan.
The common lock timeout is five minutes:

```text
terraform plan -lock-timeout=5m -out=tfplan
terraform apply -lock-timeout=5m tfplan
```

The job supplies its protected backend and deployment values before these commands.
Individual reusable workflows retain their own job dependencies and readback checks.
Pull requests and pushes validate; they do not authorize infrastructure apply.
Manual dispatches queue by deployment so another run cannot cancel an active mutation.
Newer commits may cancel pull-request validation because it performs no apply.

The saved plan file created inside the apply job is the apply contract. If state
moves after that local plan, Terraform should fail the saved-plan apply instead
of silently executing a fresh unplanned apply. Raw binary plans are not uploaded
as workflow artifacts because they can include unredacted plan/state data. The
platform Service Discovery replacement check reads the same saved `tfplan` that
the apply step consumes.

## AWS Platform Deployment

No GitHub workflow deploys AWS. `deploy.py aws-deploy` installs and updates an
AWS deployment from a published release and its deployment input bundle
(ADR-073). See [Deploy BigRAE on AWS](../../dev/aws-deployment.md). The command
copies each release image into ECR by digest; there is no `latest` deployment
identity.

### First-run DNS timing

On a fresh account, publish the SES validation records.
The EKS root supplies ingress certificate validation through `bundle_outputs.ingress_certificate_dns_records`.
Publish those records in the authoritative DNS zone, then verify certificate issuance before routing application traffic.
See [Deploy BigRAE on AWS](../../dev/aws-deployment.md#4-deploy).

## Environment Detection

```
Event / input                  → Behavior
Pull request                   → Quality only
Push to dev / main             → Quality only
Manual dispatch                → Full validation only
```

## Provider Routing

- `dev`/`main` are integration branches: they run the quality gate but never plan/apply infrastructure or deploy workloads.
- No workflow input or branch name selects a deployment target.
- The GCP control plane is deployed through the Helm chart in `platform/charts/shifter` by `scripts/bootstrap/deploy.py gcp-deploy`, with generated values layered on top of the profile values (ADR-070).
- The GCP portal auth contract is FirebaseUI/browser-side Identity Platform auth plus server-side verified-token exchange. Do not add Django credential handling to recreate Cognito semantics.
- Multi-cloud work enters through the shared cloud adapter layers rather than provider-specific calls in domain services.

## Manual Dispatch

`deploy.yml` runs on `workflow_dispatch` for full validation. It accepts no
deployment target or provider deploy inputs.

## Runner Policy

Workflows choose one runner class per job. Portable quality jobs, release jobs,
and GCP image jobs run on `ubuntu-latest`. No GitHub workflow uses a
self-hosted runner on AWS (#2573) or GCP (#2672).

### Docker Hub images

Jobs pull Docker Hub images through Google's public mirror, `mirror.gcr.io`.
The composite action `.github/actions/docker-hub-mirror` sets the Docker daemon `registry-mirrors` value.
Each job that pulls a Docker Hub image runs this action after checkout.
The runner pulls service container images before the first step, so those images name `mirror.gcr.io` directly.
The release BuildKit builder uses the same mirror.
Digest-pinned references resolve to the same image content through the mirror.

## Viewing Logs

1. Go to Actions tab in GitHub
2. Select the workflow run
3. Expand the job you want to inspect
4. Each step shows its logs

Keep full Terraform plans in the approved private evidence boundary.
Only redacted summaries belong in public review records.

## Common Issues

<a id="workflow-doesnt-trigger"></a>

### Workflow Does Not Trigger
- Check branch protection rules
- Verify path filters match your changes
- Look for `paths-filter` in deploy.yml
- No workflow deploys a deployment. Pushes, PRs, and manual dispatch run validation only.

### Terraform Plan Fails
- Check for formatting issues: `terraform fmt -recursive`
- Validate locally first: `terraform validate`
- Review the error in the Actions log

### Docker Build Fails
- Check Dockerfile syntax
- Verify base image availability
- Review build logs for dependency issues

### Deploy Fails

- For AWS, read the failed `aws-deploy` stage in the command output.
- For EKS, inspect the rollout, admission checks, and authenticated health.
- Use [RB012](../../runbooks/rb012-portal-deployment.md) and the EKS operations guide.
- Retired EC2 portal SSM commands do not diagnose current EKS application workloads.

### GCP Deploy Fails

No GitHub Actions workflow deploys a GCP tenant (#2672, ADR-070).
Use [RB023](../../runbooks/rb023-gcp-deployment.md) for the release-driven `deploy.py gcp-deploy` path:

- Check `deploy.py preflight --cloud gcp --env <environment> --store gs://<bucket>` before applying changes
- Verify that the operator principal holds `roles/iam.serviceAccountTokenCreator` on the `deploy`, `scan`, and `destroy` service accounts
- Check the `infrastructure` stage output for IAM or bucket-name errors on the GCS backend bucket
- `gcp-deploy` keeps Terraform outputs, runtime environment values, and generated Helm values in a private temporary directory. Inspect the ingress and `BackendConfig` resources if hostname, DNS, certificate, or Cloud Armor behavior is wrong
- Inspect the `guacamole-runtime` Secret sync in the `rollout` stage if Guacamole client pods stay in `ContainerCreating` with `FailedMount`
- If portal authentication fails, verify `public_hostname` and `managed_tls_enabled=true` in the Terraform outputs. Check Identity Platform, its blocking function, and MFA configuration. Confirm that `settings.operator_bootstrap` credentials exist in Secret Manager and the managed certificate reaches `Active`
- Check `kubectl rollout status` output for the specific control-plane deployment that stalled
