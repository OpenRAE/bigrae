# GitHub tenant deployment preflight (#2672)

Status: architecture preflight, not an accepted decision or an implementation plan.
Baseline: `57e0cf6c9`, inspected 2026-12-11.

Issue [#2672](https://github.com/OpenRAE/bigrae/issues/2672) asks for a recorded
decision about retaining GitHub Actions tenant deployment for GCP and AWS.
It does not require a replacement deployment system or a live deployment.
This note identifies the decision boundaries and existing controls.
It does not resolve the issue or authorize cloud or GitHub configuration changes.

## Current state and decision boundary

| Surface | Verified repository state | Implication for the decision |
| --- | --- | --- |
| AWS tenant deployment | [ADR-073](../adr/073-github-less-aws-deployment.md) removed the AWS deploy, teardown, runner, and Packer workflows. `platform/terraform/global/iam/operator-access.tf` trusts exact operator ARNs; IAM users require MFA and source identity. | There is no AWS Actions deploy path to retain. Reintroducing one would reverse an accepted trust decision and needs explicit justification. |
| GCP tenant deployment | `deploy.yml` sets `run_gcp` and `deploy_gcp` to `false` for every event. `_gcp-dev.yml` remains callable, but the canonical caller supplies no target. | Retained code is not an available or qualified installation path. A dispatch target alone cannot restore it. |
| GCP input adapter | `render_ci_deployment_inputs.render_bundle` requires committed `environments/<environment>/terraform.tfvars`. Issue #2668 removed the tenant values. | Retention requires a deliberate external-input contract; do not restore committed tenant definitions to satisfy this dependency. |
| Release and guest production | `release-gcp.yml`, its `release-please.yml` caller, `packer-gcp.yml`, and `packer-gcp-validate.yml` remain separate product build paths. | Retiring tenant deployment does not retire publishing, guest validation, or their purpose identities. |

[ADR-070](../adr/070-github-less-gcp-deployment.md) establishes release-based GCP
deployment. ADR-073 establishes the corresponding AWS path.
The [GCP design](github-less-gcp-deployment-design-2571.md) and
[AWS design](github-less-aws-deployment-design-2573.md) contain their data flows.
The [retirement preflight](retired-gcp-environments-preflight-2668.md) explains
the independent tenant and image-production boundaries.

Retiring the unused GCP adapter best fits the current repository evidence.
This is a recommendation, not the recorded keep/remove decision.
Retention needs a concrete operator use case and an identified support owner.
Leaving unreachable code indefinitely is not evidence that the path is supported.
The eventual decision must address both providers and explain their different starting states.
It should amend the relevant ADRs rather than create a competing deployment policy.

If retained, Actions should adapt an explicitly selected external deployment
bundle and immutable release to the existing lifecycle commands.
The adapter must not become another deployment engine.
The old workflow also builds images inside `prepare`; it does not merely deploy a published release.
Keeping that behavior requires an explicit exception to the release-based direction, not an unnoticed carryover.

Its two manifest-producing steps omit `base_images` and `authorization_model`.
The model permits these omissions for older releases, but fresh-install consumers have stronger requirements.
`gcp_policy.release_model` rejects a missing model unless settings already pin the OpenFGA binding.
Retention must consume the complete release contract rather than invent another manifest shape or fallback model.
Do not silently expand this decision issue into rebuilding either provider's deployment path.

## Existing boundaries to reuse

| Concern | Canonical incumbent | Boundary |
| --- | --- | --- |
| Lifecycle orchestration | `scripts/bootstrap/deploy.py`, `cli.py`, `gcp_cli.py`, `gcp_deploy.py`, `gcp_deploy_stages.py`, `aws_deploy.py` | Reuse commands and options. Do not copy their stages into Actions shell or add a provider-neutral orchestration framework. |
| Installation configuration | `shifter/installation/loader.py`, `schema.py`, `registry.py`, `bundle_gcp.py`, `bundle_aws.py`, `settings_gcp*.py`, `settings_aws.py` | One root schema, selected backend validation, and existing typed projections own configuration. |
| Deployment inputs and storage | `gcp_inputs.py`, `gcp_config_store.py`, `aws_inputs.py`, `aws_deploy.publish_config` | External bundles and provider-owned config buckets hold deployment inputs; secret payloads belong in secret stores. |
| Release identity and policy | `installation/gcp_release.py`, `gcp_deploy.release_trust`, `gcp_provenance.py`, `gcp_oci.py`, `gcp_release_scan.py` | Reuse the closed manifest, exact digests, independently configured signer trust, signature verification, and exact-image scanning. AWS already reuses these contracts. |
| Host commands and errors | `gcp_process.ProcessRunner`, `bootstrap_core`, `installation.errors`, existing deploy/input/provenance errors | Preserve explicit child environments, fixed argv, existing domain errors, and value-free configuration diagnostics. |
| Infrastructure and rollout | `gcp_terraform.py`, `aws_terraform.py`, `gcp_runtime.py`, `gcp_helm.py`, `gcp_kube.py`, AWS EKS helpers | Preserve saved plans, state ownership, typed runtime rendering, Helm, and private cluster access. |
| Evidence and smoke | `gcp_evidence.py`, `gcp_release_scan.py`, `gcp_smoke.py`, `scripts/post_deploy_smoke/` | Preserve private raw evidence and bounded verdicts. Advisory smoke is distinct from blocking provenance, scan, and rollout gates. |

Bootstrap module names in this table refer to `scripts/bootstrap/`.
Installation schema, registry, bundle, and settings modules refer to `shifter/installation/`.
No application controller, DTO, database model, repository class, or exception hierarchy is needed for this decision.
Cloud deployment authority does not grant application catalog or tenant administration authority.
Keep the existing catalog credential and identity-cutover file interfaces if a caller remains.

## Cross-cutting layers a retained path must pass

| Layer | Required property and existing mechanism |
| --- | --- |
| Event, source, and runner authorization | Reuse `deploy.yml`, the semantic model in `scripts/adr_guard/_guard/_workflow_model.py`, and ADR-003-R5. Untrusted PRs must never reach cloud credentials or self-hosted runners. Credentialed jobs need protected refs, protected GitHub Environments, authorized event commits, and exact cloud trust tuples. Check every authentication job, including scan and smoke. Merely checking `event_name != 'pull_request'` is insufficient source authorization. |
| Cloud trust and repository identity | Reuse ADR-069, `gcp_foundation.py`, `gcp_identity.PurposeIdentities`, and `platform/terraform/gcp/modules/cicd-oidc-identity`. Retain exact numeric repository/owner IDs, ref/workflow/Environment tuples, disjoint purpose subjects, and separate deploy/scan authority. Reuse `scripts/check_tf_gcp_wif_trust`, its resolved-plan verifier, IAM-scope and runner-network checks, and native Terraform tests. No keys, wildcard principals, or borrowed runner identity. Preserve AWS operator-only trust unless ADR-073 is explicitly amended. Source checks do not prove installed IAM or Environment policy; activation needs operator readback. |
| Root parsing and backend policy | Pass original YAML through `installation.loader` before normalization. It rejects duplicate and merge keys, validates `RootConfig`, and invokes backend policy. Root `settings` shape alone is insufficient: closed backend settings reject unknown fields and invalid values. The existing CI adapter uses `yaml.safe_load` before dumping and revalidation; duplicates can disappear before the strict loader sees them. A retained input adapter must preserve the canonical parser's protection. |
| Bundle and Terraform shapes | Reuse `gcp_inputs.load_deployment_inputs`, bundle filename/size bounds, deployment-name grammar, role/image validation, `gcp_terraform.render_var_files`, and `validate_gcp_control_plane_security_inputs`. Keep command-owned values authoritative and reject conflicting input homes. Terraform root/module validation and backend configuration still apply after installation validation. Generic names must pass every consuming layer, including the dispatch validator. |
| Runtime bindings and chart schema | Reuse `settings_gcp_deploy.deployment_runtime_env`, `deployment_terraform_values`, `gcp_runtime.compose_runtime_env`, `gcp_control_plane.parse_env_contract`, and `scripts/gcp/render_runtime_env.py`. Keep isolated renderer environments, secret references, `installation/runtime_inventory*.py`, env-manifest classification, and `platform/charts/shifter/values.schema.json` consistent. Preserve identity, model-access, RBAC, NetworkPolicy, and secret-binding rules. A transport change needs no new runtime key or schema. |
| Release and artifact admission | Reuse `GcpReleaseManifest`, `ImageReference`, `ReleaseTrust`, OCI provenance/referrers, and exact-digest Trivy gates. Trust comes from configured immutable signer IDs, not artifact annotations or registry ownership. Keep guest artifacts distinct from container images and release publication distinct from rollout. `--identity ambient` skips operator tooling checks, and rollout-only ambient mode relies on the separate scan job. Any retained caller must prove these dependencies; it cannot claim command reuse alone preserves the gates. |
| Secret and OS exposure | Use `ProcessRunner`, `isolated_env`/`scoped_environment`, private-file helpers, and `bootstrap_core.run_cmd_secret_stdin` where applicable. Keep tokens and passwords out of argv, even when logs redact argv. Use stdin, existing narrowly scoped environment inputs, or private files; use `sensitive=True` when a subprocess can return secrets. Maintain 0700 directories, 0600 files, cancellation/failure cleanup, and removal of ephemeral runner credentials. Never place secrets in Helm values/history, Terraform CLI arguments, Actions outputs, caches, or public artifacts. |
| Shell and output boundaries | Treat dispatch values as data through `env`, validate them, and use quoted argv arrays. Reject traversal, option-like identifiers, NUL/newline injection, and invalid resource shapes at the owning boundary. Validate generated identifiers before writing `GITHUB_ENV` or `GITHUB_OUTPUT`. Do not interpolate untrusted expressions directly into executable shell or parse JSON with shell text substitutions. |
| Error envelopes and observability | Reuse `ConfigIssue`/`InstallationConfigError`, existing `DeploymentInputError`/`GcpDeployError`/`GcpCommandError`, CLI `report_failure`, and bootstrap logging. Suppress raw parser values, secret-bearing subprocess streams, and tracebacks at the user boundary. A bounded stderr tail is not secret redaction. Preserve nonzero blocking failures, distinct advisory-smoke status, cleanup failure visibility, and private `gcp_evidence` records bound to revision/run/attempt/digests. No new HTTP error envelope, logging service, or public evidence sink is needed. |
| Persistence, locking, and retries | Reuse `gcp_lock` generation preconditions, config-store ownership, Terraform backend locks/saved plans, and the AWS config lock. The current Actions concurrency group uses `github.ref`; `--lock external` provides no cross-entry-point lock. Neither serializes an operator command against CI. Retention needs serialization by stable deployment identity across deploy/destroy callers and the full split-stage operation. Terraform's state lock alone does not cover image import and Helm. Do not cancel a mutation in progress, break locks automatically, or introduce a new lock database. |

These are required design properties, not claims that the unreachable adapter
already satisfies them. Retirement removes its entry points; it must preserve
the same controls on surviving commands and build workflows.

JSON object and release loaders currently use `json.loads`; closed models do
not detect duplicate keys. If retention changes these inputs, preserve the
existing duplicate-key rejection convention at each owning parser.
`scripts/gcp/render_runtime_env.py` already uses that convention for JSON settings.
Do not normalize ambiguous JSON before validation or add a competing parser hierarchy.

## Whole-repository dependencies

The decision affects more than the reusable workflow file.
These are dependency boundaries, not an ordered implementation checklist.

| Surface | Dependency that must remain consistent with the final decision |
| --- | --- |
| `.github/workflows/deploy.yml`, `_gcp-dev.yml`, `_quality.yml`, `.github/actionlint.yaml` | Caller outputs, permissions, dispatch inputs, concurrency, runner labels, full dispatch validation, and required PR/merge-group checks. The workflow named Deploy is also the primary quality entry point; removing its deploy job must not remove CI. |
| `.github/quality-path-filters.yaml`, `.pre-commit-config.yaml`, `platform/terraform/validation-inventory.yaml`, `scripts/check_tf_roots/` | Preserve independent blocking lint, security, and tests for surviving Terraform, Python, charts, bootstrap, and images. Do not rely on the unreachable reusable workflow's validation job. |
| `scripts/adr_guard/_guard/_workflow_model.py`, its deploy workflow checks, and `tests/test_deploy_workflow.py` | The reusable-workflow inventory currently requires `_gcp-dev.yml`; missing it is an error. Reconcile ownership if retired. Keep malformed/missing-required-workflow failures and semantic negative tests; do not globally accept missing files or unknown expressions. |
| `shifter/installation/bundle_gcp.py`, `published_contract/`, installation contract tests | The GCP bundle declares `_gcp-dev.yml` as an owned workflow. If ownership changes, regenerate the current contract with `shifter-config contract export`, then use `contract check`. Preserve frozen contract snapshots and document migration semantics. No hand-edited generated JSON. |
| `scripts/gcp/render_ci_deployment_inputs.py`, its tests, `scripts/bootstrap/preflight.py`, and `tests/test_preflight.py` | CI-specific projection and prerequisite/doc parity can outlive a deleted workflow. Separate those consumers from shared operator preflight; do not remove shared checks or retain a broken CI contract by accident. |
| `platform/terraform/gcp/global/{cicd-oidc,github-runner}`, identity modules, foundation CLI | Workflow retirement does not authorize destroying live runners, state, identities, or buckets. Build/validate federation and operator impersonation remain independent consumers. Removing deploy tuples must not remove their grants. |
| ADR-003/004/037/069/070/073, `docs/adr/index.yaml`, ADR enforcement reference | Record the chosen lifecycle and caller ownership without weakening supply chain, trust, or CI controls. Change guardrail documentation with any guardrail changes; do not use a blanket exception. |
| `docs/dev/gcp-ci-adapter.md`, `deploy-secrets.md`, bootstrap README, deployment/runner handbooks, `docs/index.md`, `AGENTS.md`, `.claude/skills/gcp-*`, requirement links | Keep maintained visible and hidden guidance aligned with the supported path. The CI adapter page contains stale stand-up instructions despite its unavailable-path warning. Historical designs need status/context rather than wholesale deletion. Repair live traceability to removed files without inventing requirements. |
| Operator host, Actions runner, Terraform providers/backends, cloud IAM, private cluster, registry, Helm, and running workloads | These consumers validate or expose the same artifact outside its source file. Local checks do not establish live policy activation, credential cleanup, cloud permissions, or deployment qualification. |

## Extensibility and non-goals

The extension seam is the existing command input: an external bundle source,
validated deployment ID/backend, immutable release reference, and configured trust.
A second deployment must require data changes, not another branch, workflow,
tenant allowlist in product code, or committed Terraform root.
If Actions remains, its deployment ID, Environment, runner, trust tuple, and
lock identity must come from one validated authorized binding.
Do not infer one from a tenant branch name or accept arbitrary independent strings.
Image-build identities and lifecycle purposes remain closed capability policy,
not tenant-defined executable instructions.

This preflight does not select the final keep/remove outcome, edit workflow or
runtime code, amend accepted ADR decisions, publish metadata, or mutate deployments.
Issue #2672 needs a proportionate decision record, not a new provisioning feature.
There is no need for a new controller, schema family, exception hierarchy,
workflow engine, persistence layer, telemetry service, or multi-cloud base class.
Do not restore retired tenants, AWS GitHub trust, mutable image tags, public
cluster endpoints, private scenario material, or duplicated shell deploy logic.
No live destruction, credential revocation, state migration, runner enrollment,
new hosting, or data transfer follows from recording a decision.

## Verification boundaries

For eventual delivery, reuse `test_deploy_workflow.py`, `test_release_workflow.py`,
bootstrap deploy/input/process/identity/release-gate/preflight tests, CI adapter
tests, installation contract/runtime tests, and native Terraform trust tests.
Changed security guards need positive and negative cases, including malformed
configuration, wrong source/identity, missing scan, and unsafe runner exposure.
Mutation checks should demonstrate that changed security predicates fail when weakened.
Retention also needs evidence for the external bundle, strict parsing, cross-caller
serialization, failure cleanup, and release-bound scan/tooling behavior.
These are contract evidence requirements, not authorization for live trials.

Architecture delivery requires `python3 scripts/adr_guard/adr_guard.py --all --level ci`.
Workflow changes also require `actionlint`; Terraform changes require the configured
TFLint checks; chart changes require the documented Helm, kube-linter, and kubeconform checks.
Use the existing explicit-path Vale and STE checks for changed prose.
Review Diataxis purpose and technical meaning separately from automated writing checks.
