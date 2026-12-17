# Unused Terraform declarations and outputs (#3055)

Status: architecture preflight, 2026-12-11. Baseline: `52ccfc87a`.

This explanation constrains [issue #3055](https://github.com/OpenRAE/bigrae/issues/3055) before implementation.
It records removal boundaries, not completed cleanup or live validation.
ADR-004-R2 owns Terraform lint and validation. No new ADR, schema, or enforcement framework is needed.

## Removal boundary

Remove unused declarations and their exclusive inputs, while preserving managed resources and supported deployment contracts.
An unread module output is an interface candidate, not evidence that its resource, input, or provider is unused.
Resolve each module call's `source` before attributing an output reader.
The same output name can belong to unrelated modules.

The issue inventory predates these changes:

- AWS roots now live at `platform/terraform/environments/aws/{core,range,portal,eks}` under ADR-073.
  The former dev/prod roots and AWS `modules/github-runner-network` are absent.
- `django_secret_key_ci` and RDS output `db_credentials_secret_name` are absent.
  EKS still creates the real Django secret in `modules/portal/eks/app_secrets.tf`.
- The GCP root still declares two bootstrap credential variables, but its comment describes an obsolete credential path.
  The current path uses `settings.operator_bootstrap` and `gcp_inputs.resolve_operator_password`.

Treat the issue's counts as historical evidence, not deletion targets.
Check callers, test variable blocks, examples, renderers, workflows, hidden guidance, and operator procedures in this repository.
After output removal, another local or data source can become unused.
Re-evaluate declarations until the enabled lint rules pass; do not delete resources to reach that result.

Keep these listed outputs because current test assertions read them:

| Module output | Existing reader |
| --- | --- |
| `gcp/modules/gcs-cmek.key_ring_location` | `gcp/modules/raes-package-storage/tests/main.tftest.hcl`, both regional and multi-region location assertions |
| `gcp/modules/project-audit-config.enabled_log_types` | `gcp/global/cicd-oidc/github_less.tftest.hcl`, deployment-config audit assertion |
| `gcp/modules/vpn-pool.subnetwork_name` and `.nat_router_name` | `gcp/modules/vpn-pool/tests/main.tftest.hcl`, public output contract assertion |
| `modules/s3-access-logs.source_bucket_names` | `modules/portal/eks/tests/security.tftest.hcl`, signed Lambda artifact access-log assertion |

Paths in this table are relative to `platform/terraform/`.
Record these exceptions and any additional verified operator reader in the issue, as its acceptance criteria require.
Do not delete or rewrite a meaningful assertion solely to classify its output as unread.
An output name inside a checker fixture or accepted-expression list is not proof of a deployed module reader.
For example, `check_portal_target_sg_sources` names `module.vpc.alb_ingress_subnet_cidrs` as an allowed security expression.
Preserve the checker's security policy; that vocabulary alone does not establish a live caller.

## Cross-cutting layers

```mermaid
flowchart LR
  bundle[Operator deployment bundle] --> inputs[Existing deployment input checks]
  config[Installation configuration] --> loader[Installation loader and backend validation]
  loader --> projection[Existing configuration projections]
  inputs --> vars[Private Terraform variable files]
  projection --> vars
  vars --> tf[Terraform under selected cloud identity]
  source[Reviewed modules and locked providers] --> tf
  tf --> outputs[Terraform output JSON]
  outputs --> runtime[Existing runtime renderers and Helm chart]
  secrets[Secret Manager or explicit password environment] --> operator[Existing operator bootstrap]
```

Operator data crosses input validation before tool execution; the selected purpose identity controls the cloud boundary.
The operator password stays on its separate bootstrap path, outside Terraform and the runtime environment projection.

| Layer and canonical owner | Required design behavior |
| --- | --- |
| Installation input shape: `shifter/installation/{loader,schema,registry}.py`, backend bundles and settings models | Preserve duplicate-YAML-key rejection, closed settings, secret-reference shapes, and backend validation. A retired Terraform input does not imply removal of an installation setting or runtime binding. No replacement settings dictionary or schema. |
| Deployment bundles: `scripts/bootstrap/{gcp_inputs,aws_inputs}.py` | Keep validated deployment, region, environment, object-size, and JSON-object boundaries. Retire only values that feed removed inputs. AWS deliberately shares one var file across roots; do not reject all keys absent from one root. |
| GCP bridge: `gcp_terraform.py`, `installation/render.py`, `settings_gcp_deploy.py` | Preserve operator-file precedence, normalized root-config projections, command-owned overrides, and `validate_gcp_control_plane_security_inputs`. Public hostname, managed TLS, and RFC1918 authorized-network checks remain mandatory. No second HCL renderer or security validator. |
| Authentication and authority: `gcp_identity.py`, `aws_deploy.py`, foundational IAM/WIF modules | Keep purpose identity selection, provider/backend impersonation, AWS profile selection, and existing trust conditions. Remove only `local.federated_subjects`; retain the live `purpose_subjects` map and purpose-specific policy. Bootstrap application credentials do not authenticate the Terraform operator. |
| Secret transport and host exposure: `gcp_inputs.py`, `gcp_process.py`, `bootstrap_core.py` | Reuse private directories/files, fixed argv, explicit child environments, and sensitive command handling. Credentials must not enter `-var=...`, shell interpolation, logs, or diagnostics. Log redaction does not hide process argv from the OS. |
| Output and runtime shape: `scripts/gcp/render_runtime_env.py`, `gcp_control_plane.py`, `aws_rollout.py`, `installation/runtime_inventory*.py` | Preserve the Terraform JSON envelope, `value` types, required keys, native-identity checks, and secret-reference grammar. Keep chart runtime environment keys, process-role parity, and entrypoint hydration unchanged. Remove the diagnostic `provisioner_env_keys` output without changing `runtime_env` or its sensitivity. |
| IAM and infrastructure policy: `scripts/check_tf_*`, `check_portal_target_sg_sources`, `.checkov.yaml` | Preserve KMS service conditions, least-privilege scope, RDS IAM authentication/CA checks, network boundaries, and blocking Checkov. Removing the unused provisioner CMK argument does not remove its live KMS grants. Keep the existing guard fixtures and accepted input-name vocabulary. |
| Source secret checks: `.gitleaks.toml`, ADR guard `_secret_hygiene_tfvars.py`, generated-artifact guards | Preserve committed-secret checks and plan/state exclusions. These checks do not establish that operator-owned bundles or inherited `TF_VAR_*` values are safe. Use synthetic test values; never copy live credentials into fixtures or evidence. |
| Errors and observations: `DeploymentInputError`, `GcpCommandError`, `TerraformStepError`, existing runner logging | Use existing error classes and CLI handling. Report retired key names and paths, never credential values, raw config, or secret-bearing Terraform output. Keep native lint failures and nonzero tool exits; no new exception hierarchy, telemetry, audit store, or success fallback. |
| State and dependency ownership: Terraform backends, `.terraform.lock.hcl`, `validation-inventory.yaml` | Preserve root paths, state keys, addresses, imports, moved blocks, and backend authentication. Remove declarations without state surgery. Provider metadata follows the complete module graph, not direct resource references in a root. |
| Workflow and quality ownership: `.tflint.hcl`, `.github/quality-path-filters.yaml`, `_quality.yml`, `.pre-commit-config.yaml` | Enable the existing unused-declaration rule in the canonical config. Preserve local-module traversal, blocking exits, plugin pins/signature policy, and existing Terraform quality routing. Update ADR-004-R2 and its enforcement reference with the actual policy change. No second lint job or custom unused-output scanner. |

Application HTTP authentication, controllers, DTOs, services, repositories, SQL persistence, and API error envelopes need no changes.
Their boundary is satisfied by adding no application input or endpoint.
Do not import application internals into Terraform tooling.
Runtime environment manifests and application error/logging contracts remain unchanged.

`platform/charts/shifter/values.schema.json` restricts `runtimeEnv` names and permits only string, number, or boolean values.
Root-config `secrets` entries remain reference strings; do not substitute structured bindings or secret payloads into either surface.
Platform parsing remains in `config/_runtime_env.py`, with bindings recorded by `_env_manifest.py` and `env-manifest.json`.
These paths are under `shifter/shifter_platform/`.

Relevant IaC incumbents include `check_tf_kms_secrets_grant`, `check_tf_rds_security`, and `check_tf_gcp_wif_trust` under `scripts/`.
Keep IAM scope/naming guards, `check_tf_gcp_iam_resource_scope`, and `check_checkov_invocation_parity` in their existing CI paths.
AWS/GCP runtime role parity tests already live in `shifter/shifter_platform/tests/shared/cloud/`.
Reuse them and `shifter/installation/tests/test_runtime_inventory.py` if a removed input affects environment assembly.

### Credential retirement

`gcp_terraform.COMMAND_OWNED_KEYS` still contains both retired bootstrap credential names.
It only detects assignments and warns; it neither filters nor rejects operator values.
`render_var_files` copies operator Terraform values, and the AWS writer also forwards bundle values.
Deleting a variable or a warning-list entry alone does not stop stale credentials reaching Terraform.

Remove repository-owned setters and document migration of operator-owned bundles and `TF_VAR_*` settings.
Retired credential assignments must fail at the existing deployment-input boundary before Terraform receives them.
Use a narrow key-name check and `DeploymentInputError`, with the existing JSON/HCL input helpers.
Do not create a general Terraform schema validator, silently discard unrelated settings, or retain dummy secret variables.
The existing HCL assignment helper is not a general HCL parser; do not extend it into one.
Check supported comments and multiline assignments without evaluating or printing their values.

Keep `GcpOperatorBootstrapSettings`, its versionless Secret Manager reference grammar, and the explicit password-environment option.
`resolve_operator_password` reads the value in memory and marks the Secret Manager command sensitive.
The runner's `sensitive` flag suppresses captured failure streams; it does not protect argv or uncaptured output.
Do not move that password into Terraform, root-config plaintext, runtime values, or a new secret store.
Remove stale credential-path prose without restoring the retired `local.auto.tfvars` credential reader.

Variable deletion does not erase historical plans, state versions, logs, or credentials.
History cleanup and credential rotation require their own authorized operational scope.

The plaintext-tfvars ADR guard currently scans HCL `.tfvars` under AWS environment/global paths.
It does not scan GCP paths or `.tfvars.json`; a passing guard cannot prove credential retirement from those inputs.
Preserve its existing scope here and check removal at the deployment-input boundary.

### Provider and resource safety

The GCP root's `archive`, `random`, and `time` declarations appear locally unused, but child modules still use those providers.
Examples include Identity Platform function packaging, portal/Cloud SQL secrets, and the Artifact Registry service-agent wait.
AWS Cognito and rotation modules still use `archive`.
Removing a root declaration does not justify deleting those providers from the lockfile or validation inventory.
Preserve resolved versions and checksums; do not use `init -upgrade` for this cleanup.
Review any constraint-metadata refresh separately from provider selection changes.

`scripts/check_tf_roots/check_tf_roots.py` requires exact agreement between each inventory provider set and its root lockfile.
Its matrix validates consuming roots, which validate reusable modules transitively.
Use that inventory and its toolchain profiles rather than a new root list or the workstation's default Terraform version.
`terraform_unused_required_providers` and `terraform_unused_declarations` are distinct rules.
Keep required-version/provider policy otherwise unchanged; TFLint does not enforce unread outputs.

Remove only the inert RDS `prevent_destroy` input and its callers.
Keep the real `deletion_protection`, snapshot settings, and explicit teardown controls.
Similarly, unused module `environment`, `aws_region`, or `log_level` arguments do not make those concepts globally unused.
Keep root environment scoping, tags, IAM conditions, runtime configuration, and live log retention.
Output deletion must preserve remaining output dependencies and sensitivity markers.
Do not remove SSM publications, AMI lookups with live readers, logging resources, audit configuration, or encryption resources.

## Verification and extension seam

Use the existing Terraform formatting, recursive TFLint, backendless locked validation, and mock-provider contract-test entrypoints.
The CI matrix and `validation-inventory.yaml` own root selection and toolchain versions.
Retained assertions above remain contract evidence; existing negative tests protect malformed inputs and security policy.
If input-boundary rejection changes, verify that synthetic retired credentials never reach the runner or its error text.
Use the existing recording runner and input tests, including malformed JSON and unchanged active operator bootstrap.
No production code changes occur in this preflight, so there is no code mutation test to run here.

The implementation must run the full ADR guard and the Terraform checks required by `AGENTS.md`.
Any workflow change also requires `actionlint`; documentation uses explicit-path Vale and STE checks.
Static checks cannot prove a live no-op plan.
Live-root plans need the existing operator workflow, approved deployment values, correct identities, and locked providers.
Report managed resource drift, replacement, or destruction as a failed no-change acceptance check.
Distinguish data-source/state-output bookkeeping from managed resource actions; exit status alone is insufficient evidence.

Do not apply, run `terraform refresh`, import, migrate backends, or disable protections merely to prove this cleanup.
Saved plans and JSON plan output can contain secrets despite `sensitive` markings; keep them private and out of repository artifacts.

The extension seam already exists: explicit module inputs/outputs and parameterized roots selected by inventory toolchain profiles.
Keep environment, project/account, region, and backend identity deployment-owned rather than fixing them to dev/prod literals.
A future operator output can be added to its owning module with a named reader and a contract assertion.
No output registry, compatibility DTO, generic configuration framework, or cloud-specific workflow fork is needed.

Non-goals are resource retirement, IAM redesign, provider upgrades, credential-system changes, root consolidation, and runtime schema changes.
This preflight does not run credentialed plans, access operator bundles, alter state, publish records, or implement the cleanup.
At this baseline, the local TFLint attempt failed during plugin startup; it did not confirm the issue's declaration count.
