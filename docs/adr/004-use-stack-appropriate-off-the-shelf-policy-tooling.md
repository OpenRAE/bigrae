# ADR-004: Use stack-appropriate off-the-shelf policy tooling where it fits

## Status

Accepted.

## Scope

`repository`

## Decision

Prefer mature ecosystem-native enforcement tools for workflows, Terraform,
Python import contracts, and secret scanning, while keeping repo-specific rules
in adr_guard.

## Rules

### ADR-004-R1

GitHub Actions workflows are linted with actionlint. zizmor audits the
workflows, the composite actions, and the Dependabot configuration with the
pedantic persona. .github/zizmor.yml holds its configuration. Every zizmor
finding blocks the workflow-lint CI job.

### ADR-004-R2

Terraform code is linted with TFLint, with `terraform_unused_declarations`
enabled in `.tflint.hcl`, in addition to fmt and validate. Every Terraform
execution root is registered in platform/terraform/validation-inventory.yaml.
The inventory classifies every tracked Terraform directory. For each root, it
gives a validation owner, a named toolchain profile, and declared provider
source addresses. These addresses must agree with the committed lockfile of the
root.

scripts/terraform/validation_inventory.py validates that inventory. It also
emits the pull-request CI matrix in .github/workflows/\_quality.yml. For each
affected root, the matrix runs a credential-free, backendless `terraform init
-backend=false -lockfile=readonly` plus `terraform validate`. The same
inventory drives the credential-free `terraform test` contract-test job. That
job tests every module whose `contract` ships a test, and every root that
declares an optional `test`.

A root test runs with the toolchain profile of the root and with
`-lockfile=readonly` against its committed lockfile. A tracked Terraform
directory that is not classified fails the gate, so a new root cannot merge
without validation ownership.

### ADR-004-R3

Python package import contracts are enforced with import-linter in addition to
repo-specific checks.

### ADR-004-R4

New commits are scanned for secrets with gitleaks.

### ADR-004-R5

Kubernetes manifests are validated with kubeconform and linted with kube-linter
on the rendered Helm chart. The chart (platform/charts/shifter) is the only
Kubernetes renderer (ADR-007, ADR-070). CI (.github/workflows/\_quality.yml)
renders the chart with every supported values file (values.yaml,
values-aws-dev.yaml, values-aws-prod.yaml, values-gcp-dev.yaml,
values-gcp-prod.yaml). The k8s-schema job runs kubeconform -strict with the
default Kubernetes schemas and a CRD catalog pinned to one commit for the GKE
custom resources. The chart-lint-security job runs helm lint and kube-linter on
the same renders. It also runs conftest with the Rego policy in
platform/charts/policy (ADR-006-R2, ADR-006-R3) on each render, and
conftest verify on the policy tests. These jobs catch regressions in the
manifests that actually deploy.

### ADR-004-R6

GCP Terraform is linted with the tflint-ruleset-google plugin.

### ADR-004-R7

Committed Terraform variable files under platform/terraform/environments/ and
platform/terraform/global/ must not assign string literals to secret-bearing
suffixes: password, secret, token, key, credentials, authcode, or pin_value.
Bare authcode and pin_value names are also blocked. Reference an out-of-band
secret store (Secrets Manager, SSM, environment) instead. Backstops gitleaks for
low-entropy committed credentials it ignores.

### ADR-004-R8

Generated and pre-staging sensitive artifacts must not be tracked in source:
Terraform plan outputs under AWS/GCP environment roots, environment-pack build
output under shifter/environment-packs/\<pack>/build/, operator provisioning
state and status/health reports under scripts/, and license/authcode bootstrap
material under temp/bootstrap/. Detection uses generic layout and artifact
names, never private scenario identities. The guardrail fails closed and emits
repo-relative paths only, never contents.

### ADR-004-R9

Tracked \*-secrets.env files under platform/ must contain only comments, blank
lines, empty assignments (KEY=), or a small fixed synthetic-placeholder
allowlist (REPLACE_AT_DEPLOY, CHANGE_ME, PLACEHOLDER, EXAMPLE, plus the matching
bracketed forms \<replace-at-deploy>, \<change-me>, \<placeholder>, \<example>).
The bracketed forms are an explicit fixed set, NOT a \<...> pattern, to prevent
hiding a real credential as \<attacker-known-password>. Real runtime secrets
must flow in at deploy time from GCP Secret Manager, a gitignored local env
file, or a deploy-time Kubernetes Secret. Containment uses git ls-files so
gitignored local-dev files (for example, \*.local.env) are intentionally not scanned.
The parser splits on the first '=' so non-identifier key shapes
(db.password=..., api-token=..., export DB_PASSWORD=...) still flow through the
value check. Inline '# comment' is NOT honored (the env-file format treats '#'
as a comment only at the start of a line). Non-comment lines without '=' are
flagged as malformed. The blocked condition is centralized in
scripts/adr_guard/adr_guard.py; violation messages name the repo-relative path
and the variable name only, never the rejected value. Backstops gitleaks for
low-entropy committed credentials it ignores and prevents reintroduction of the
failure mode resolved by #1207 / #1195.

### ADR-004-R10

