# ADR-003: ADR enforcement is a required architecture gate

## Status

Accepted.

## Scope

`repository`

## Decision

Architecture policy checks run independently of optional test skips. Local
commit hooks are limited to fast hygiene and secrets checks; full tests, type
checks, architecture validation and infrastructure scans remain blocking CI
responsibilities. Older local-hook references describe prior wiring, not a
requirement to duplicate CI on commit.

## Rules

### ADR-003-R1

ADR conformance must run in CI even when tests are skipped.

### ADR-003-R2

Quality routing must run by exclusion for pull requests and dev pushes: a
dedicated quality_relevant output runs Quality unless the diff is ordinary
docs-only, and guardrail docs such as .github/pull_request_template.md,
.github/copilot-instructions.md, docs/adr/\*\*, and adr-enforcement.md must
remain quality-relevant. Non-deploy support/test paths such as
scripts/stack-smoke/\*\* and each development pack under
shifter/environment-packs/ must stay categorized through a dedicated
quality_only filter/output, while each pack copied by the portal Dockerfile
routes to portal_image, without launching Terraform plans, image builds, or
environment deploys. Commit-message or label-based test skips are not accepted.
The AWS change filters (shifter_engine, shifter_platform) stay scoped to
Terraform-consumed files under platform/terraform/environments/aws and the AWS
modules; they select validation only, because no GitHub workflow deploys AWS.
AWS deployments run through deploy.py aws-deploy (ADR-073), which plans each
root to a saved plan, applies that exact plan, and waits for the S3 state lock.
Portal application changes keep reaching the stack smoke through the dedicated
portal_image filter.

### ADR-003-R3

\[Retired with the legacy ECS/EC2 AWS portal runtime.] This rule required the
ECS-era deploy-verification steps to fail loud (the Guacamole ECS stabilization
wait, the engine ECS task-definition update, and the portal Verify job). Those
steps and the legacy ECS/EC2 provider they verified were removed; the AWS portal
runs on EKS. Remaining verification (the apply job's portal-inspection and
RDS-pending asserts) is fail-loud by construction, and the advisory range smoke
is covered by ADR-003-R6.

### ADR-003-R6

