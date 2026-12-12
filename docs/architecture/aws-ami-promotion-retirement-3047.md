# AWS AMI promotion retirement boundary (#3047)

Status: architecture preflight 2026-12-11, updated 2026-12-12 for the `build_ami` decision. Source baseline: `52ccfc87a`.
Scope: [issue #3047](https://github.com/OpenRAE/bigrae/issues/3047).
This explanation records design constraints, not implementation or cloud acceptance.

## Decision and current state

Retire the remaining GitHub Actions AMI promotion surface and the AMI build tool.
[Issue #2672](https://github.com/OpenRAE/bigrae/issues/2672) confirms retirement of tenant deployment through GitHub Actions on AWS and GCP.
[ADR-073](../adr/073-github-less-aws-deployment.md) already retires the AWS Packer workflows.
Cross-account AMI promotion has no supported GitHub Actions path under that decision.
The implementation must record this decision on #3047 through the existing issue workflow.

The issue's file inventory predates the current checkout:

| Surface | State at this baseline |
| --- | --- |
| `.github/workflows/packer.yml`, `packer-promote.yml` | Already deleted by commit `f6ea9533f` (#3070, implementing #2573). |
| `scripts/ami.sh`, `shifter/packer/scripts/bake/resolve-dc-ami.sh` | Already deleted in that commit. Do not recreate them to follow the issue's older preservation instruction. |
| `docs/dev/aws-ami-seeding-runbook.md`, `PROMOTE_WORKFLOW` in Packer tests | Already absent. Current AMI and CI/CD references describe operator deployment. |
| `mcp/ops/tools/images.js` | Still registers `promote_ami` and `build_ami`. Both dispatch absent workflows. |
| `.shifter.yaml` | Still requires approval for `promote_ami` through `mcp_ops.apex_operations`. |
| MCP tests, constants, security reference | Still describe promotion as an available capability. |

The deleted files were also read in full at `f6ea9533f^` to establish their former responsibilities.
Historical behavior does not override the accepted retirement decision.

AWS guest AMIs still exist as a supported input, independent of workflow promotion.
Operators build them, record IDs in `range-images.json`, and use `deploy.py aws-config` and `aws-deploy`.
The range Terraform root owns `/shifter/ami/<role>`; the provisioner still reads those pointers.
Do not delete this state, its consumer, or the active image qualification scripts.

## Cross-cutting boundaries and canonical owners

| Layer | Incumbents and required property |
| --- | --- |
| MCP composition and discovery | `mcp/ops/index.js::registerAllOpsTools`, `tools/images.js`, and `policy.js::registerTool` own registration. Preserve `mcp/shared/tool-schema-dialect.js` normalization at the live SDK boundary. Both AMI tools disappear as descriptors and as direct, `plan_`, and `execute_` names. No compatibility descriptor or handler that only refuses calls. |
| Request validation | `mcp/ops/schemas.js` owns `GceImageTypeSchema` and `SafePath`. Remove `AmiTypeSchema`, `BASE_AMI_TYPES`, and the local Zod use in `images.js`. No copied enum, parser, or DTO. |
| Policy parsing and startup | `policy-config.js::loadPolicy/parsePolicy` owns nested Zod shapes and ADR-014 semantic invariants. Remove the concrete promotion approval rule with the descriptor. `policy-gates.js::validateApexCoverage` otherwise fails startup in every profile, including profiles that hide mutations. Keep the validator and unrelated rules. |
| Configuration compatibility | Runtime selects `.bigrae.yaml`, with `.shifter.yaml` fallback and equality checks when both exist. Only `.shifter.yaml` exists here. Preserve conflict rejection and `BIGRAE_OPS_PROFILE` / `SHIFTER_OPS_PROFILE` resolution. An operator policy retaining the removed approval rule needs that rule removed; do not silently ignore unknown descriptors. |
| Authorization and execution gates | Preserve class/profile selection, production confirmation, two-phase replay, rate caps, idempotency, approval, secret handles, and untrusted-input gates in the existing policy modules. Removing one capability does not justify changing `infra_mutation` defaults or bypassing the wrapper for surviving image tools. |
| GitHub dispatch identity and ref validation | `github-actions.js`, `lib.js::resolveGithubRepo`, and `resolveProtectedImageRef` remain authoritative. Remove `triggerAmiWorkflow` and `PROMOTE_AMI_REF`. `triggerGceImageWorkflow` is the only consumer of the protected-ref gate, so its helper and constants get image-neutral names (`DEFAULT_IMAGE_REF`, `PROTECTED_IMAGE_REFS`). Keep the `dev`/`main` values and their tests. |
| Credentials and host execution | `lib.js::ghExec` and `buildGhWorkflowRunArgs` keep literal argv, bounded subprocess execution, and tokens in the child environment. Keep `GH_REPO` or the clone's configured default, with failure when neither exists. No hardcoded repository, token argv, shell interpolation, credential lookup during import, or new subprocess wrapper. |
| Errors and observability | `respond.js::ok/err`, `PolicyError`, `policy-audit.js`, and `audit.js` remain canonical. Preserve MCP `content`/`isError`, sanitized arguments, duration, and plan correlation. `err` exposes `e.message`; audit redaction does not sanitize dependency stderr or error responses. Add no raw config/token diagnostics, exception hierarchy, or retirement error envelope. |
| Cloud authority | `platform/terraform/global/iam/deploy-role.tf` retains operator-only trust under ADR-073. No workflow, second-account role, GitHub secret, AMI/snapshot sharing permission, or cloud mutation is required. Source deletion alone proves nothing about installed IAM, shared snapshots, or existing image permissions. |
| Installation input and persistence | `scripts/bootstrap/aws_inputs.py::parse_range_images`, `installation.loader.load_root_config`, and `settings_aws.py` own bundle/config admission. `aws_terraform.py` projects `range_ami_ids`; the range root validates its closed role/AMI shapes and writes SSM. `range_terraform/ami.py::get_ami_id` remains the runtime reader. No second registry, direct SSM publisher, database migration, or state migration. |
| Runtime environment shapes | `aws_rollout.py::_validated_runtime_env`, `installation/runtime_inventory_aws.py`, and `platform/terraform/modules/portal/eks-provisioner-env` remain owners. No environment key or binding changes. Preserve string-map checks, required-key checks, renderer-owned keys, and secret-reference/value separation. |
| Kubernetes and application boundaries | Keep `engine/ecs/_env.py`, `shared/cloud/sensitive_env.py`, and `shared/cloud/kubernetes/_job_manifest.py` under `shifter/shifter_platform`. Preserve chart `values.schema.json` and `templates/validatingadmissionpolicy-provisioner-jobs.yaml`. No new literal secret, `envFrom`, Job, RBAC, controller, service, repository, or application API is needed. |
| Workflow and quality ownership | `.github/quality-path-filters.yaml`, `_quality.yml`, `.pre-commit-config.yaml`, and `docs/adr/index.yaml` own existing gates. Keep the MCP ops and Packer lint/security/test lanes and their thresholds. Do not change routing merely because the promotion workflow is already absent. |

Paths beginning `installation` are under `shifter/installation`.
The bootstrap and runtime rows describe retained downstream contracts, not additional files to edit.
Operator MCP policy and the deployment bundle's `bigrae.yaml` are separate contracts.

## Concept and dependency guardrails

AMI cross-account promotion, Active Directory domain-controller promotion, and GCE image publication are different operations.
Keep `dc-prebaked.pkr.hcl`, its bake scripts, its tests, and the requirement for an already-promoted DC.
Deleting every occurrence of “promote” would damage that contract.
Keep `base-image-verify.sh` and its fresh-boot, reboot, SSM/DNS, IMDSv2, and cleanup coverage.
`TestBaseImageValidationGate` still tests that script; it is not solely a deleted workflow test.

`build_ami` also dispatches an absent workflow at this baseline.
The user decided to remove it in #3047; ADR-073 makes AMI builds an operator task.
Do not restore `packer.yml` or add a replacement AWS build service.
Keep the shared dispatch helpers that GCE image builds use.

This decision supersedes promotion-retention wording in the #3051 preflight and workflow-preservation wording in the older #2556 preflight.
Their surviving security requirements still apply to supported paths.
Current references include MCP `SECURITY.md`, comments in `lib.js` and `github-actions.js`, and the promotion-labeled enum test in `lib.test.js`.
Correct capability claims without removing shared behavior tests.
Generated `CHANGELOG.md`, frozen published-contract snapshots, and deprecated historical records are not active dispatch consumers.
Do not rewrite them to obtain a repository-wide zero-match search.

## Extension seams and verification boundaries

New AWS deployments vary through the external bundle, validated environment/region, operator AWS profile, and existing image-role mapping.
Do not require a repository edit per deployment or infer an account from `dev`/`prod`.
The current bundle admits only `kali`, `ubuntu`, `windows`, and `dc`; AMI syntax alone proves neither ownership nor image readiness.
Runtime support for a custom `ami_key` does not admit arbitrary bundle roles.
Future image-role changes must evolve `parse_range_images` and the Terraform variable contract together, not bypass them with a generic string map.
This retirement needs no new parameter or abstraction.

Existing `registerImagesTools(ctx, deps)` and dispatch helpers are the seams for testing surviving image tools.
GCE workflow inputs remain parameterized through `inputs`; keep `image_type` distinct from AWS `ami_type`.
Preserve `dev`/`main` validation, repository selection, and child-environment token handling.

Use the real registration and policy path in `mcp/ops/tool-surface.test.js` for all three profiles.
Prove that the direct and generated names of both AMI tools are absent and that startup still succeeds with the shipped policy.
Keep unknown-approval-rule rejection and surviving termination/approval/production gates.
Use existing `github-actions.test.js` and `lib.test.js` for retained dispatch boundaries.
Tests must use fake runners and temporary audit paths, never real GitHub dispatch, AWS calls, or the operator audit file.
Removing a protected-ref check, restoring a promotion registration, or leaving its approval rule must make the corresponding tests fail.

Implementation verification includes MCP `npm test` and `npm run lint`, relevant Packer tests if edited, and explicit-path prose checks.
Run `python3 scripts/adr_guard/adr_guard.py --all --level ci` for architecture and guardrail changes.
Workflow edits additionally require `actionlint`; Terraform/chart edits are unnecessary for this retirement.
Static checks establish no live image qualification or IAM cleanup.

Non-goals are replacement workflows, operator build automation, image copying, image patching, permission revocation, credential rotation, and tenant deployment.
Do not change portal authentication, RAES/adapters, runtime image selection, secret stores, private pack content, or release publication.
