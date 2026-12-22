# ADR Enforcement

This reference explains the ADR registry and its enforcement mechanisms.
Decision rationale remains in the linked ADR explanations.
Each ADR has one Markdown record, `<NNN>-<slug>.md`, in this directory.
The record holds the title, status text, decision, rule text, evidence, and supersession links.
The index holds the ADR identifiers, the statuses, the rule identifiers, and the check identifiers.
An accepted decision defines policy; it does not prove implementation or live qualification.

The [#2884 registry design](https://github.com/OpenRAE/bigrae/blob/dev/docs/design/adr-markdown-registry-preflight-2884.md)
defines the split between the index and the Markdown records, and the validators that enforce it.
The split does not change accepted rules.

The [#3053 migration squash preflight](../design/django-migration-squash-preflight-3053.md)
applies existing persistence, audit, identity, import, and deployment boundaries.
It adds no ADR rule, checker, exception, or tenant qualification claim.

Current architecture is explained in the [handbook](../technical/architecture.md).
[ADR-070](070-github-less-gcp-deployment.md) and [ADR-073](073-github-less-aws-deployment.md) are accepted deployment decisions.
[ADR-067](067-model-access-enforcement-optional.md) is superseded by [ADR-068](068-model-access-broker-parked.md).
A document's status and amendments determine its authority, including decisions first recorded in preflights.

ADR-044 retires the legacy AWS portal compatibility path.
The [#3051 preflight](../architecture/aws-retired-portal-ops-design-3051.md) records operator-tool dependencies and existing security boundaries.
It adds no executable check or exception and does not qualify replacement diagnostics.

The [#3054 design](../architecture/root-ruff-config-design-3054.md) explains the shared Ruff configuration that enforces ADR-012.

Source review: 2026-11-09 at `5954ab13763deaba52a257d4ed8bde5bb1402ea6`.
Historical verification notes below retain their original evidence.
This review did not repeat deployment probes or establish current branch-protection settings.

The [#2090 verification and adoption design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/verification-adoption-ownership-design-2090.md)
applies existing quality-ownership, test-boundary, browser-security and repository
identity rules to command and evidence reconciliation. It adds no check,
exception, delivery assertion or live qualification claim.

ADR-068's [gateway replacement evaluation](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/model-access/gateway-replacement-evaluation-2274.md)
records the clarified #2274 scope, maintained-product comparison, selected
LiteLLM OSS edition, deployment-owned rotation and proposed qualification. Its
registry evidence pointer adds no executable check, exception
or runtime support claim. Issue #2909 removed the broker; the keyless-direct path
remains unchanged until a separate adoption/cutover decision.

Issue #2909 removed the GCP model-broker IAM guard with the broker.
The owning GKE workload identity pool output stays resource-backed, so fresh bootstrap creates the pool before bindings.

The GCP `gcp-foundation` bootstrap applies the existing purpose-scoped identity
root before runners, images, and platform infrastructure. Its optional private
image-build VPC has no runtime/runner peering, admits builder and validator
management only through IAP, and remains in the independent foundation state.
The option defaults off for existing deployments. Target project/repository IDs
are checked before writes; targeted bootstrap tests and Terraform validation
cover the first-project ordering (ADR-004 purpose separation; ADR-008 private
operator access).

Native GCE image builds explicitly select `GCP_RANGE_BACKEND=gce` to omit the
GDC-only disk export dependency. Builds retain their immutable image evidence.
Each guest build calls the validation workflow for its exact candidate, and
publishes the image only after validation passes (#2668). A release selects the published guest images.
A deployment imports them after verifying their build provenance.
No image-promotion workflow exists.

SDK candidate distributions from pull-request CI include their SHA-256 checksums
and are retained under a revision-specific artifact name for independent adapter
builds. Candidate retention grants no publishing authority. The provisional SDK
publishing scaffold remains restricted to `main` and `adapter-sdk-pypi`, dormant
pending the release-model decision in #2241. Local wheel qualification requires
no SDK publication.

## Files

- `index.yaml`: ADR identifiers, statuses, rule identifiers, and check identifiers. It holds no prose.

- `<NNN>-<slug>.md`: one record for each ADR in the index. A `### <rule-id>` heading starts the text of each rule. An executable interface contract is one `json` code block under the `## Interface contract` heading.

- `exceptions.yaml`: time-bounded exceptions to specific rules

The `.yaml` files use JSON syntax with a `.yaml` extension so they stay human-readable while remaining parseable by the standard library.

The [#2555 rename preflight](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/bigrae-product-repository-rename-preflight-2555.md)
applies GEN-002 to repository identity, compatibility and future-deployment
templates under the recorded no-deployments premise. It distinguishes registry
validity from live enforcement, preserves fail-closed quality routing and names
the existing config, secret-admission and provenance owners. It adds no ADR,
check, exception or runtime support claim. Renaming cannot waive expired
exceptions or missing blocking quality owners; Ground Control project and
requirement identities remain independent of the GitHub slug.

ADR-058 records the [participant-control realization design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/raes-participant-control-realization-envelope-1967.md)
under GEN-2005. It is design policy, not a new executable interface contract.
Existing registry, guardrail and import checks validate structure; they do not
prove the runtime guarantees. Mechanism implementation and real-boundary
evidence are required before support is advertised.

The [#1583 preparation preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-in-tenant-artifact-preparation-preflight-1583.md)
applies GEN-002 to ADR-034-R9 and the existing ingestion, authority and worker
boundaries. Its enforcement/evidence matrix distinguishes registry validation
from runtime proof and records the required local/CI routing. It introduces no
new ADR or check.

Runtime enforcement includes exact-image Job admission,
installed IAM/Kubernetes readback, separate worker identities, and fenced
inventory admission. Their behavioral tests complement the repository guards.
The `shifter/packer/.importlinter` contract checks the separately built preparation worker.
It keeps the ADR-031 shared-RAES-facade restriction in force.

The [operator procedure](../ops/artifact-preparation.md) and
[qualification record](https://github.com/OpenRAE/bigrae/blob/dev/shifter/packer/preparation/QUALIFICATION.md) describe
how the deployed boundaries are exercised.
The documentation coverage manifest links the operator guide and technical
design from the feature and platform indexes under GEN-001.

The [#2463 feature-artifact acquisition preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-feature-artifact-acquisition-preflight-2463.md)
records ADR-034-R11 and ADR-034-R12 (platform-owned recipe acquisition of
backend-owned feature artifacts, tracked in an Engine-owned inventory, acquired once before ranges
need them, failing per range) and the matching ADR-034-R4, R6 and R7 and
ADR-032-R3 and R9 amendments (streaming delivery with no fixed payload cap). It
introduces no new check; the rules are design policy until the implementation
lands with its behavioral tests.

The same qualification corrected ADR-008-R7's GCP dynamic-secret conditions.
The closed roles contain only Secret Manager permissions; fully qualified
secret-name prefixes constrain their resource access. The conditions omit the
additional resource-type predicate that rejected real workload calls, and
participant suffix checks extract the parent secret ID from version names.
The Terraform guard still rejects expanded prefixes, workload-secret access,
additional permissions and conditions exceeding Google's complexity limit.
Live provisioner probes cover absent and present secrets, creation, version
publication, readback, deletion and denied platform-secret access. Portal probes
verify both latest and numbered participant versions while rejecting host and
directory credentials.

## Runtime Enforcement

ADR-031-R7 separates trial archive custody from operational sidecars.
CMS stores tenant destination, transfer, and receipt metadata.
The [custody design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/trial-archive-custody.md) describes the validation and commit boundaries.
The [service contract](../technical/shifter_platform/trial-archive-custody.md) defines the receipt and recovery behavior.
The existing layer checks confine portable RAES validation to `shared.raes`.
Targeted archive and PostgreSQL service tests verify custody, identity, access, and retention.

No new guard exception or deployment setting is introduced.

ADR-004-R23 generalizes the GCP CI identity module: purpose-separated build,
validate, release-scan, deploy and destroy identities are rendered from
explicit per-deployment inputs rather than tenant-name branches. The source WIF guard enforces the generic template with pinned CKV_GCP_125 success and no Checkov waiver.
Numeric repository/owner IDs and exact workflow/ref/Environment tuples are mandatory.
The root validation inventory registers native Terraform tests.

One project hosts each deployment, its runner and
automation identities; deploy and destroy retain trusted project-administration
authority. Optional two-project support is deferred. Source-guard regression
tests mutate the real module defaults and outputs to cover all retained role,
permission and output restrictions.

ADR-062 records the [signed CTF receipt binding preflight for #1906](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-signed-receipt-binding-preflight-1906.md).
It fixes trusted context, protected signer/key registration, lifecycle fencing
and atomic replay evidence while preserving existing validator contracts.
The #1906 source implementation supplies runtime, registration, compatibility,
replay and provider-conformance evidence. Registry and import checks validate
design structure; fresh deployed two-generation evidence remains the #1910
composition gate. This ADR adds no exception.

ADR-011-R9 records the [configurable range lease preflight for #27](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/configurable-range-leases-preflight-27.md).
It binds installation/runtime policy ownership, generation snapshots, extension
admission and reuse of canonical cleanup. Registry checks validate this guidance;
configuration, migration, concurrency, warm-claim and deployment behavior still
require implementation evidence. No runtime check or exception is added here.

Issue #2169's [runtime lease-policy preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/runtime-mission-control-lease-policy-preflight-2169.md) adds a CMS-owned tenant/group overlay and deterministic multi-group resolution.
It retains the per-generation owner extension and separates lease policy from workspace tenancy.

The CMS models and resolver implement the overlay.
The admin API/UI checks revisions and requires strict audit.
Cold/warm assignment snapshots and the generated contract carry the policy.
SQLite behavior tests and a PostgreSQL concurrency test cover the rule. Provider paths consume the same persisted
deadline state and contain no lease-policy branch.

ADR-059, ADR-060, and ADR-061 record the earlier broker design.
The registry marks them as superseded by ADR-068.
Issue #2909 removed the broker and the code that implemented these decisions.

Accepted ADR-064 replaces ADR-059's no-service-account guest default for GCP.
It defines default-on, keyless, predict-only Vertex access through Workload Identity.

Accepted ADR-068 supersedes ADR-067 and parks the broker; its #2909 amendment removes it.
Keyless-direct is the only guest model path.
Future proxy controls are optional, with none enabled by default.
A separate adoption decision is required before the guest model path changes.

The enforcement entrypoint is:

```bash
python3 scripts/adr_guard/adr_guard.py --all --level ci
```

Select explicit check names with `--checks`:

```bash
python3 scripts/adr_guard/adr_guard.py --checks installed-apps-classified guardrail-docs --all
```

Current mechanisms:

- `scripts/adr_guard/adr_guard.py`: repo-native policy runner

- `adr-registry` typed interface contracts: accepted ADRs with closed executable shapes must retain their registered contract kind and exact fields. ADR-032 uses `raes-plan-accessor-boundary/v1` to pin the
  serialized-plan ownership split, RAES-free provisioner, fail-closed access,
  canonical naming identity, exact-pin compatibility evidence, and #2082
  delivery boundary. The superseded ADR-054 entry retains its `dedicated-customer-authority/v1` shape as historical evidence.
  ADR-066 is the current customer/deployment decision.
  It retains only the named independent-authority, infrastructure-owner, fail-closed, and evidence rules.
  ADR-055 uses `accessibility-enforcement/v1` to pin the WCAG target, axe/Playwright tools, execution cadence, and coverage inventory.
  It also pins the finding ratchet, manual-audit evidence, central waiver policy, and scanner security posture.
  ADR-077 uses `performance-budget-enforcement/v1` to pin the Core Web Vitals targets, lab profile, sampling, tolerances, bundle accounting, cadence, evidence, and security posture.
  These structural checks do not
  claim that runtime, cloud, browser, or audit evidence has run; those tests
  remain mandatory at their owning boundary.

- `lilrae-identity-boundary`: ADR-024-R6 terminology enforcement. Current prose treats LilRAE and APTL as one product identity across a rename.
  Scenario packs retain their separate content ownership.
  Exact commands, paths, symbols, image keys, workflow names, release history, and external `aptl:*` locators remain unchanged.

- `scripts/adr_guard/boundary_mock_baseline.json`: current legacy
  first-party internal mock-patch counts for ADR-019. Counts may shrink as tests move to behavioral assertions.
  New or increased internal patch counts fail the `boundary-mock-policy` check.
  The check also rejects baseline allowance increases against the branch reference. For example, splitting
  `cms/experiments/orchestrator.py` into a package (#886) moved its test
  suites onto real-model / cloud-boundary assertions and dropped the
  associated `cms.experiments.orchestrator.*` baseline allowances.
  Likewise, the CTF god-module decomposition (#683) converted the
  notification and event lifecycle suites to behavioral coverage (real ORM
  plus SMTP/template boundary patches only) and dropped their
  `ctf.services.notification.*` / `ctf.services.event.*` allowances.

- `.pre-commit-config.yaml`: intentionally fast local boundary
  - The `Deploy` workflow's always-present `Pre-commit` job runs the
    file-hygiene and secret-scan subset (`trailing-whitespace`,
    `end-of-file-fixer`, YAML/JSON checks, large-file and merge-conflict
    checks, private-key detection, and gitleaks) and feeds `PR Gate`, so
    protected-branch PRs cannot bypass that baseline through path filters.
  - Local execution retains commit-message policy, file hygiene,
    private-key and gitleaks secret detection, and lightweight language formatting/linting.
    Fast ADR checks and pure-Python IAM/network scoping checks also remain local.
    Full architecture checks, type checks, external IaC scanners, migration checks, and test suites run in CI.
    A commit therefore does not repeat the repository-wide pipeline.

- The dedicated provisioner-launcher Role grants `list` on pods only in the
  jobs namespace so cancellation can confirm that foreground Job deletion
  removed every pod. It grants no pod mutation, log, or exec access (ADR-006-R4).
  Range-access NetworkPolicies select the ephemeral post-deploy smoke Job so its SSH/RDP probe can reach guests.
  Destination CIDRs and ports retain the existing portal/guacd access boundary.

- `.github/workflows/_quality.yml`: CI architecture gate. Every quality unit
  it routes is declared in the `.github/quality-path-filters.yaml` contract
  (ADR-004-R24), which the `quality-path-ownership` check reconciles against
  the whole tracked estate. The `sonar-scope-declaration` check (ADR-004-R27) keeps the
  `.ground-control.yaml` `sonarcloud.scope` equal to the contract's SonarCloud routing. `uat/range-functional-smoke/**` is such a unit
  (`range-functional-smoke-lint` / `-sast` / `-tests`). Its CI jobs cover the harness's deterministic layers only.
  The harness drives a deployed tenant and a live range through an operator invocation.
  It has no CI execution job and gates no deploy (issue #987).
  Guard implementation modules remain below the CI file-length threshold;
  formatting-only maintenance must preserve that bound without changing the
  guard's exported behavior.
  Its SonarCloud job restores coverage artifacts, sets up Temurin Java 21, and disables SonarScanner JRE auto-provisioning.
  Analysis therefore needs no runtime download. The job uses Node 24-backed action majors for checkout, artifact restore, Java setup, and the SonarQube Cloud scan.
  This prevents runner deprecation warnings from masking SonarCloud findings.
  Manual deployment scans explicitly pass the selected Git branch through
  `sonar.branch.name`: scanner auto-detection does not identify branches for
  `workflow_dispatch`, which otherwise publishes tenant analysis to the Sonar
  project's main branch. Pull-request and push analysis retain auto-detection.
  - The recorded branch-protection configuration for `main` and `dev` requires the
    aggregate `PR Gate`, CodeQL, and `Lint PR title` with strict
    up-to-date status checks. The title-lint workflow triggers on PRs against both branches.
    A required context blocks merging if its workflow cannot trigger for that base branch (#1868). Admin
    bypass remains enabled for emergency override; normal changes land
    through PRs.

- `.github/workflows/codeql-analysis.yml`: GitHub CodeQL static analysis uses the `security-extended` query suite for Python and JavaScript.
  It runs on pushes to `main` and `dev`, pull requests against either protected branch, and a weekly schedule. Least-privilege permissions (`contents: read`,
  `security-events: write`, `actions: read`); no `pull_request_target`.
  `.github/codeql/codeql-config.yml` includes synthetic scenario fixtures;
  private training targets are maintained and scanned in their owning repositories.

- `.github/workflows/pr-title-lint.yml`: pull-request title validation
  against the conventional-commit shape Release Please consumes. It runs
  on PRs targeting `dev` and `main`, the two branches whose protection
  requires the `Lint PR title` context. On `dev` the lint guards the
  release signal: squash-merging a feature PR makes the validated title
  the single commit subject Release Please reads once the change reaches
  `main` (ADR-042-R4). On `main`, the promotion PR uses a merge commit and preserves the feature commits.
  Its title is not a release signal. The lint runs there to report the required context. Allowed
  types: `security`, `added`, `changed`, `deprecated`, `removed`, `fixed`,
  `feat`, `fix`, `chore`, `docs`, `refactor`, `test`, `ci`, `build`,
  `perf`, `revert`. Subject must start with a lowercase letter.

- `.github/workflows/deploy.yml`: validation router. Pull-request, merge-group,
  push, and manual `workflow_dispatch` events run GitHub-hosted validation only
  (`changes`, `precommit`, `quality`, `accessibility`, `pr-gate`). No GitHub
  Actions workflow deploys a tenant on AWS (ADR-073) or GCP (ADR-070, #2672).
  A manual `workflow_dispatch` forces the full test matrix and stack smoke in
  `_quality.yml`. The router passes `skip_tests: false` literally into
  `_quality.yml`; commit-message flags such as `[skip tests]` are not
  accepted on protected branches. Inside `_quality.yml`, `skip_tests` may
  only skip unit-test, coverage, SonarCloud, and stack-smoke jobs; lint,
  ADR conformance, IaC security, and other architecture gates always run
  (ADR-003-R2, #760).

- AWS ECR image identity: first-party AWS ECR repositories are immutable.
  `deploy.py aws-deploy` copies each release image into ECR by digest, and
  the chart consumes `repo@sha256` references (ADR-073).

- `.github/dependabot.yml`: weekly dependency PRs across every uv, npm,
  github-actions, and pre-commit package root in the repo; every
  block targets the `dev` integration branch. Each package root needs one block whose directory holds a manifest.
  The uv block at `/` owns the root workspace `uv.lock` and all its members.
  Each Python package outside the workspace has its own block (#3061).
  Dependabot ignores a block whose directory does not exist, leaving that root unwatched. The SPA
  (`shifter/shifter_platform/frontend`) is a separate npm root from
  `shifter/shifter_platform` and carries its own block; the latter does
  not reach it (#1880).

- `.claude/hooks/adr_guard_hook.py`: Claude post-edit validation

- `AGENTS.md`: Codex repo-local policy. Points at `.ground-control.yaml`
  and `.gc/plan-rules.md` for Ground Control workflow context
  (canonical GitHub repository, requirements, current MCP entrypoints,
  and plan rules); enforcement of ADR rules still lives here.

- `.ground-control.yaml` and `.gc/plan-rules.md`: Ground Control
  workflow configuration and mandatory plan constraints. The
  `github_repo` value is the canonical GitHub target for agent issue,
  PR, CI, and traceability operations. The `routing.stages` block configures
  the explicit `provider`, `model`, `effort`, and `access_program` for each
  Ground Control workflow stage while keeping the
  workflow's gate contract in `.gc/plan-rules.md`. The configured
  completion boundary is the root `make test` target; `make policy`
  composes the existing ADR, import, diff, and changed-document checks
  required by the synchronized pre-PR gate. Issue #3163 replaced the legacy
  `enabled` and `default_provider` keys with the 16 explicit stage entries
  from Ground Control (PR #2210).
  Issue #1581 removed the stale `default_fallback` key after the upstream schema removed it without a migration. See
  `docs/technical/dev/adr-enforcement.md` for how whole-file validation
  makes an unrecognized key fail closed. The retired
  `workflow.test_quality_review` block was removed in #2122 because the
  current Ground Control schema no longer accepts the separate reviewer.
  Issue #3041 removed the disabled `workflow.review_disposition` block and
  the unsupported `pre_push_cap` and `max_diff_bytes` review settings.
  The current Ground Control workflow requires a maintainer decision after
  pre-push review. Pre-commit, CI, and SonarCloud still apply.

- `.mcp.json`: the repository MCP launch contract runs the released `grndctl`
  package (`grndctl mcp`) instead of a mutable source checkout. This keeps the
  server version aligned with the installed workflow skills while preserving
  the repository's other MCP servers.

- `.importlinter`: Python package-level architecture contracts

- `.tflint.hcl`: Terraform lint configuration with `tflint-ruleset-google`
  plugin. The initial rule set is intentionally conservative so it can
  hard-fail on current signal without immediately breaking on unrelated
  legacy Terraform debt.

- `.gitleaks.toml`: secret scanning configuration

- `sonar-project.properties`: SonarCloud project configuration.
  `sonar.html.fileHeader` enforces the ADR-015 file-header convention
  on HTML templates by failing `Web:HeaderCheck` on any template that
  does not begin with the canonical two-line SPDX Django-comment
  header. Bootstrap-specific `sonar.issue.ignore.multicriteria` entries are limited to `scripts/bootstrap/**`.
  They cover subprocess argv false positives, fixed CIDR defaults, generic size rules, and scanner-consumed inline pragmas.
  Bootstrap retains Ruff, pytest+coverage, Bandit, and ADR checks through its owning quality gates.

- `.kube-linter.yaml`: Kubernetes security and best-practice linting
  configuration (enforces ADR-006 checks)

- `Checkov`: Terraform and Kubernetes IaC security scanning. ADR-004-R11
  makes the Terraform CI path a blocking gate using
  `platform/terraform/.checkov.yaml`; the rendered Kubernetes path is also blocking in the `security-k8s` job.
  Accepted-risk waivers MUST have an entry in `docs/adr/exceptions.yaml`
  with owner, reason, expiry, affected paths, and the Checkov policy ID.

- `scripts/checkov_policies/`: the Shifter custom Checkov policies
  (`CKV_SHIFTER_*`). The `security-iac` job loads them in the blocking scans of
  `platform/terraform/` and `shifter/engine/provisioner/terraform/`. It runs
  their tests in `scripts/tests/checkov_policies/` first. Since #2878, they
  replace the repo-native `scripts/check_tf_*` Terraform checkers.

- `scripts/checkov_policies/shifter_rds_security.py`: ADR-004-R12 RDS
  hardening policies CKV_SHIFTER_1 and CKV_SHIFTER_2 for the first-party AWS RDS
  instances. They require literal IAM DB auth enablement and an explicit
  non-empty CA certificate identifier, in addition to the Checkov RDS policies.

- `scripts/checkov_policies/shifter_iam_ssm_range_scope.py`: ADR-004-R17 policy
  CKV_SHIFTER_50 for SSM Parameter Store grants on the shared range guest
  instance role. It rejects Resource wildcards across the environment or range
  segment, for example `parameter/shifter/*/range/*` and an unbounded
  `parameter/shifter/<env>/range/*`. It guards the #1178 cross-tenant
  credential-access fix.

- ADR-004-R21's legacy guest-role issuer and dedicated checker have been removed.
  Issue #2909 removed the broker (ADR-068). ADR-064 defines the keyless, predict-only guest model identity.
  The general IAM checks remain.

- ADR-004-R25 is retired (#2878). The per-range VPN gateway and VPN NLB were
  removed with the legacy AWS range module. The VPN parts of the IAM role-naming
  and ELB scope checks were retired with them, and no rule replaces them.
  `scripts/checkov_policies/shifter_iam_role_naming.py` policy CKV_SHIFTER_207
  requires the CI role permissions boundary to deny IAM on every resource, with
  no resource carve-out. The only exception is the exact reviewed
  `iam:PassedToService` condition.

- `scripts/adr_guard/adr_guard.py` `mcp-no-shell-exec` check:
  flags any file under `mcp/` (`.js`, `.mjs`, `.cjs`) that imports
  `child_process` (any shape: named, default, namespace, CommonJS
  destructure, or bare-`require` property access, with or without
  the `node:` prefix) AND uses one of the shell-string call shapes:
  `execSync(...)`, `exec(...)`, an `execSync as <alias>` rename
  used as `<alias>(`, or `spawn`/`spawnSync`/`execFile`/
  `execFileSync` invoked with `{ shell: true }`. String literals and comments become whitespace while newlines remain intact.
  Separate helpers handle code, line comments, block comments, and strings.
  Thus, `"https://..."` URLs cannot erase real call sites.
  Commented-out call sites and strings containing `execSync as run` cannot trigger the check or create false aliases. The check is a cheap pre-commit
  backstop; motivated bypasses such as `const run = cp.execSync;
  run(...)` are outside its reach by design and rely on code
  review. Enforces ADR-010-R1 with no current exceptions—
  `mcp/ngfw/*` migrated to argv-array helpers via the shared
  `mcp/shared/aws-helpers.js` module in #759, alongside the
  original `mcp/ops/*` migration in #763.

- `scripts/adr_guard/adr_guard.py` `boundary-mock-policy` check:
  enforces ADR-019-R1 for Python tests. The checker statically parses
  tracked test files for `patch()` / mock `.patch()` string targets and
  statically resolvable `patch.object(imported_module_or_class, ...)`
  calls. Targets rooted in first-party Python modules are rejected unless
  their `(test file, target)` count is already present in
  `scripts/adr_guard/boundary_mock_baseline.json`.
  A first-party root is a package or module whose directory is not a package.
  A nested name, such as `shared.cloud.kubernetes`, does not make the external `kubernetes` library first-party. Patches against real
  process/network/cloud/framework transport boundaries, such as
  `subprocess`, `boto3`, HTTP clients, SMTP/socket/SSL, and channel-layer
  transports, remain allowed. The baseline is a ratchet: reduce counts when rewriting legacy mock-coupled tests.
  The check compares the committed baseline with the branch reference.
  New topology-coupled tests cannot increase counts without a dated ADR exception. During initial adoption, a base branch without the baseline
  file starts the ratchet from the first merged baseline.

<!-- Original #957/#885 migration evidence is preserved verbatim. Only this historical span is excluded from Vale. -->
<!-- vale off -->
> **Historical migration evidence.** These notes record the test transitions for #957 and #885.
> They preserve original paths, observations, and outcomes, including components later removed.
> They are not an inventory of current tests or runtime behavior.

### ADR-019 baseline reduction (#957)

Issue #957 rewrites the remaining non-decomposed mock-coupled test suites
to behavior tests (drive a public entry point; assert outputs / ORM state /
responses) and shrinks `boundary_mock_baseline.json` accordingly. Each group
of suites lands as its own commit that removes the corresponding baseline
entries. Completed so far:

- `scripts/bootstrap`: issue #687 mechanically split the legacy
  `test_deploy.py` suite into behavior-focused files. The ADR-019 baseline
  entries were redistributed to the new paths with a dated exception because
  the ratchet keys on `(test file, target)`; after porting the latest dev
  GCP/GDC tests, the aggregate bootstrap allowance shrank from 215 to 214 and
  the deleted `walkthrough_git_commit` seam was not carried forward.

- `mission_control`: core range API, agents, models, and page-view suites
  (`test_range_api*`, `test_agents`, `test_models`, `test_views`,
  `test_engine_models`); engine-service view suites (`test_engine_services`,
  `test_engine_services_lifecycle`) and `test_asset_hierarchy`; the SNS->
  WebSocket handler suite (`test_handlers`), driven against the real in-memory
  Channels layer; the agent-upload and experiment-script view suites
  (`test_views_uploads`, `test_views_files`), with S3 mocked only at the `boto3`
  boundary and the validation / error-sanitization / authorization paths driven
  for real; the Guacamole token-readiness retry suite
  (`test_guacamole_readiness`), mocking the HTTP exchange at the real `urllib`
  boundary and recording backoff sleeps via `monkeypatch` instead of a
  first-party `time.sleep` patch.
- `engine`: range-lifecycle service suites (`engine/services/test_create_range`,
  `test_cancel_range`, `test_destroy_range`, `test_pause_range`,
  `test_resume_range`), driven against real `Range`/`Request` rows. ECS is a
  no-op for create/destroy; pause/resume require a successful dispatch, so they
  configure ECS via `override_settings` and mock the AWS task runner at the
  `boto3` boundary. Range-query suites (`test_get_range_status`,
  `test_get_instance_ips_by_uuid`) read real rows' `provisioned_instances`. The
  SNS event handler suite (`engine/test_handlers`) drives the handlers against
  real `Range` rows and asserts the persisted status/timestamp updates + audit
  row. The ECS task-dispatch suites (`engine/ecs/**`) drive the real
  `shared.cloud` task runner with AWS configured via settings and the ECS client
  mocked only at the `boto3` boundary, asserting the dispatch contract reaching
  `boto3` (cluster / task definition / container / command line / network
  config); the local-provisioner routing is driven over the real
  `subprocess.Popen` boundary, and the GCP path drives the real config/env
  units (`_get_engine_task_config`, `_get_gcp_provisioner_env_overrides`) rather
  than mocking the runner factory. The SSH/secrets/NGFW service suites
  (`engine/services/test_secrets`, `test_get_rdp_connection_info`,
  `test_connect_ngfw_terminal`, `test_destroy_ngfw`, `test_ngfw_lifecycle`, and
  `engine/ssh/test_ssh_connection`) drive real `Request`/`Instance`/`Range` rows
  with the SSH key/RDP secret fetched over the `boto3` Secrets Manager boundary,
  the NGFW teardown/lifecycle dispatched over the real `engine.ecs` boto3 path,
  and the SSH transport mocked at the third-party `asyncssh` library boundary.
  `test_get_ssh_connection_info` and `test_connect_terminal` are also driven
  against a real active `Range`: the underlying service previously resolved the
  range with a `provisioned_instances__contains` JSON lookup that the SQLite test
  backend cannot execute (`NotSupportedError`); it now resolves the user's active
  range via `Range.get_active_for_user` (consistent with
  `get_rdp_connection_info`), removing the non-portable query. With these, the
  engine group carries no remaining ADR-019 baseline entries.

- `cms` (core): range-service suites (`test_services_range`,
  `test_services_range_destroy_cancel`, `test_services_range_pause_resume`,
  `test_services_range_lifecycle`). These drive the real CMS services through the
  full hydrate -> engine -> persist stack against a real DB: a custom DB
  `Scenario` hydrates a windows-agent range, engine ECS is unconfigured so
  create/destroy/cancel are no-ops, and pause/resume configure ECS with the AWS
  task runner mocked at the `boto3` boundary. Assertions are on persisted cms
  `RangeInstance` / engine `Range` state, `AuditLog` rows, and the returned
  `RangeContext`. The event-handler suites (`test_handlers`, `test_handlers_ngfw`)
  drive `process_event` / `process_range_event` / `process_ngfw_event` against
  real `RangeInstance`/`Request`/`Instance`/`App` rows and assert the persisted
  status (and `App.data.serial_number`) updates; the range handler's CTF bridge
  is verified by connecting a real receiver to the `range_status_changed` signal,
  and dispatcher routing is verified through each sub-handler's real effect
  Legacy experiment routing was removed by ADR-027 / issue #1195, so dispatcher
  routing no longer includes the deleted experiments handler.
  The presigned-upload lifecycle suites
  (`test_services_upload`, `test_services_upload_cancel`,
  `test_services_upload_complete`) drive `initiate_upload` / `cancel_upload` /
  `complete_upload` against a real user, real quota/extension validation, and a
  real signed upload token (round-tripped through `generate_scoped_upload_token` /
  `verify_upload_token` rather than patched): `initiate_upload` asserts the issued
  token's verified payload; `complete_upload` runs the full verify -> header-inspect
  -> tag -> `create_agent` stack and asserts the persisted `AgentConfig`/`AuditLog`,
  the magic-byte-mismatch delete-and-abort, and that rejection logs do not leak
  header bytes; S3 (presign / head / range-GET header read / tag / delete) is
  mocked only at the `boto3` boundary. The `cms.services` suites
  (`test_services`, `test_services_storage`, `test_services_agents`,
  `test_services_scenarios`, `test_services_ngfws`) drive the agent / storage /
  range-projection / scenario / NGFW service entrypoints against real rows: the
  range-projection IP overlay reads a real engine `Range`'s
  `provisioned_instances` through `engine.services.get_instance_ips_by_uuid`;
  the scenario services drive the real registry (built-in templates + DB customs);
  the NGFW services drive real `Credential` / `Request` / `Instance` / `App` rows
  and the seeded `panw-ngfw` catalog + `deployment_profile` / `scm` credential
  types, with `create_ngfw` running the full resolve -> provision -> hydrate ->
  dispatch stack (engine NGFW provisioning is a no-op under unconfigured ECS) and
  the engine-error path driven by a real engine NGFW instance with an attached
  range. Impossible-state defensive tests (the ORM returning `None` / a
  wrong-typed object / a list of dicts) and generic unexpected-exception re-raise
  tests are dropped per the boundary-mock-policy intent (ADR-019). The model and
  scenario-hydrator suites (`test_models`, `test_credentials`,
  `test_models_agent_config`, `test_models_asset`, `test_models_operating_system`,
  `test_models_range_instance`, `test_models_subnet`, `test_scenario_hydrator`)
  drive real rows for the ORM-dependent cases—Credential/CredentialType
  create/uniqueness/cascade/PROTECT, `active_for_user` soft-delete filtering,
  `RangeInstance` create/query/`select_related`, `OperatingSystem.get_for_extension`,
  and the `Subnet` terminal soft-delete invariant—keeping the field-inspection
  and in-memory property tests as-is. `test_scenario_hydrator` drives the real
  `hydrate_scenario` against real DB `Scenario` rows (loaded through the real
  registry) and real `AgentConfig` rows, exercising `from_agent` OS resolution and
  agent embedding. With these the `cms` core area carries no remaining ADR-019
  baseline entries.

- `cms/experiments`: ADR-027 / issue #1195 removed the legacy experiments app,
  its script-upload surface, websocket/event handlers, bridge tests, and
  ADR-019 baseline allowances. New experiment capability must arrive through a
  new accepted design rather than restoring these deleted suites or their
  first-party patch baselines.

- `management`: the service suite (`test_services`) drives `log_activity` /
  `get_user_profile` / `mark_user_deleted` / `create_user_profile` /
  `save_user_profile` / `update_cognito_sub` against real `UserProfile` /
  `ActivityLog` / `AuditLog` rows (accounting for the `post_save` signal that
  auto-provisions a profile), with the real duplicate-profile `IntegrityError`
  exercised directly and generic fault-injection tests dropped; `test_apps`
  verifies the profile signal wiring through its real effect (creating/saving a
  user provisions a profile) rather than asserting `post_save.connect` shapes;
  and `test_check_model_fks` drives the real management command against the real
  (clean) model graph and exercises the violation-count path via the real
  `compute_stats`. `management` was added to the `enable_log_propagation` fixture
  so its service logs are observable by `caplog`.

- `shared`: the cloud-storage adapter suites
  (`shared/cloud/test_aws_storage`, `test_gcp_storage`) drive the real
  `AWSObjectStorage` / `GCPObjectStorage` (including their real `_get_client`
  region/endpoint/client resolution) and mock only the SDK boundary—
  `boto3.client` and `google.cloud.storage.Client` respectively—rather than
  patching the first-party `_get_client`. `shared/test_email` drives the real
  `send_email` through the real thread pool and asserts the locmem outbox
  instead of patching `shared.email.send_email`. `shared/test_notifications`
  drives the real in-process `InMemoryChannelLayer` (a real channel is
  subscribed to the user/topic group and the dispatched event is received off
  the layer) instead of patching `get_channel_layer` / `async_to_sync`; the
  `IntegrityError` race-fallback test is dropped because the unique constraint
  exactly matches the `get_or_create` lookup, so the fallback is reachable only
  via a genuine multi-connection race or by mocking the first-party manager.
  `shared/test_audit_store` drives the real audit functions against
  real `AuditLog` rows (asserting the persisted row) instead of patching
  `AuditLog.log`, with the swallow path exercised via a real non-JSON payload
  fault. With these, the `shared` area carries no remaining ADR-019 baseline
  entries.

- `mission_control` Guacamole connection-URL endpoints
  (`test_guacamole_ssh`, `test_api_instance_ssh_url`, `test_api_ngfw_ssh_url`,
  `test_views_guacamole`): drive the real views → real `engine.services`
  (`get_ssh_connection_info` / `connect_ngfw_terminal` /
  `get_rdp_connection_info`, against real READY `Range` rows and real NGFW
  `Instance` / `Request` rows) → real `mission_control.guacamole` URL builders
  (real AES/HMAC sign-and-encrypt). Only the cloud/network boundaries are
  mocked: the boto3 Secrets Manager client that yields the SSH/RDP secret and
  the urllib Guacamole `/api/tokens` POST. Assertions read the returned URL and
  the decrypted payload that was actually POSTed, instead of patching
  `engine.services.*` / `mission_control.guacamole.*` / the bootstrap enqueue.
  Generic fault-injection tests are replaced with real-boundary equivalents
  (a Secrets Manager `ClientError` drives the 500 path; an invalid signing
  secret drives the URL-build failure; a real exhausted bootstrap-worker
  semaphore drives the 503); the unreachable range-SSH `PermissionError`
  defensive branch is dropped. Shared cloud/Guacamole boundary helpers live in
  `tests/mission_control/conftest.py`.

- `mission_control` NGFW management pages (`test_views_ngfw`,
  `test_ngfw_detail`): drive the real list/wizard/deprovision/detail HTML views
  and the create/list/destroy JSON APIs → real `cms.services` NGFW entrypoints
  (`list_ngfws` / `get_ngfw` / `create_ngfw` / `destroy_ngfw` /
  `list_credentials`) against real `App` / `Instance` / `Request` / `Credential`
  rows → the real templates and JSON, instead of patching the cms service
  functions and `render`. Engine NGFW provisioning is a no-op (ECS unconfigured),
  so no cloud mock is needed. NGFW App/credential factories live in
  `tests/mission_control/conftest.py`. Driving the real `ngfw_detail` render
  surfaced (and this PR fixes) a pre-existing product bug the old
  mocked-`render` test hid: `ngfw_detail` passed `int(cms NGFWAppContext
  .instance_id)` (a CMS Instance UUID coerced to a 128-bit int) to
  `get_ranges_for_ngfw`, which filters the engine `Range.ngfw_instance` (a
  64-bit int FK to the engine NGFW Instance)—different id spaces, so the
  detail page 500'd on SQLite / showed no linked ranges on Postgres. The view
  now correlates via the shared provisioning `request_id` (exposed on
  `NGFWAppContext`), and `get_ranges_for_ngfw` resolves the engine NGFW Instance
  from that request_id and returns the `LinkedRangeContext` projection the
  template already expects. `test_ngfw_detail` asserts the real linked-ranges
  render end to end.

- `mission_control` consumers + misc (`test_context_processors`, `test_oidc`,
  `test_health`, `consumers/test_range_status_consumer`,
  `consumers/test_ssh_consumer`, `consumers/test_ssh_consumer_capacity`): the
  `active_range` context processor is driven against real `RangeInstance` rows
  (the stored `range_spec` controls the projected instances, real group
  membership decides `is_ctf_participant_only`, and runtime private IPs come
  from a real linked engine `Range`) instead of patching `get_active_range` /
  `is_ctf_participant_only` / `logger`. `test_oidc` drives the real
  `ShifterOIDCBackend.create_user` / `update_user` / `_update_cognito_sub`
  (real mozilla base + real `update_cognito_sub` / `audit_auth_event`),
  asserting persisted flags / `UserProfile` / `AuditLog`. `test_health` drives
  the real channel-layer probe over the in-process `InMemoryChannelLayer` and
  the real missing-default-layer path (third-party `health_check` backends are
  still patched for the DB/cache failure cases—those are real boundaries).
  The WebSocket consumers drive the real `connect_terminal` /
  `get_range_by_request_id` / `audit_session_event` against real READY `Range`
  rows (`@pytest.mark.django_db(transaction=True)` so `sync_to_async` sees the
  committed rows), mocking only the boto3 Secrets Manager and the asyncssh
  transport boundary; the range-lookup connect paths are additionally covered
  real by `tests/integration/engine/test_consumers_integration.py` and
  `tests/integration/asgi/test_terminal_ws.py`. Generic/impossible-state and
  incidental-logging tests are dropped per the policy intent.

- config / documentation / integration / views misc (`config/test_logout`,
  `documentation/test_views`, `integration/engine/test_range_lifecycle`,
  `views/test_launch_range_scenarios`): `test_logout` drives the real
  `logout_view` through the test Client with a real session (the real Django
  `logout` flushes it) instead of patching `config.views.logout`.
  `documentation/test_views` drives the real `doc_index` render and asserts the
  captured `response.context` (nav_tree / active_nav) instead of patching
  `documentation.views.render`. `test_range_lifecycle` drives the real
  `get_rdp_connection_info` → `get_rdp_password` over the boto3 Secrets Manager
  boundary instead of patching `engine.services.get_rdp_password`.
  `test_launch_range_scenarios` drives the real `mission_control:launch_range`
  endpoint → real `cms_list_scenarios` / `cms_get_agent` / `cms_create_range`
  against a real custom hydratable `Scenario` + a real Windows `AgentConfig`
  (engine provisioning is a no-op, so the range stays `provisioning`), with the
  real-boundary CMSError paths (a second launch hits "already have an active
  range"; an unknown agent classifies to a safe message) and `caplog` for the
  success/failure log assertions, instead of patching `cms_create_range` /
  `cms_list_scenarios` / `cms_get_agent` / `logger`.

### Refactor-survival demonstration (#957)

The point of the boundary-mock policy is that behavior tests survive refactors
that mock-coupled tests would not. To demonstrate this concretely, the
`generate_username` Django-username validator was moved out of the OIDC backend
module (`config/oidc.py`) into its own `config/username.py`, and the single
topology reference (`OIDC_USERNAME_ALGO = "config.username.generate_username"`)
was updated. The `tests/mission_control/test_oidc.py` `ShifterOIDCBackend`
behavior tests—which exercise `generate_username` only through the real OIDC
`create_user` / `update_user` login flow (via `OIDC_USERNAME_ALGO`), never naming
the function's location—pass **unchanged** across the move. Only the function's
own direct unit tests (`TestGenerateUsername`) updated their import to follow it.
A mock-coupled test that had patched `config.oidc.generate_username` would have
broken on the move; the behavior tests did not.

Decomposition-owned suites are out of scope here and land with their own
issues: provisioner (#946), `ctf/**` (#885, #886, #889-#891), and
`cms/scenario_editor/**` (#887, #888). The legacy `cms/experiments`
decomposition path was removed by ADR-027 / issue #1195.

### ADR-019 baseline reduction (#885)

Splitting `ctf/views.py` into the `ctf/views/` package (#885, `python:S104`)
removed every first-party `ctf.views.*` patch the CTF view tests carried. The
view tests that drove role/render/participant resolution by patching
`ctf.views.get_user_role`, `ctf.views.render`, `ctf.views._get_active_participant`,
`ctf.views._get_participant_for_challenge`, and `ctf.views._resolve_bracket_filter`
were rewritten to behavior tests: organizers are driven through real group
membership (so the real `get_user_role` resolves), and the render / participant
/ bracket paths run for real under `@pytest.mark.django_db` with the conftest
user/event/participant fixtures (services mocked only at their already-tracked
boundary). The corresponding 11 `ctf.views.*` entries were removed from
`scripts/adr_guard/boundary_mock_baseline.json` (ratchet shrink).

<!-- vale on -->

## Adding A Rule

1. Add or update the ADR record. Write the rule text under a `### <rule-id>` heading.
2. Add the rule identifier and its check identifiers to the ADR entry in `index.yaml`.
3. Implement or wire a check in `scripts/adr_guard/adr_guard.py`.
4. Document the user-visible mechanism in `docs/technical/dev/adr-enforcement.md`.
5. If the rule cannot be enforced yet, add a dated exception in `exceptions.yaml` instead of leaving it implicit.

## Exception Format

Exceptions are explicit and time-bounded:

```json
[
  {
    "rule_id": "ADR-005-R1",
    "owner": "platform",
    "reason": "Temporary migration window",
    "expires_on": "2026-06-30",
    "checks": ["cloud-factory-seam"],
    "paths": ["shifter/shifter_platform/shared/cloud/gcp/*"]
  }
]
```

Expired exceptions fail `adr_guard`, and they also stop suppressing: once
`expires_on` has passed, the entry no longer covers its violations and those
findings resurface on their own. An entry whose `expires_on` is missing or
unparseable never suppresses anything, so a malformed date cannot buy
open-ended cover. `expires_on` is inclusive: the exception is live through that
date and dead the day after.

### Removed broker contracts

Issue #2909 removed the model broker and its model-access control subsystem ([ADR-068](068-model-access-broker-parked.md)).
The broker installer projections, Helm renders, enrollment delivery, overlay handling, and their checks were removed with it.
Keyless-direct is the only guest model path ([ADR-064](064-default-range-model-access.md)).

The external-runtime test-quality repair makes toolchain-dependent checks
selectable with the `integration` marker while retaining them in default CI runs.
The bootstrap/GCP script jobs explicitly provision their rendering tools. Chart
security checks assert the default-deny policy bodies for every provider profile,
including the isolated plugin namespace. See [testing guidance](../dev/testing.md).

The chart enrollment schema admits the generic cloud endpoint projection: a
GCP guest VIP or AWS guest endpoint CIDRs alongside the shared TLS enrollment
settings. Its closed property list continues to reject undeclared settings.
Real Helm schema tests cover both cloud contracts.

Development-branch integration preserves address-keyed subnet reservations and
pre-mutation cleanup across the external runtime seam. Model enrollment now
activates pending grants only on one-use token exchange, and re-enrollment
revokes old request authority. Accounting retains complete billing evidence,
hard request deadlines and owner-first locks alongside request reconciliation.

The latest hook cleanup retains fast syntax/format checks, pure-Python IAM and
network scoping guards, and secret/identifier hygiene. Full tests, type checks
and external infrastructure scanners remain in CI. Retired scenario-role checks
and private-content exclusions are not restored by development-branch merges.

Issue #2909 removed the AWS model-broker module, its validation inventory entry, and the broker and control listeners. EC2 secret categories derive
from a closed authentication-method set. Secret scanning remains enabled without
a suppression for these category identifiers.

The isolated GKE plugin pool uses the version-6 Google beta provider required
for sandbox configuration. Module contract tests pin the same provider family
as both deployment roots, so a newer module-only schema cannot mask an invalid
deployment configuration. Native range power capabilities are refused before
legacy worker dispatch because native realization has a separate member inventory.

The runtime security annotations cover Sonar's wildcard-listener and shared temporary-directory findings.
The plugin `/tmp` is a per-pod memory volume with a size limit.
Host mounts are denied.
These scoped annotations retain those deployment controls and their contract tests.

The GCP image validator's custom role includes instance metadata and label writes
required when creating its disposable candidate and scanner VMs. SSH keys stay
instance-local with project keys blocked; both VMs retain no service account,
no OAuth scopes, and no external IP. This does not grant project metadata writes
or service-account attachment permissions.
Instance listing and Compute project readback support the existing gcloud
IAP/SSH/SCP transport; the role retains no project metadata write permission.
The runner starts its IAP listener without a one-shot guest connection check;
bounded SSH/LDAP probes still gate validation through first boot and reboot.
An exited tunnel process fails promptly instead of consuming the boot timeout.

## Deployment configuration cleanup

GCP platform execution now uses one root with explicit environment var-files
and separate `TF_DATA_DIR` metadata. State prefixes, resource addresses and
provider locks remain unchanged. The Terraform validation inventory covers
that common root. Kustomize runtime patches lived in one component until
#2571 removed the Kustomize tree (see [GitHub-less GCP deployment](#github-less-gcp-deployment-adr-070)).

Unused connector templates and the drained standalone workshop root are
removed with their dedicated CI responsibilities, structural tests and stale
exception paths. Maintained Terraform, workflow, Kubernetes and secret checks
remain in force. Optional portal CTFd retains its named owner and working
caller. Retired AWS profile admission is removed from
bootstrap and the installation registry; its published artifact is regenerated.
See the [design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/deployment-root-consolidation-2089.md) and
[operator recovery procedure](../dev/deployment-configuration.md).

The earlier repository rename selected `Brad-Edwards/bigrae` at that time.
The current canonical GitHub target is the `github_repo` value in `.ground-control.yaml`.
ADR-069 separates runtime context, upstream identity data, and deployment trust anchors. This changes repository routing, not
platform resource names or the Ground Control project identity. Existing
Ground Control connections must restart after the origin changes; their launch
identity remains immutable during a connection.

Before #2571, Kubernetes quality jobs rendered standalone Kustomization roots
and validated Components through their consuming overlays. #2571 removed the
Kustomize tree and that regression test; the quality jobs now render the Helm
chart.

Artifact provenance checks, bootstrap/tool defaults and foundation repository
inputs follow the authorized rename. Reusable workflow trust still requires
the exact canonical repository, workflow path and immutable revision; foreign
libraries remain rejected by native Terraform tests.

## GitHub-less GCP deployment (ADR-070)

[ADR-070](070-github-less-gcp-deployment.md) records the GitHub-less GCP
deployment model of #2571. The registry adds ADR-070 and revises ADR-003-R5,
ADR-003-R6, ADR-004-R5, ADR-004-R9, ADR-004-R11, ADR-004-R23, ADR-006, ADR-007,
ADR-033-R2, ADR-035-R1, ADR-037, ADR-053-R3, and ADR-069-R3. Evidence entries
that named the removed Kustomize tree now name the chart templates or the deploy
command modules.

The guardrails change as follows:

- The `release-workflow-provenance` check runs at the fast and ci levels. It
  reads `.github/workflows/release-gcp.yml` as data and fails closed. It requires
  `workflow_dispatch` and `workflow_call` as the only triggers (#2660). The only
  caller is the `release-gcp` job of `release-please.yml`. That workflow starts
  only on a push to `main`, and the job runs only when a release tag points at
  the pushed commit. An unconditional `release-commit` step after the Release
  Please action finds that tag and gives the version and the commit. The job
  inherits no secrets. Each publishing job must bind the `gcp-release` Environment and run on a GitHub-hosted runner.
  It must reject every ref except release refs before its first publishing step. It also requires SHA-pinned actions, an SBOM and
  maximum provenance for each pushed build, and an attestation of each built
  digest with `push-to-registry: true`.

- The `shifter_gcp_wif_trust` Checkov policies cover the closed impersonation grant. They reject a default on `github_repository_id`,
  `github_owner_id`, and `purpose_contexts`. The resolved-plan verifier, `scripts/bootstrap/gcp_resolved_plan.py`, requires
  no WIF provider when no federated subject exists, and exactly one provider
  otherwise. It also requires the token-creator grants to equal the named
  principals.

- The Helm chart is the only Kubernetes renderer. `k8s-schema` renders every
  supported values file and runs `kubeconform -strict` with a CRD catalog pinned
  to one commit. `chart-lint-security` runs `helm lint` and kube-linter on the
  same renders, and `security-k8s` runs Checkov on them. The `k8s-lint` job and
  the `validate-gcp-manifests` action are removed. The ADR guard Kubernetes
  checks read only the chart renders.

- The CKV_K8S_35 and CKV_K8S_38 exceptions now point at the chart Deployments
  that carry their annotations. Their justifications and expiry dates do not
  change. The
  CKV_K8S_43 exception is removed, because the chart pins each image by digest.

- `no-populated-secret-env-files` scans tracked `*-secrets.env` files under
  `platform/`. The pre-commit hook `adr-guard-gcp-overlay-identity` is now
  `adr-guard-gcp-deploy-identity`, and `no-live-gcp-deploy-identity` scans the
  chart values files.

- The `gcp_deployer` quality unit routes `platform/deployer/**` to
  `container-images-lint-security` and to the `gcp-deployer-image` build test.

- The deploy workflow guard tests read the GCP command modules for the
  properties that `_gcp-dev.yml` held before #2571. These are the HIGH and
  CRITICAL release scan, the running-image evidence, the private input files,
  the Connect Gateway credentials, and the single range-zone input. Issue #2672
  retires `.github/workflows/_gcp-dev.yml`, `scripts/gcp/render_ci_deployment_inputs.py`,
  and the `gcp-dev` job in `deploy.yml`; `deploy-workflow-runner-exposure`
  evaluates every workflow in `.github/workflows/` and fails closed when
  `deploy.yml` is missing or any workflow is unparseable.

## GitHub-less AWS deployment (ADR-073)

[ADR-073](073-github-less-aws-deployment.md) records the GitHub-less AWS
deployment model of #2573. The registry adds ADR-073. It retires ADR-004-R20,
ADR-004-R22, ADR-004-R26, and ADR-011-R7, and it revises ADR-003-R2,
ADR-003-R5, ADR-004-R15, ADR-004-R18, ADR-004-R23, and ADR-006-R1.

The guardrails change as follows:

- The `global-iam-drift-check` and `aws-platform-renders-deploy-tfvars` checks
  and the `check_tf_runner_network` guard are removed with the workflows and the
  runner that they protected.
- The deploy-role checks read `platform/terraform/global/iam/deploy-role.tf`.
  They keep the attachment cap and the `iam_scoped` policy checks. The image-role
  checks are removed with the image role. Since #2878, the Checkov policies
  CKV_SHIFTER_203 to CKV_SHIFTER_207 in
  `scripts/checkov_policies/shifter_iam_role_naming.py` hold these checks.
- `platform/terraform/global/iam/tests/deploy-trust.tftest.hcl` proves that only
  named operator principals can assume the deploy role.
- The `CKV2_AWS_57` skip is removed from `platform/terraform/.checkov.yaml`.
  Checkov links each rotation through a direct reference to its secret.
- The provisioner job admission policy admits `range-credentials rotate` only in
  its dispatched form with an operation identity.

## Proposed dedicated on-premises deployment (ADR-075)

[ADR-075](075-dedicated-on-premises-deployment.md) records the dedicated-server design for issue #3083.
The maintainer accepted the complete stack and operating limits on 2026-12-11.
The [design](../architecture/on-prem-deployment-design-3083.md) defines architecture, identity, security controls, data flows, and recovery.
The [delivery plan](../architecture/on-prem-deployment-delivery-3083.md) records implementation boundaries and scoped supersession.

ADR-075 itself adds no executable architecture check or active exception.
Current AWS/GCP support and restricted application/Job policies remain unchanged.
The P02 foundation (#3094) adds ADR-006-R5 with exact system privileges and its admission tests.
The [foundation explanation](../architecture/on-prem-platform-foundation.md) describes the controls.
The P03 storage service (#3095) adds ADR-006-R6 for Rook/Ceph Pods, CR inputs, and StorageClasses in `rook-ceph`.
The [storage explanation](../architecture/on-prem-storage.md) describes the storage custody, TLS, and admission controls.

## Performance budget enforcement (ADR-077)

[ADR-077](077-performance-budgets-use-a-playwright-lab-profile.md) records the performance budget decision for issue #717.
Its `performance-budget-enforcement/v1` contract pins the measurement profile, sampling, tolerances, bundle accounting, and security boundaries.
The `adr-registry` check validates that contract.
The [design](../architecture/performance-budget-design-717.md) defines the architecture, data flows, and security analysis.
ADR-077 adds no active exception.