Every Terraform module that defines an `aws_iam_role` whose attached
`aws_iam_role_policy` grants `secretsmanager:GetSecretValue` (or any wildcard
that covers it—`secretsmanager:*`, `secretsmanager:Get*`, `*`) on a secret
encrypted with the portal Secrets Manager CMK must also attach a single
`aws_iam_role_policy` statement granting `kms:Decrypt` on that CMK. The grant
must satisfy all three predicates in the SAME IAM Statement: Action covering
`kms:Decrypt`; Resource set to `var.secrets_manager_kms_key_arn` or
`var.secrets_kms_key_arn` (both are accepted module-input names referring to the
portal CMK; preferred) or `"*"` (accepted when the same statement carries the
service condition); Condition `StringEquals` (or `StringLike`) `kms:ViaService =
"secretsmanager.<region>.amazonaws.com"`. Spreading the three predicates across
separate statements does NOT satisfy IAM evaluation. Additionally, any IAM
statement granting `kms:Decrypt` on `Resource="*"` (or `["*"]`) must carry a
`kms:ViaService` condition pinning to some service—unconditioned wildcard
`kms:Decrypt` is too broad. Backstops the silent failure mode resolved by #52
where a fresh Secrets Manager CMK rotation left roles without `kms:Decrypt` and
secrets injection aborted at startup with `AccessDeniedException: Access to KMS
is not allowed`.

The Checkov policies CKV_SHIFTER_60 and CKV_SHIFTER_61 in
`scripts/checkov_policies/shifter_kms_secrets_grant.py` implement the check.
The blocking `security-iac` job in `.github/workflows/_quality.yml` runs them.
The policies apply only to `platform/terraform/modules/provisioner-iam`. That
module is the shared provisioner permission set that is attached to the EKS
provisioner IRSA role. When a new module starts to read portal Secrets Manager
secrets, extend the policy scope to that module.

### ADR-004-R11