After successful portal deploy verification, operators may run an advisory
post-deploy range smoke that executes the shared run_post_deploy_smoke manage
command through the provider's bounded command transport. AWS runs
`scripts/smoke-test.sh`, which execs the shared `run_post_deploy_smoke` manage
command inside the live `portal-web` pod via `kubectl exec` on the EKS cluster
(the AWS portal runtime is EKS; the legacy ECS/EC2 SSM+ASG transport was
retired). GCP uses a short-lived Job rendered from the live digest-pinned portal
template instead of streaming kubectl exec through Connect Gateway; the Job must
retain the portal entrypoint, service account, access-pool placement and runtime
configuration, avoid the portal Service selector, inject the smoke identity
through a temporary Secret reference, and remove both Job and Secret on exit.
The GCP migration Job idempotently registers the immutable shipped smoke seed
through the uniform ingestion service before rollout using a fixed non-login
system actor whose bounded identity fails closed on drift. The shared smoke
readiness loop must return only on READY and fail immediately on every canonical
terminal ResourceStatus while preserving request-id cleanup, rather than waiting
for the provision timeout after FAILED or DESTROYED. Provider parity must reuse
the shared smoke command/variant contract rather than forking smoke lifecycle
logic by cloud. On GCP the smoke runs through `deploy.py gcp-smoke` (ADR-070),
which starts `scripts/smoke-test-gcp.sh`; the GitHub Actions post-deploy-smoke
job was retired with `_gcp-dev.yml` (#2672). In an operator run the smoke is
advisory: a failure returns exit status 3 after the deployment completes and
opens no issue, and an empty settings.post_deploy_smoke.user_email skips the
smoke.

### ADR-003-R4

\[Retired with the legacy ECS/EC2 AWS portal runtime.] This rule governed the
AWS portal single-instance-vs-ASG deployment-mode source of truth. There is no
ASG/EC2 portal runtime anymore (the AWS portal runs as pods on EKS), so the
deployment-mode concept and its guardrail were removed.

### ADR-003-R5

Workflows must keep pull_request events on GitHub-hosted validation only. No
GitHub workflow deploys a tenant on AWS (ADR-073) or GCP (ADR-070, #2672);
`.github/workflows/deploy.yml` runs validation only (`changes`, `precommit`,
`quality`, `accessibility`, `pr-gate`) with no cloud-deploy job, `id-token:
write`, or tenant secret forwarding. Any job in any workflow that reaches a
self-hosted-class runner label must deny `pull_request` events
(`github.event_name != 'pull_request'`). AWS ECR repositories are immutable;
deploy.py aws-deploy copies each release image into ECR by digest and the chart
consumes repo@sha256 image digests instead of mutable latest/short-SHA image
identity. The GCP release workflow (release-gcp.yml, ADR-070) runs on
GitHub-hosted runners and binds the gcp-release Environment on each job that
authenticates; the release-workflow-provenance check enforces both. Developer
guest-image workflows (`packer-gcp.yml`, `packer-gcp-validate.yml`) run on
GitHub-hosted runners and bind `gcp-image-build` and `gcp-image-validate`. The
deploy-workflow-runner-exposure check enforces the pull_request runner boundary
by requiring `.github/workflows/deploy.yml` to exist, parsing every workflow in
`.github/workflows/`, and evaluating any self-hosted-class job if-expression
semantically to fail closed on a pull_request event.

### ADR-003-R7

SonarCloud scanner identity is repository deployment configuration, not shared
source-analysis configuration. The SonarQube Cloud scan step in
`.github/workflows/_quality.yml` consumes the project key and organization from
the non-secret `SONAR_PROJECT_KEY` and `SONAR_ORGANIZATION` repository
variables; `sonar-project.properties` retains shared sources, exclusions, report
paths, suppressions, encoding, version, and file-header policy but no
`sonar.projectKey`, `sonar.organization`, or `sonar.projectName`. The scan
attempt is gated on the immutable `github.repository_id` and
`github.repository_owner_id` of the upstream repository, which equal
`docs/adr/repository-identity.json` (ADR-069), never on either variable being
present, so missing or renamed variables fail the scanner loudly in the upstream
repository. Runs in any other repository skip: SonarCloud is this project's
tooling choice and is not imposed on anyone who cloned the repository.
Fork-origin pull requests also skip, because they execute in the base
repository's context (passing the identity test) but receive no secrets, and a
scan that cannot be given `SONAR_TOKEN` would hand an outside contributor an
unfixable red check; their code is analyzed on the `dev` run after merge. The
existing `SONAR_TOKEN` reusable-workflow secret boundary, path/coverage routing,
and action SHA pinning remain unchanged. Every canonical analysis that runs MUST
set `sonar.qualitygate.wait=true`; scanner upload success without the terminal
quality-gate verdict is not an accepted release result. Repository-variable
activation and readback are part of the same delivery as the workflow change.
The `.ground-control.yaml` `sonarcloud` block remains Ground Control integration
metadata and is not a scanner runtime input or an alternative source for
workflow arguments. Generated OpenAPI declarations follow the established
generated-schema source-analysis exclusion, with any additional exact artifact
recorded as an owned, time-bounded exception. Their DRF drift verification and
TypeScript consumer checks remain mandatory; handwritten administration code
retains all analysis gates. Rename amendment (#2555): after the observed
same-owner rename, canonical analysis admits only Brad-Edwards/bigrae with
immutable repository ID 1241599684 and owner ID 56809295. The old slug,
recreated slugs, other owners and fork-origin pull requests are denied. Current
repository tooling, source labels, attestation checks and future-deployment
examples use the new slug; historical links, published provenance and pinned
pack records retain original coordinates. New public SDK/client coordinates ship
legacy import aliases and deprecation distributions; Dependabot owns each
package root, including both compatibility distributions. Transfer amendment
(#2660): after the transfer to the OpenRAE organization, canonical analysis
admits only OpenRAE/bigrae with the unchanged repository ID 1241599684 and owner
ID 308592074; Brad-Edwards/bigrae is a former name.

### ADR-003-R8

Repository security analysis used as a release gate MUST fail closed on producer
failure and governed findings. CodeQL analysis/upload cannot use
`continue-on-error`; the existing Python and JavaScript `security-extended`
analyses remain intact. OSV-Scanner MUST discover and scan every owned
`package-lock.json` and `uv.lock` as a lockfile, fail the Quality workflow when
any scan fails or reports a vulnerability, and preserve per-lock SARIF evidence.
Every Python package root with `pyproject.toml` MUST have a corresponding
Dependabot uv owner in `.github/dependabot.yml`. Advisory configuration scans
remain explicitly named advisory and do not substitute for these blocking
source/dependency results or exact deployed-artifact evidence.

### ADR-003-R9

Pull requests to `dev` merge through a GitHub merge queue.
`docs/adr/dev-ruleset.json` is the `dev` repository ruleset, because GitHub
configures a merge queue only through a ruleset. The ruleset targets only `dev`;
`main` does not use a merge queue and keeps strict status checks. The queue
groups more than one pull request in a merge group (`max_entries_to_merge` and
`max_entries_to_build` are at least 2). `dev` does not require strict status
checks, and that is permitted only with the merge queue, which tests each pull
request against the latest `dev`. Each required context has a producer workflow
that runs on `pull_request` to `dev` and on `merge_group` (`checks_requested`),
and a producer job condition that filters events includes `merge_group`. On a
merge group, Quality change detection compares with the queue base branch, which
is the base of the SonarQube Cloud analysis; the other change detection and
diff-based gates compare with `merge_group.base_sha`; `Lint PR title` checks the
current titles of the queued pull requests that the merge group contains;
`GitGuardian scan` runs ggshield on the new commits, because the GitGuardian App
does not report on a merge group; CodeQL gates `dev` through a `code_scanning`
ruleset rule, not a required status check, because the code scanning check run
does not report on a merge group; and the SonarQube Cloud scan is a pull request
analysis of the queued pull request against the queue base branch, because
SonarQube Cloud has no reference-branch new-code mode for a branch analysis. No
required check is removed, made non-blocking, or replaced by a check that always
passes.

## Enforcement

- ci

## Evidence

- `.github/workflows/_quality.yml`
- `.github/workflows/deploy.yml`
- `.github/workflows/pr-title-lint.yml`
- `.github/workflows/gitguardian.yml`
- `.github/actions/merge-group-prs/action.yml`
- `docs/adr/dev-ruleset.json`
- `scripts/adr_guard/tests/test_merge_queue.py`
- `.ground-control.yaml`
- `.gc/plan-rules.md`
- `sonar-project.properties`
- `.github/workflows/codeql-analysis.yml`
- `.github/dependabot.yml`
- `.github/workflows/_core.yml`
- `.github/workflows/_range.yml`
- `.github/workflows/_shifter-engine.yml`
- `.github/workflows/_shifter-platform.yml`
- `scripts/adr_guard/tests/test_deploy_workflow.py`
- `platform/terraform/environments/dev/portal/outputs.tf`
- `platform/terraform/environments/prod/portal/outputs.tf`
