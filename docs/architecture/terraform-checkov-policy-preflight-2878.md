# Terraform Checkov policy preflight (#2878)

Status: pre-implementation guidance. Date: 2026-12-16.

This explanation constrains issue #2878; it is not an implementation plan.
The inspected revision is `abd6a52551e31e6d51d757190d12a0176be6d4ba`.
The issue requires blocking Checkov custom policies without weaker rules.
ADR-004, ADR-008, ADR-020, ADR-039, ADR-064, ADR-069, and ADR-070 remain authoritative.
No additional policy framework or exception hierarchy is needed.

This note records the rule inventory at the inspected revision.
The implementation later removed the legacy AWS range module and some provisioner IAM grants.
The [design](terraform-checkov-policies-design-2878.md#retired-rules) lists the rules that lost their subject.

## Ownership and scope decisions

The current tree has twelve `scripts/check_tf_*` directories, not thirteen.
Eleven contain source security checkers. `check_tf_roots` owns a different contract.
The acceptance language about deleting directories must not delete these two independent responsibilities:

- **Terraform estate validation:** `check_tf_roots` validates `platform/terraform/validation-inventory.yaml` and emits root and contract-test matrices.
  Preserve its schema, `InventoryError`, estate checks, matrix output shapes, and tests under the existing `scripts/terraform` tooling boundary.
  Preserve `terraform-matrix`, `terraform-validate`, and contract-test execution.
  Checkov resource policies do not replace provider lockfile checks, root classification, or backendless Terraform validation.
- **Deployment authorization:** `check_tf_gcp_wif_trust/_resolved_plan.py` is production deployment code.
  `scripts/bootstrap/gcp_foundation.py::_load_plan_check` loads it before apply.
  Its destination belongs with bootstrap, independently of Checkov policy loading.
  Preserve `check_resolved_plan(plan, expected)`, authorized-input derivation, unknown-value rejection, deletion restrictions, and complete binding-set comparison.
  Update the deployer Dockerfile and its Dockerfile-specific ignore allowlist together with any move.
  Preserve checkout and packaged-image behavior, saved-plan byte integrity, and installed-policy readback.
  Do not add Checkov as a deployer runtime dependency.

The remaining migration concerns source policy enforcement, not a change to cloud permissions or trust.
Retire checker-specific steps and tests only when their replacement preserves the behavior below.
`terraform-lint` also owns formatting, TFLint, and unrelated checks; it is not a disposable checker-only job.

## Canonical enforcement boundary

Keep `platform/terraform/.checkov.yaml` as the single Terraform Checkov configuration.
Build on the pinned `security-iac` job in `.github/workflows/_quality.yml` and the existing external-check loader.
Keep the compatibility adapter in `scripts/check_checkov_invocation_parity/compat/immutable_subjects.py` active.
The adapter requires package 3.2.494; the action image tag is 3.2.495.
Do not silently upgrade either, change the adapter grammar, or bypass CKV_GCP_125.

Use Checkov's standard custom-policy interfaces and parsed Terraform definitions.
Prefer declarative attribute/connection checks where they express the entire invariant.
Use focused Python checks for statement semantics or relationships that declarative checks cannot express.
Do not wrap the old regex parser inside a custom policy.
Keep helpers small and limited to repeated parsed-value or IAM-statement operations.
Do not create a second Terraform model, policy language, AST, runner framework, or generic validation service.

Python policies must reuse `ruff.toml` and ADR-012's complexity limit of fifteen.
Their quality owner must run Python lint/security checks and native policy tests, not only Terraform lint.

Policies need stable, unique repository-owned IDs and unique loader filenames.
Keep test modules outside external-check directories, which execute Python during import.
Separate the compatibility adapter's purpose from security-policy decisions, even if both use the same loader.
Do not introduce a second copy of Checkov's enums, results, policy metadata, or reporting schema.

The current Checkov directory is only `platform/terraform/`.
Existing SG and VPN-listener checks also inspect `shifter/engine/provisioner/terraform/modules/range/`.
The replacement must scan those inputs, including newly added range `.tf` files.
Keep the existing platform built-in scan; add bounded provisioner coverage with the same configuration and external policies.
A provisioner invocation may select the applicable custom IDs to avoid incidentally expanding built-in policy scope.
That selection must include every migrated rule applicable to that tree.

Never change the target to the entire repository and then exclude fixtures or unrelated trees by trial and error.

Extend the existing invocation-parity checker to cover both bounded scan targets and required external-check directories.
Its current fixed directory and single external-directory expectation would reject an otherwise valid migration.
Keep target and policy selection explicit at this seam; do not duplicate deployment root inventories.
The next module should need a target or applicability entry, not changes to every policy or a parallel workflow.
Security rules stay fixed policy; deployment-specific IDs, names, and environments remain validated inputs under ADR-069.

## Rules whose meaning must survive

The source functions and their negative tests define the baseline more precisely than checker names or stale workflow comments.
The following inventory identifies separate obligations; one passing check per directory is insufficient.
Existing tests that check effective permission graphs also remain required evidence.

| Current checker suffix | Required policy behavior and boundary |
| --- | --- |
| `sg_cidrs` | Range ingress rejects world-open and literal prefixes broader than /24, malformed CIDRs, and unknown variables. Preserve trusted portal, `each`, and local references. The public VPN variable is allowed only at the audited path, resource, UDP protocol, and 1194 port tuple. Egress remains separate. Cover inline SG ingress and standalone ingress rules. |
| `iam_ec2_scope` | Preserve explicit lifecycle action enumeration, scoped instance ARNs, required ownership tags, and separation from incompatible actions. Cover inline and managed provisioner policies. |
| `iam_elb_scope` | Preserve independent GWLB and VPN NLB namespaces; action-specific resources; request versus resource tags; exact create-action dependencies; required actions; and the separate wildcard Describe statement. CreateListener authorizes its parent NLB. Preserve runtime listener creation tags and the EKS Load Balancer Controller's VPC, cluster-tag, security-group, and exact WAF ACL scopes. |
| `iam_ssm_scope` | SendCommand instance targets require SSM ownership tags. AWS document-only targets have a different authorization contract. Reboot uses EC2 ownership tags. Neither mutable instance target permits an account-wide resource. |
| `iam_ssm_range_scope` | Guest-role parameter permissions cannot wildcard environment or range segments. Preserve scalar/list Resource handling and wildcard action matching. The orchestrator's distinct environment-scoped authority is not guest authority. |
| `iam_role_naming` | Preserve `iam_name_prefix`, deploy attachment allowlists and namespace, attachment cap of six, and policy-size guard of 6144. Preserve EKS/OIDC scope, exact VPN boundary delegation and tamper deny, identity-policy limits, and PassRole service conditions. Preserve the narrow enhanced-monitoring exception and distinguish Deny from Allow. Required canonical resources cannot disappear. |
| `kms_secrets_grant` | Join secret-reading roles to their own attached CMK-decrypt policies. Another role's grant cannot satisfy the requirement. Preserve exact accepted CMK references and Secrets Manager ViaService operators/values. Any wildcard decrypt resource needs a service condition. |
| `rds_security` | IAM DB authentication must be literal true, even if a variable currently evaluates true. CA configuration must be explicit, nonempty, and non-null. CKV_AWS_161/211 alone do not prove this contract. |
| `gcp_runner_network` | Preserve a dedicated custom-mode network, the IAP relay requirement, and rejection of world-open allow ingress. A deny-all firewall and outbound NAT are different concepts. Generic public-IP/SSH checks do not replace runner-specific rules. |
| `gcp_wif_trust` | Preserve exact generic repository/owner/subject/ref/workflow claim composition, issuer, subject derivation, and exact purpose bindings. Preserve default-free trust anchors, closed variable validation, output presence, separate deploy/destroy roles, and narrow build/validate/release-scan authority. Alternate audiences and repository-wide principals remain forbidden. Only build/validate may federate. Named lifecycle impersonation and the build-only builder-VM grant retain their exact boundaries. |
| `gcp_iam_resource_scope` | Preserve workload versus guest identities, predefined/custom roles, member/binding/authoritative-policy forms, local-map and inline iterations, and sibling-file resolution. Preserve the exact dynamic-secret create/lifecycle/read graph, dedicated/legacy project distinction, condition compositions, permission sets, required bindings, and twelve-operator limit. Preserve native SQL/directory duties and the effective bucket/secret permission tests. |

The KMS checker deliberately has limited source shapes and per-file associations.
Do not widen its accepted authority while changing parsing; broader syntax support must retain the same role/key/condition relation.
The old policy-size check measures whitespace-stripped HCL for the entire managed-policy block.
Replacing that with rendered JSON length changes the baseline, despite retaining the number 6144.
Preserve the conservative guard or obtain an explicit decision about an equivalent replacement.

## Parser and policy hazards

**Resource callbacks alone cannot cover all rules.** The current checkers inspect variables, locals, outputs, attachment counts, and missing canonical resources.
A policy that runs only on an existing resource cannot reject deletion of that resource.
Use Checkov's parsed definition or graph context for module-wide obligations and required-resource relationships.
Source-expression rules must inspect the unevaluated parsed expression, not a resolved value that lost its provenance.
This matters for literal RDS booleans, IAM naming seams, trust defaults, and closed IAM-condition compositions.

The exact pinned loader, graph access, variable/output checks, and source-expression retention require native capability verification before retiring any existing check.
This preflight does not establish that every rule fits a `BaseResourceCheck` or a declarative graph check.
If the pinned standard interfaces cannot express an invariant, expose that limitation for a design decision.
Do not hide it with text reparsing, a private scanner monkeypatch, or a passing/unknown result.
The existing immutable-subject adapter is a narrow reviewed exception, not permission for additional vendor patches.

Module evaluation can replace symbolic expressions with values or leave expressions unresolved.
Test raw modules and consuming roots, including repeated module instances, `count`, `for_each`, and sibling-file references.
Retain module source identity when applying the VPN path exception; a temporary module-cache path is not a different exception scope.
Do not share mutable scan state across resources or modules in singleton policy objects.
Do not mistake Checkov's list-wrapped configuration values for Terraform list values.

IAM policy strings, `jsonencode` objects, and policy-document references need their parsed relationships preserved.
Keep action, Effect, Resource, condition operator, key, and value in the same statement.
An approved value plus an unauthorized extra value must fail an exact allowlist.
An unrelated safe statement must not satisfy a dangerous statement's missing condition.
Avoid substring checks, resource-name-only exemptions, and trusting every unknown expression.
Use existing standard IP and action-matching libraries where needed.

## Cross-cutting gates and exposure

| Layer | Incumbent and required treatment |
| --- | --- |
| CI authorization | Keep `security-iac` credential-free with `contents: read`. Repository-supplied Python policies execute code. Do not introduce cloud credentials, secrets, privileged containers, or execution on a credentialed pull-request event. |
| Terraform syntax and configuration | Checkov consumes parsed HCL; backendless Terraform validation, native contract tests, TFLint, provider locks, and the closed validation-inventory schema remain independent. Missing targets, parser failures, or unsupported required shapes must not produce a clean scan. |
| Scanner configuration and loading | Reuse the canonical config, pinned action/image, module-loading behavior, and parity tests. Assert expected policy registration and execution. Duplicate IDs, failed imports, missing plugins, and empty scans must fail; the existing adapter already guards against suppressed loader exceptions. |
| Skips and policy strength | Keep soft-fail disabled and preserve CKV_GCP_125's no-waiver rule. New custom IDs must not make previously mandatory rules bypassable through inline skips, global skip lists, check filters, or `CKV_*` environment overrides. Reuse invocation validation and ADR exception governance; do not add migration waivers to obtain green CI. |
| Path routing and quality ownership | `.github/quality-path-filters.yaml` and `scripts/quality_ownership/contract.py` own the closed routing schema. Policy-only and fixture-only changes must select the blocking policy tests and scans. Reconcile `_quality.yml`, deploy quality-only paths, and skip-tests immunity in `_deploy_workflow_plan_scope.py`. Deleted checker globs cannot remain as stale ownership entries. |
| Host process and secret surface | Source scans need no deployment bundle, token, state, or saved plan. Do not put credentials in argv, environment overrides, fixtures, or logs. Keep subprocess arguments as arrays. Bootstrap moves reuse `bootstrap_core.run_cmd`, its redaction, and existing secret-stdin handling. |
| Environment and binding shapes | No application env-binding or chart schema changes are required. Do not route scanner options through deployment inputs, Kubernetes env bindings, or product DTOs. Terraform trust-variable validation and `gcp_foundation.expected_trust` remain the authority for deployment identity inputs. |
| Errors and observability | Use Checkov result IDs, file/resource locations, evaluated keys, and bounded rule-specific details. A rule failure differs from parser, loader, or invocation failure; both block. Do not dump whole policy dictionaries, plan JSON, inputs, subprocess exceptions, or captured secret output. Preserve bootstrap's existing ValueError boundary and safe diagnostics. No HTTP error envelope or application logger is needed. |
| Persistence and packaging | There is no new database or repository layer. Policies and synthetic fixtures are versioned source; the inventory and lockfiles retain their owners. Bootstrap still verifies the authorized saved plan before apply. Relocation must preserve deployer COPY paths, ignore allowlists, and requirement traceability. |

Keep ADR-004's rule text and enforcement references aligned with the eventual replacement.
ADR-008, ADR-064, ADR-069, ADR README/index evidence, and enforcement documentation also name old checkers.
Requirement links in GEN-002, PLAT-005, and PLAT-2006 must follow moved implementations and tests in the same change.
Keep requirement status meaning unchanged. Preserve unrelated portal-target, GCP module, Trivy, and Kubernetes checks.

## Evidence required for equivalent enforcement

Port the existing positive and negative cases to parsed HCL fixtures and real pinned-scanner execution.
Keep effective-permission assertions independent of the policy's own helper functions.
`check_tf_roots.discover_tf_dirs` inventories every tracked `.tf` directory across the repository, including test directories.
Store synthetic inputs as fixture text or another non-`.tf` suffix and materialize them in temporary directories during tests.
Do not classify deliberately invalid policy fixtures as deployable roots or weaken estate discovery to ignore them.

Mutations must remove required resources/outputs, widen one condition, add an unauthorized value, and split related definitions across files.
Include loader/import failure, duplicate IDs, malformed HCL, empty/missing targets, attempted skips, module path normalization, and unresolved expressions.
Assert the expected policy ID actually ran and failed; a nonzero exit from an unrelated built-in rule proves nothing about parity.
Direct calls with hand-built dictionaries do not prove parser or external-loader behavior.

Native tests must not silently skip because Checkov is absent from the test environment.

The existing `test_immutable_subjects.py` subprocess tests and digest-pinned container probe supply the native-scanner testing pattern.
Use the existing quality jobs rather than a second scanner pipeline.
Keep policy tests blocking even when unrelated application tests are skipped.
Run the complete ADR guard for workflow/architecture changes and actionlint for workflow edits.
Use the existing explicit-path Vale and STE commands for maintained documentation.
Terraform source changes additionally require its stack-native checks; the migration must not weaken current checks to pass.

## Non-goals and remaining uncertainty

This issue does not redesign IAM, introduce new cloud authority, apply Terraform, inspect private deployments, or qualify live permissions.
It does not replace Terraform validation with Checkov or replace saved-plan authorization with a source scan.
It does not migrate Kubernetes policy, change deployment schemas, unify toolchain versions, or add scanner SaaS/upload integration.
Keep private scenario material outside policy fixtures, diagnostics, and public metadata.

The preflight inspected source and callers; Checkov is not installed locally.
Native pinned-scanner parity and full implementation acceptance remain unverified.
The capability and bypass checks above are prerequisites to removing incumbent enforcement, not evidence that the migration already passes.

Checkov's [Python policy reference](https://www.checkov.io/3.Custom%20Policies/Python%20Custom%20Policies.html)
describes standard resource callbacks, result reporting, and external Python loading.
Its [YAML policy reference](https://www.checkov.io/3.Custom%20Policies/YAML%20Custom%20Policies.html)
describes attribute and graph-connection checks.
These rolling references are interface guidance, not proof of capabilities in the repository's pinned scanner.