Checkov is a blocking gate for first-party Terraform under
`platform/terraform/`. The GitHub Actions security-iac job
(`.github/workflows/_quality.yml`) consumes the canonical config at
`platform/terraform/.checkov.yaml` with external module loading and
soft_fail=false. The local Checkov hook is optional to keep commits fast; if
installed, it must use the same config, directory and blocking policy. CI
invocation validation remains mandatory. Accepted-risk waivers (Checkov
`skip-check` entries in `.checkov.yaml` or inline `# checkov:skip=CKV_X:...`
comments on individual resources) MUST have a matching entry in
`docs/adr/exceptions.yaml` with `rule_id: ADR-004-R11`, owner, reason
(containing the Checkov policy ID), `expires_on`, and the affected `paths`.
`adr_guard.py` rejects expired exceptions, forcing owner re-review. GCP waivers
MUST be placed inline on the exact Terraform resource; global `CKV_GCP_*` and
`CKV2_GCP_*` skip lists are prohibited because they hide unrelated future
resources. Terraform Checkov policy and Kubernetes Checkov policy are separate
surfaces: the `security-k8s` job is a blocking gate since #2558 (`soft_fail:
false`, no `continue-on-error`), with accepted-risk waivers recorded as resource
`checkov.io/skipN` annotations plus matching `docs/adr/exceptions.yaml` entries;
a Kubernetes waiver does NOT justify a Terraform waiver. Since #2571 the
security-k8s job scans the rendered Helm chart for every supported values file,
because the chart is the only Kubernetes renderer (ADR-007). Since #2566 the
`security-trivy-config` job is a blocking gate: it scans every first-party root
with the checksum-pinned Trivy binary and a digest-pinned checks bundle, runs
every root, and fails on any finding. Trivy exceptions use exact-resource
`trivy:ignore` comments, or `.trivyignore-config.yaml` for absence checks, each
with a matching `docs/adr/exceptions.yaml` entry and the same expiry. If non-GCP
rule-level policy grows beyond a flat skip list, centralize it in
`platform/terraform/.checkov.yaml` only—do NOT duplicate skip semantics across
pre-commit args and workflow inputs. Rename amendment (#2555): CI loads a narrow
immutable-subject syntax adapter through the pinned Checkov external-check hook.
It requires package 3.2.494 from the existing action image tag 3.2.495 and the
known vendor repository grammar; incompatible initialization stops the scanner.
Only repository syntax is extended. All CKV_GCP_125 policy decisions remain
active, with native positive/negative and fatal-drift probes in the same
digest-pinned image. CI invocation parity requires the adapter path. No rule
skip or soft-fail exception is added.

The `security-iac` job also loads the Shifter custom Checkov policies from
`scripts/checkov_policies/`. Before the scans, it runs their tests in
`scripts/tests/checkov_policies/`. A second blocking Checkov scan with the same
config and policies covers `shifter/engine/provisioner/terraform/`. Since
#2878, these policies replace the earlier repo-native `scripts/check_tf_*`
Terraform checkers.

### ADR-004-R12

First-party AWS RDS DB instances under
`platform/terraform/modules/portal/rds/main.tf` MUST keep
`iam_database_authentication_enabled = true`. They MUST also set
`ca_cert_identifier` explicitly to a non-empty expression. Checkov covers IAM
authentication through CKV_AWS_161, but CKV_AWS_211 currently passes when the CA
attribute is absent. The Checkov policies CKV_SHIFTER_1 and CKV_SHIFTER_2 in
`scripts/checkov_policies/shifter_rds_security.py` close that gap. The blocking
`security-iac` job in `.github/workflows/_quality.yml` runs them and their tests
in `scripts/tests/checkov_policies/test_rds_security.py`.

### ADR-004-R13

Portal target-service security groups MUST NOT admit ingress from the whole
public subnet tier. Every `aws_security_group_rule` ingress in
`platform/terraform/environments/{dev,prod}/portal/main.tf` whose
`security_group_id` is the Django EC2 SG (`module.ec2.security_group_id`) or the
Guacamole client SG (`module.guacamole.guacamole_client_security_group_id`) MUST
source either from a security-group reference (`source_security_group_id`, the
preferred posture on the inspection-off path) or from the ALB-only
`module.vpc.alb_ingress_subnet_cidrs` output. `module.vpc.public_subnet_cidrs`,
`module.vpc.public_workload_subnet_cidrs`, or any other CIDR source is rejected
because those tiers contain or may contain workloads other than the ALB (the
standalone CTFd instance lives in the public-workload tier). AWS Network
Firewall breaks SG referencing across the routed inspection middlebox, so the
inspected ALB->target path legitimately needs a CIDR rule; scoping it to the
ALB-only tier keeps CTFd fenced off Django:8000 / Guacamole:8080 while
preserving the inspection path. Backstops the #911 NET-2 / #933 segmentation
regression where the CIDR rule was scoped to `public_subnet_cidrs` and gave CTFd
direct L4 reach past the ALB/WAF/`/admin` deny.

The checker is
`scripts/check_portal_target_sg_sources/check_portal_target_sg_sources.py`. A
blocking CI step in `.github/workflows/_quality.yml` runs it. The `Run
Terraform guard tests` step in the same file runs its unit tests.

### ADR-004-R14

Tracked files MUST NOT contain live AWS infrastructure identifiers: 12-digit AWS
account IDs, VPC IDs (`vpc-<hex>`), subnet IDs (`subnet-<hex>`), or Shifter S3
bucket names that are account-ID-suffixed (`shifter-...-<12 digits>`) or
UUID-suffixed infra/state buckets (`shifter-[dev-]infra-<uuid>`); and, in IaC
files (`.tf`/`.tfvars`/`.hcl`) only, globally routable public IPv4 addresses in
code (comments excluded), which are almost always an operator/participant
allow-CIDR—a home/office IP, that is, PII. Public-IP detection uses
`ipaddress.is_global`, so private (RFC1918), loopback, link-local, CGNAT, and
documentation (RFC5737: 192.0.2/198.51.100/203.0.113) ranges pass; a small
in-code allowlist covers well-known public infra constants (Google/Cloudflare
public DNS; GCP load-balancer health-check, IAP, and googleapis VIP ranges).
These are low-entropy but reconnaissance-sensitive in a public repo and are not
caught by gitleaks (which targets high-entropy secrets); this is the
complementary backstop. Detection is by pattern in the centralized
`no-live-cloud-identifiers` check in `scripts/adr_guard/adr_guard.py`, never by
a denylist of real values. The allowlist is a small fixed set of 12-digit runs
that are not Shifter accounts: AWS documentation example account IDs
(123456789012, 111122223333), the all-zero placeholder, and public AMI-publisher
account IDs (Canonical 099720109477, Debian 136693071363, OffSec/Kali
679593333241). Placeholder and example forms (`vpc-xxxxxxxx`,
`<your-account-id>`) are not matched because the patterns require hex / 12
literal digits, so there is no universal `<...>` wildcard a real value can hide
behind. Real values that MUST stay committed are cleared via scoped
`docs/adr/exceptions.yaml` entries with `rule_id: ADR-004-R14`, owner, reason,
`expires_on`, and `paths`: S3 backend/state buckets read directly by `terraform
init` (`*.s3.tfbackend`, the remote-state data sources in
`platform/terraform/environments/*/portal/main.tf`, and the operational
state-bucket map in `mcp/ops/index.js`), and synthetic 12-digit PAN firewall
serial-number fixtures in `shifter/engine/provisioner/tests/test_main.py`.
`.lock` files and binary assets are skipped. Violation messages name the
repo-relative path, line, and identifier kind only—never the value. Dependency
lock files and binary assets are not scanned. The check runs at the `fast` and
`ci` levels and is wired into `.github/workflows/_quality.yml` as a blocking CI
guard. Closes the #911 SEC-2 / NET-10 / DP-7 identifier-strip gap and blocks
reintroduction.

### ADR-004-R15

Committed Terraform under `platform/terraform/` must not ship operational
placeholders in `.tf` sources: hardcoded `YOUR_EMAIL@example.com` budget-alert
recipients, `subscriber_email_addresses` literals pointing at `@example.com`, or
a managed `AdministratorAccess` attachment on the AWS deploy role in
`platform/terraform/global/iam/deploy-role.tf`. Real alert recipients belong in
the deployment bundle's `terraform.tfvars.json` (ADR-073); deploy-role
permissions stay on scoped policies. Enforced by
`no-terraform-operational-placeholders` and `github-oidc-no-admin-access` in
`scripts/adr_guard/adr_guard.py` at the `fast` and `ci` levels.

### ADR-004-R16

Mission Control runtime code MUST NOT contain hardcoded CTF challenge flag
literals. The `no-mission-control-flag-literals` check in
`scripts/adr_guard/adr_guard.py` scans the
`shifter/shifter_platform/mission_control/` package (all runtime; its tests live
under `shifter/shifter_platform/tests/mission_control/`, outside scope) and the
`shifter/shifter_platform/templates/mission_control/` template tree (covering
inline `<script>` JavaScript) for answer-shaped `FLAG{...}` literals
(case-insensitive). Detection is by pattern, never by a denylist of real values.
Format-hint placeholders that describe the answer shape rather than carry one
are intentionally NOT flagged: an empty body (`FLAG{}`), the ellipsis form
(`FLAG{...}`), and angle-bracket templates (`FLAG{<16-hex>}`). The path scope
deliberately excludes tests, docs, the native `ctf` app
(`CTFChallenge`/`CTFFlag` and `ctf.services`/templates, where `FLAG{...}` is a
documented format hint), and environment packs under
`shifter/environment-packs/`, where flags are legitimate challenge content.
Challenge answers belong to the CTF/CTFd content domain, not the Mission Control
application path. CTF flags are low-entropy and are not caught by gitleaks
(which targets high-entropy secrets); this is the complementary repo-specific
backstop. Violation messages name the repo-relative path and line only—never
the matched value. The check runs at the `fast` and `ci` levels via the existing
`python3 scripts/adr_guard/adr_guard.py --all --level ci` invocation in
pre-commit and `.github/workflows/_quality.yml`. Closes the #560 regression gap
(the `box_info` literal-flag map removed during the mission_control views
package split) and blocks reintroduction.

### ADR-004-R17

The shared range \*guest\* instance role (`aws_iam_role.range_instance` in
`platform/terraform/modules/range/vpc/iam.tf`) MUST NOT be granted SSM Parameter
Store access on a Resource that wildcards across the environment or range
segment. Specifically, any `aws_iam_role_policy`/`aws_iam_policy` attached to a
range-instance role whose statement carries an SSM parameter action
(`ssm:PutParameter`/`GetParameter`/`GetParameters`/`GetParametersByPath`/`GetParameterHistory`/`DeleteParameter`/`DeleteParameters`/`LabelParameterVersion`,
or a wildcard such as `ssm:*`/`ssm:Get*` covering them) MUST NOT use a Resource
matching `parameter/shifter/*/range/...` (environment wildcard),
`parameter/shifter/<env>/range/*` that is not bound to a concrete
`${var.range_id}`/`${range_id}` token (range wildcard), or a full `*` Resource
(which covers every environment and range). The checker is fail-closed for the
all-wildcard shapes: a full wildcard `Action = "*"` is treated as granting SSM
parameter access, and a full wildcard `Resource = "*"` is a violation, so a
broad statement cannot slip past by omitting the literal `ssm:` action or
`parameter/shifter` ARN.

A grant that is bound to one range,
`parameter/shifter/<env>/range/${var.range_id}/*`, is allowed. The provisioner
role in `platform/terraform/modules/provisioner-iam/main.tf` holds no Parameter
Store grant. Guests of the native EC2 backend have no instance profile. The
provisioner supplies their credentials over the pinned management SSH channel.
A direct grant on the guest role is thus both over-broad and unnecessary.

This rule backstops the cross-tenant credential-access exposure that #1178
resolved, and it blocks reintroduction. Before #1178, the role granted SSM
Put, Get, and Delete on `parameter/shifter/*/range/*`, across every
environment and range. The Checkov policy CKV_SHIFTER_50 in
`scripts/checkov_policies/shifter_iam_ssm_range_scope.py` implements the check.
The blocking `security-iac` job in `.github/workflows/_quality.yml` runs it.
The policy inspects each `aws_iam_policy` and `aws_iam_role_policy` whose name
or policy text contains `range_instance`, in all scanned Terraform.

### ADR-004-R18

The AWS deploy role in `platform/terraform/global/iam/deploy-role.tf` MUST keep
its managed-policy attachments consolidated by AWS service category and at or
below 6 `aws_iam_role_policy_attachment` resources, preserving headroom under
AWS's hard limit of 10 managed policies per role. A new AWS service surface MUST
be added by extending one of the existing category policies (`compute`,
`networking`, `data`, `security`, `management`), not by adding another
attachment. The Checkov policy CKV_SHIFTER_204 in
`scripts/checkov_policies/shifter_iam_role_naming.py` (`OIDC_ATTACHMENT_CAP`)
enforces the cap in the blocking `security-iac` job. CKV_SHIFTER_203 in the
same file keeps the deploy-role naming seam (`role/shifter-*`), the
`iam:AttachRolePolicy` `iam:PolicyArn` allowlist, and the `iam_scoped` policy
scope. Consolidation moves IAM statements between category policies without broadening scopes or
conditions; the migration uses `moved` blocks so existing environments replace
attachment addresses in place (destroy-before-create) and never exceed 10
attachments mid-apply. Established by #254 when the role's 10 by-service
policies were consolidated into 5 by-category policies.

### ADR-004-R19

Because the GitHub Actions OIDC deploy role consolidates many AWS services into
5 category managed policies (ADR-004-R18), each category policy document MUST
stay under AWS's hard limit of 6,144 characters for a customer-managed policy,
so a category can be extended with new deploy verbs without the deploy hitting
`LimitExceeded` at apply time. The Checkov policy CKV_SHIFTER_205 in
`scripts/checkov_policies/shifter_iam_role_naming.py` (`OIDC_POLICY_DOC_LIMIT`)
enforces the limit in the blocking `security-iac` job. The policy measures the
whitespace-stripped HCL of each `aws_iam_policy` block. That size is a
conservative over-estimate of the rendered JSON, because the
`${...account_id}`/`${...aws_region}` interpolations are longer than the values
they render to. A passing check thus guarantees that the rendered document is
also under the limit. When a category approaches the limit it MUST be compacted or
split rather than allowed to overflow. Established by #254 when the by-category
policies were extended to cover the full platform deploy surface under least
privilege.

### ADR-004-R20

\[Retired with the AWS self-hosted runner by #2573: AWS deployments run from
deploy.py aws-deploy without GitHub runners (ADR-073), and
platform/terraform/global/github-runner, modules/github-runner-network, and
check_tf_runner_network were removed. GCP runner placement remains under
ADR-008-R8.] The self-hosted GitHub Actions deploy runner MUST fail closed on
account-default-VPC placement by default. Durable placement is a dedicated,
non-default runner network outside range provisioning and DNS scope, with
private hosts and outbound egress. Issue #1437 selects reproducible isolated
placement using the existing platform/terraform/global/github-runner execution
root and modules/github-runner-network module introduced by #1433; do not add a
second runner or network root. The standard managed path uses
var.create_runner_network and var.runner_network_cidr. Preserve var.vpc_id /
var.subnet_id for an explicitly supplied compliant network; the portal private
tier is an optional existing-network choice, never a fresh-account prerequisite.
Runner account ownership must also satisfy ADR-053-R3; VPC isolation does not
authorize development runners in product/operator deploy-target accounts. The
Terraform default-VPC and subnet-membership lifecycle preconditions remain
mandatory; var.allow_default_vpc stays false by default and must never be an
implicit recovery fallback. A default-VPC departure requires explicit opt-in and
documented risk acceptance; new or renewed exceptions use
docs/adr/exceptions.yaml with owner, scope, reason, and expiry. A non-default ID
alone does not prove isolation: effective range permissions must exclude
runner-network mutation, and private-zone associations or Resolver forwarding
must not reintroduce range DNS scope. Use the existing runner state/backend
boundary and bootstrap/teardown owners; supported entry points must agree on
placement and destruction must preserve the applied managed, external, or
exceptional-default topology. Live identifiers remain untracked per ADR-004-R14.
The expression-presence guard is
scripts/check_tf_runner_network/check_tf_runner_network.py, wired through
pre-commit and \_quality.yml; it does not prove behavioral enforcement or
operational adoption. #1437 standardizes the repository: dev.tfvars and
proof.tfvars select var.create_runner_network, bootstrap selects managed
creation, default-subnet discovery never runs when a managed network is created,
and scripts/bootstrap/aws_env_destroy.py resolves managed, exceptional-default,
and explicit external topology from positive state evidence, failing closed when
it cannot. Live migration of existing runners and its operational evidence
remain outstanding and are not claimed complete by this ADR. See
[AWS runner placement preflight (#1437)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/github-runner-placement-preflight-1437.md) for
concrete validation, IAM, secret-transport, lifecycle, and evidence gaps.
Established by #1222; escape hatch added by #1425; durable direction recorded by #1437.

### ADR-004-R21

The legacy participant provider-role issuer and its dedicated IAM checker are
retired with external runtime extraction. Core no longer creates
scenario-specific model roles, grants range hosts permission to assume them, or
issues GCP provider keys to guests. ADR-059 governs broker-mediated model
access. Existing AWS ranges using legacy roles must be drained with the previous
release before the platform IAM cutover; retained GCP credential deletion is
teardown-only. Private adapter policy and its tests belong to the pack owner.

### ADR-004-R22

\[Retired by #2573: packer.yml and the AWS image-pipeline role were removed. AWS
range images come from the deployment bundle's range-images.json (ADR-073).] The
packer.yml base-image `build` job MUST assume a dedicated least-privilege
image-pipeline role (`aws_iam_role.github_actions_image` in
`platform/terraform/global/iam/github-oidc.tf`), never the broad
`github_actions` deploy role: the deploy role legitimately passes portal EC2,
ECS, Lambda, RDS-monitoring, and every range role to AWS services, so it cannot
simultaneously prove that a base-image verification instance may receive ONLY
the range instance role. This dedicated principal IS the IAM boundary the
workflow's inline `dev|main` ref gate is not (a feature-branch copy of the
workflow could weaken that gate before it runs). Its OIDC `assume_role_policy`
MUST pin the trust `sub` to the EXACT protected-branch subjects
(`repo:${var.github_org}/${var.github_repo}:ref:refs/heads/dev` and `.../main`),
never a `repo:...:*` wildcard, so a pull-request or feature-branch subject
receives no AWS role. Its inline policy (`aws_iam_role_policy.image_pipeline`)
MUST scope `iam:PassRole` to EXACTLY
`role/shifter-${var.environment}-range-range-instance` with an
`iam:PassedToService = ec2.amazonaws.com` condition - never `shifter-*`,
`*-range-instance`, `role/*`, role tags, or profile-name validation (AWS warns
role tags are not a PassRole boundary) - so the fresh-boot verifier can launch a
range-profile instance while the role cannot exfiltrate a more-privileged
profile. EC2 is scoped by action to the amazon-ebs builder + verifier +
`always()` cleanup set (never `ec2:*`); SSM is the verifier
(`DescribeInstanceInformation` / `SendCommand` / `GetCommandInvocation`) plus
publication of the `/shifter/ami/*` base pointers only. No IAM mutation, Secrets
Manager, arbitrary Parameter Store, or scenario-artifact access is granted, and
`bake-scenario` MUST NOT use this base-image role; its separate principal/trust
boundary is governed by ADR-004-R23. The exact-subject and exact-range-role
invariants are enforced by
`scripts/check_tf_iam_role_naming/check_tf_iam_role_naming.py`
(`check_github_oidc_image_role_trust`,
`check_github_oidc_image_passrole_scope`), enforced by the matching
`_quality.yml` CI step, with its unittest suite included in the `check_tf_*`
checker tests; the checks no-op when the role is absent so deploy-only fixtures
are unaffected. The role ARN is published as the `github_actions_image_role_arn`
global-IAM output and wired to the `AWS_IMAGE_ROLE_ARN_<ENV>` GitHub secret; the
actual global-IAM `terraform apply` + secret creation + OIDC-subject
verification is a post-merge operator cutover, not part of the implementation
PR. Binding design note:
[Packer Base-Build Privilege Boundary Preflight (#1656)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/packer-base-build-privilege-boundary-preflight-1656.md).
Established by #1656. Rename amendment (#2555): the legacy literal subjects may
use the reviewed github_subject_prefix expression, which selects exactly one
legacy or immutable owner/repository-ID format. The guard reuses its HCL
assignment reader to require only the exact dev/main pair, validates the prefix
expression and rejects extra or wildcard subjects. Native AWS tests
independently verify the rendered trust with synthetic identities. Under the
user decision that no deployments exist, this source repair requires no cloud
apply or live migration.

### ADR-004-R23

Credentialed `workflow_dispatch` jobs MUST establish reviewed-code provenance at
the external cloud trust boundary before dispatched workflow code can obtain an
identity. The AWS deploy role in `platform/terraform/global/iam/deploy-role.tf`
has no GitHub trust: only the named operator principals can assume it (ADR-073).
Every trusted GitHub Environment MUST restrict deployment branches to the
protected branches because an Environment `sub` does not contain the source ref.
GCP WIF used by image workflows MUST require the exact repository, an exact
protected `assertion.ref`, and exact allowed `assertion.sub` values, and each
service-account binding MUST name exact subject principals rather than a
repository-wide `principalSet` binding; the CKV_GCP_125 repository-scope waiver
is not permitted. Credentialed logic MUST execute from the authorized event
commit (`github.sha`) or another immutable protected commit, never a
caller-selected or re-resolved mutable ref. The GCP build, validate,
release-scan, deploy, and destroy capabilities use purpose-specific
least-privilege identities (the promote purpose is retired with
packer-gcp-promote.yml, #2668) instead of inheriting the shared build/deploy
identity; the release scanner has repository-scoped read only and no
deployment/runtime-secret authority. Deploy and destroy MUST NOT receive
project-wide Compute Admin, instance/image administration, Storage Admin,
Editor, or Owner roles: platform compute lifecycle uses network/security
administration roles, while object and bucket lifecycle permissions are
condition-bound to the deterministic platform-owned bucket names and exclude the
release-evidence bucket. Under the default GitHub OIDC subject format, purposes
that currently share an Environment also share the same `sub`; they MUST move to
pairwise-distinct, purpose-scoped Environment subjects before separate service
accounts can be claimed as an authorization boundary. Evidence bucket IAM MUST
also preserve producer separation with object-prefix conditions: build creates
immutable build-source records, validation reads only those records and creates
validation records, and release-scan and deploy create only their own evidence
classes. A bare mutable image label is not authoritative build or publication
evidence: the build producer binds the protected source revision to the
server-assigned numeric image ID in immutable private evidence, validation
requires that record to match its own protected revision and the exact
candidate, and publication needs the successful validation job of the same
protected run and rechecks the exact numeric candidate ID and its validation
labels before export (#2668). Possession of a GCP credential alone cannot
publish a guest: publication runs only as a job of the protected build run that
needs its successful validation job. Missing, ambiguous, old-schema, malformed,
or mismatched evidence fails closed. Raw build, scan, running-image, validation,
and guest-SBOM records MUST stay in access-controlled retained storage; public
Actions artifacts may expose only a redacted verdict, source revision, opaque
locator, private-evidence digest, and opaque candidate-binding digest.
Implementation MUST extend the focused GCP WIF semantic guard, with
positive/negative tests and CI guard/source parity; workflow tests MUST
inventory every credentialed caller (`release-gcp.yml`, `packer-gcp.yml`,
`packer-gcp-validate.yml`; `_gcp-dev.yml` is retired by #2672). Live
OIDC/IAM/WIF and GitHub Environment policy activation is a documented post-merge
operator cutover with readback, not an effect of merging Terraform. Binding
design notes:
[Credentialed Workflow Dispatch Trust Preflight (#1690)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/credentialed-workflow-dispatch-trust-preflight-1690.md)
and
[GCP CI Purpose Identities And Promotion Integrity Preflight (#1699)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-ci-purpose-identities-promotion-integrity-preflight-1699.md).
Established by the architecture preflights for #1690 and #1699. For external
deployment inventory (common contract owned by the deployment-inventory design),
deployment IDs are data and purpose capabilities remain closed product policy.
The same validated purpose mapping must drive exact
repository/environment/ref/workflow trust tuples and disjoint service-account
bindings; generic rendering must retain blocking CKV_GCP_125 coverage tied to
the applied configuration, without tenant-name branches or a waiver. Bootstrap
uses explicit initial operator authority and separate foundation/deployment
state ownership; migration preserves existing resource ownership and removes
obsolete trust. The common contract is implemented alongside the installation
contract; the source guard enforces the generic template, and bootstrap checks
resolved saved-plan trust, requires pinned CKV_GCP_125 coverage, applies only
unchanged plan bytes and reads installed policies back. Numeric repository/owner
IDs and exact workflow tuples are mandatory. External inventory explicitly
selects legacy or immutable default subject syntax; bootstrap reads back the
exact prefix and derives immutable subjects from the reviewed numeric IDs. The
bootstrap Checkov adapter extends only the pinned CKV_GCP_125 repository parser
for immutable syntax, rejects unexpected versions/parser patterns and preserves
blocking evaluation; independent resolved-plan and installed-policy verification
remain mandatory. Each deployment uses one project for application resources,
runners and automation identities. Deploy and destroy retain trusted
project-administration authority; exact WIF login restrictions do not isolate an
authorized project administrator. Distinct bucket ownership scopes direct state
grants. Optional two-project topology is deferred by explicit operator
direction. Native Terraform tests are registered in the validation inventory.
Live cutover evidence remains deployment-specific and is not implied by local
tests. GitHub-less amendment (#2571, #2672, ADR-070): only the guest-image
`build` and `validate` purposes may use GitHub federation (`purpose_contexts`);
the lifecycle `release_scan`, `deploy`, and `destroy` identities are reachable
exclusively through service-account impersonation by named principals
(`impersonation_principals`). The cicd-oidc-identity module creates the WIF pool
and provider only when purpose_contexts is not empty, and rejects any
`purpose_contexts` key outside `build` and `validate`. github_repository_id,
github_owner_id, and purpose_contexts have no Terraform default. A deployment
without federation sets {} and empty IDs explicitly. Validation admits empty IDs
only without federation. impersonation_principals admits only the release_scan,
deploy, and destroy purposes and only user:, group:, or serviceAccount: members.
Each named principal receives roles/iam.serviceAccountTokenCreator only on the
identity of its own purpose, through the single impersonation resource; no key
exists. No GCP release purpose exists: release-gcp.yml publishes to the public
release registry with the workflow token and no cloud identity (#2659). The
release workflow starts only through workflow_dispatch and binds the gcp-release
Environment (release-workflow-provenance check). Release-trigger amendment
(#2660): workflow_call is the only other trigger. Only the release-gcp job of
release-please.yml calls the workflow. That workflow starts only on a push to
main. The job runs only when a release tag points at the pushed commit, as an
unconditional release-commit step after the Release Please action finds from the
repository. The job passes the version and the commit, inherits no secrets, and
the run stops when that commit is not github.sha. The called workflow runs from
the commit of the caller, so the ref check and the Environment branch policy
still apply. The optional deployment config bucket holds the deployment input
bundle. The deploy and destroy identities read it, and they create and delete
only objects under locks/. Deploy principals publish the bundle, and
destroy-only principals read it. Its usage logs go to the release-evidence
bucket under one prefix. The Cloud Storage usage-log writer can create objects
only under that prefix.

The Checkov policies CKV_SHIFTER_400 to CKV_SHIFTER_423 in
scripts/checkov_policies/shifter_gcp_wif_trust.py enforce the closed federated
and impersonation grants and the no-default anchors. The resolved-plan
verifier is scripts/bootstrap/gcp_resolved_plan.py. It requires no WIF
provider when no federated subject exists, so a GitHub-less migration can
delete legacy WIF pool and provider resources. It rejects federated lifecycle
purposes, and it requires the token-creator grants to equal the named
principals. Native test: platform/terraform/gcp/global/cicd-oidc/github_less.tftest.hcl.

### ADR-004-R24

Production-path quality ownership is a single versioned, machine-readable
contract at `.github/quality-path-filters.yaml` (schema parsed by
`scripts/quality_ownership/contract.py`), enforced fail-closed. The always-run
`paths` job in `.github/workflows/_quality.yml` invokes
`scripts/quality_ownership/classify_paths.py`, which validates the contract and
REJECTS any changed path that is neither a declared quality unit nor a typed
exclusion BEFORE emitting any job-selection output, so an unowned path can no
longer skip the checks designed to gate it. Deleted paths are excluded from
classification (git `--diff-filter=d`): a removed file exists at neither HEAD
nor the tracked estate, owns no quality job, and MUST NOT require a classifier
entry that the estate-staleness invariant below would then reject (#1776). The
`quality-path-ownership` adr_guard check (this rule) reconciles the contract
against the whole repository and enforces three invariants: (1) estate
completeness - every git-tracked path is a production owner or a narrow typed
exclusion (closed enum: docs/test/generated/vendor/metadata/config; no
catch-all, no unowned remainder); (2) ownership completeness - every production
PATH is covered, across the union of its matching units, by a BLOCKING lint AND
security AND test job (an advisory / `continue-on-error` / always-run / missing
job never satisfies a responsibility), and unit `packages` reconcile both
directions against the #1523 first-party classification in
the `[shifter_layers]` section of `.importlinter`; (3) routing reachability - a
representative change to each unit makes its declared jobs run in the real
`_quality.yml` (proven by semantic `if:` evaluation, not substring match), while
a docs-only change selects no production job. Genuine ownership gaps are
recorded ONLY as time-bounded `docs/adr/exceptions.yaml` entries keyed to the
`.github/quality-path-filters.yaml#<unit>:<responsibility>` anchor - there is no
`not_applicable`, advisory, or permanent grandfather escape hatch in the
contract schema. The contract and its classifier route their own guard tests and
adr-conformance (self-bypass prevention). Anchored on GEN-002 (Executable
Architecture Governance). Established by #1530; quality repair in #2555 reuses
blocking Ruff security rules, kube-linter, zero-warning MCP lint and chart
security contracts, adds guard/smoke/container checks, and retires unused assets
and vendor installers. The bootstrap mock ratchet decreases; expired generic gap
exceptions are removed without renewal.

### ADR-004-R25

\[Retired by #2878: the legacy AWS range module, its per-range VPN gateway and
`shifter-vpn-*` NLB, and their provisioner IAM grants were removed. The CI role
permissions boundary now denies IAM on every resource with no resource carve-out.
The only exception is the reviewed `iam:PassedToService` condition, and
CKV_SHIFTER_207 enforces that exact condition. No rule replaces the VPN gateway and NLB
checks.\] Request-owned AWS OpenVPN gateways MUST preserve least-privilege IAM and ELBv2
delegation across both policy evaluators. The shared CI permissions boundary may
exclude from `DenyIamEscalation` only the environment-scoped
`role/shifter-${var.environment}-*-vpn-gateway` and
`instance-profile/shifter-${var.environment}-*-vpn-gateway` namespaces, while a
separate explicit deny prevents changing or deleting the gateway role's
permissions boundary. The engine-provisioner identity policy remains the grant
boundary: CreateRole requires the installation boundary, managed-policy
attachment is limited to AmazonSSMManagedInstanceCore, and PassRole is limited
to EC2. Its existing customer-managed ELB policy keeps GWLB and `shifter-vpn-*`
NLB namespaces separate, authorizes CreateListener against the parent NLB ARN
with both listener request tags and parent ownership resource tags, and permits
AddTags only as a create-action dependency. The runtime `aws_lb_listener.vpn`
sends `local.common_tags` in the create request.
`scripts/check_tf_iam_role_naming` and `scripts/check_tf_iam_elb_scope` enforce
these exact boundary, ARN, action, condition, and listener-tag shapes with
focused negative tests; `_quality.yml` CI inspects both the policy and runtime
Terraform inputs. Binding design note:
[Proof VPN Gateway Permissions Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/proof-vpn-gateway-permissions-preflight-1755.md).
Established by #1755.

### ADR-004-R26

\[Retired by #2573: the AWS deploy role no longer has GitHub trust, and an
operator applies platform/terraform/global/iam with deploy.py aws-foundation
(ADR-073). iam-drift-check.yml and its guard were removed.] The GitHub Actions
OIDC deploy-role stack `platform/terraform/global/iam` is applied out-of-band
(not by the deploy pipeline), so a merged `github-oidc.tf` change can go
un-applied and the live role drifts behind committed config - the recurring "new
resource -> next deploy returns HTTP 403" churn (issue #247). A CI drift-check workflow at
`.github/workflows/iam-drift-check.yml` MUST run `terraform plan
-detailed-exitcode -refresh=false` scoped to `platform/terraform/global/iam` and
fail the build on a non-empty plan (exit code 2 = committed config diverged from
the last-applied state). `-refresh=false` compares committed config against the
last-applied remote state (the out-of-band-apply gap), so the read-only plan
needs only S3 state read plus `sts:GetCallerIdentity` and never
`iam:Get*`/`iam:List*` on the deploy role's own role or the GitHub OIDC provider -
which the role is deliberately NOT granted (its IAM read is scoped to
`role/shifter-*` and `role/${env}-*`, not `github-actions-shifter-${env}`), so a
refreshing plan would fail closed on AccessDenied. The check is read-only (plan,
never apply) and adds no permissions to the role. It MUST run only on push to a
protected branch (a non-empty subset of {dev, main}) - never `pull_request`,
`pull_request_target`, or any event other than push/workflow_dispatch, because
the plan assumes the deploy role and a deploy-role job may not be reachable from
an untrusted event (ADR-003-R5) - and MUST be path-scoped to global/iam;
credential-free `terraform validate` at PR time is already provided by
ADR-004-R11. Enforced by the `global-iam-drift-check` adr_guard check
(`scripts/adr_guard/_guard/checks/_deploy_workflow_iam_drift.py`) at the `fast`
and `ci` levels, which binds the push-only trigger, the {dev,main} branch
allowlist, the global/iam path filter, and one designated plan step's real
`terraform plan -detailed-exitcode` command, global/iam-scoped working
directory, and non-swallowed exit status (no `|| true`, `exit 0`, or
`continue-on-error`) together, so the gate cannot be silently removed or
weakened by a `pull_request_target` variant, a wrong branch/path, an echoed or
commented plan, a cross-job scope match, or a swallowed exit code. Anchored on
GEN-002 (Executable Architecture Governance). Established by #247.

### ADR-004-R27

`.ground-control.yaml` declares `sonarcloud.scope`.
Ground Control accepts a skipped SonarCloud check only when the pull request changes no path in that scope.
`sonarcloud.scope.include` equals the SonarCloud routing of `.github/quality-path-filters.yaml`.
That routing is the `force_full_matrix` globs and the globs of each `sonar: true` unit, sorted.
A glob inside a literal `dir/**` of the same set is left out.

`sonarcloud.scope.exclude` stays empty, because the routing has no exclusions.
Each routed glob is a literal path or a literal `dir/**`, so both matchers read it the same way.
The `sonar-scope-declaration` adr_guard check enforces this rule at the `fast` and `ci` levels (#3143).

## Enforcement

- pre-commit
- ci
- agent-policy

## Evidence

- `.importlinter`
- `.tflint.hcl`
- `.gitleaks.toml`
- `.kube-linter.yaml`
- `.github/zizmor.yml`
- `platform/charts/policy/pod_security.rego`
- `platform/charts/policy/network_policy.rego`
- `.pre-commit-config.yaml`
- `.github/quality-path-filters.yaml`
- `.github/actions/install-shellcheck/action.yml`
- `.github/workflows/_quality.yml`
- `scripts/adr_guard/ruff.toml`
- `scripts/adr_guard/adr_guard.py`
- `scripts/terraform/validation_inventory.py`
- `scripts/checkov_policies/shifter_kms_secrets_grant.py`
- `scripts/checkov_policies/shifter_rds_security.py`
- `scripts/checkov_policies/shifter_iam_ssm_range_scope.py`
- `scripts/check_portal_target_sg_sources/check_portal_target_sg_sources.py`
- `scripts/checkov_policies/shifter_iam_role_naming.py`
- `scripts/checkov_policies/shifter_gcp_wif_trust.py`
- `scripts/bootstrap/gcp_resolved_plan.py`
- `scripts/tests/checkov_policies/`
- `scripts/check_checkov_invocation_parity/check_checkov_invocation_parity.py`
- `platform/terraform/.checkov.yaml`
- `docs/architecture/terraform-unused-boundary-3055.md`
- `docs/adr/exceptions.yaml`
- [Credentialed Workflow Dispatch Trust Preflight (#1690)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/credentialed-workflow-dispatch-trust-preflight-1690.md)
- [GCP CI Purpose Identities And Promotion Integrity Preflight (#1699)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-ci-purpose-identities-promotion-integrity-preflight-1699.md)
- [Checkov Soft-Fail Policy (ADR-004-R11)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/checkov-soft-fail-preflight-757.md)
- [Proof VPN Gateway Permissions Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/proof-vpn-gateway-permissions-preflight-1755.md)
- `docs/technical/dev/adr-enforcement.md`
- `docs/technical/dev/ci-cd.md`
- `platform/terraform/gcp/modules/cicd-oidc-identity/main.tf`
- `platform/terraform/gcp/global/cicd-oidc/github_less.tftest.hcl`
- `scripts/adr_guard/_guard/checks/release_workflow.py`
- `docs/architecture/github-less-gcp-deployment-design-2571.md`
