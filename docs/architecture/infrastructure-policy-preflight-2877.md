# Infrastructure policy ownership preflight (#2877)

## Status and decision

This explanation records the design boundary for [issue #2877](https://github.com/OpenRAE/bigrae/issues/2877).
The review baseline is `abd6a5255` on `2877-infra-text-assertions`.
It does not record implementation or infrastructure qualification.

Use the existing tools and policy owners for infrastructure rules.
Keep behavioral tests that exercise application code, generated objects, admission decisions, or a running image.
Remove infrastructure source-text assertions from the Django suite without removing necessary enforcement.
Moving the same substring assertions to another directory does not meet the outcome.

[ADR-004](../adr/004-use-stack-appropriate-off-the-shelf-policy-tooling.md) already establishes the policy-tool boundary.
[ADR-003](../adr/003-adr-enforcement-is-a-required-architecture-gate.md) establishes independent architecture enforcement and smoke ownership.
No new ADR, application abstraction, or policy framework is necessary.
Repo-specific gaps belong with the existing owner, using parsed structure or observable behavior.
Built-in lint rules do not automatically replace deployment-specific policy or runtime tests.

## Current coverage and canonical owners

The directory currently contains 15 test modules and `_hcl.py`.
The issue's count and Terraform/systemd description are historical scope clues, not a deletion list.
No current test there uses `_hcl.py` or reads Terraform or systemd source.
Check callers before removing an unused helper.

Paths below are repository-relative.
Test filenames in this table are under `shifter/shifter_platform/tests/platform/` unless another directory is given.

| Current concern | Canonical owner and design boundary |
| --- | --- |
| `test_stack_smoke_job.py`: workflow wiring | `scripts/adr_guard/_guard/_workflow_model.py`, its deploy checks, and `scripts/adr_guard/tests/test_deploy_workflow.py` own workflow semantics. Reuse actionlint for workflow syntax. Evaluate permissions, event gates, path selection, and actual job invocation; a job name alone proves nothing. |
| `test_stack_smoke_job.py`: scripts and Python probes | `scripts/stack-smoke/stack_smoke.sh` owns real image startup, health, authenticated pages/WebSocket, worker heartbeats, and bounded failure cleanup. `scripts/stack-smoke/test_page_smoke.py` and `test_native_identity.py` establish a local behavior-test lane. ShellCheck owns shell diagnostics; it does not prove login, redaction, or cleanup behavior. Preserve the existing redirect-rejection behavior test. |
| `test_post_deploy_smoke_job.py` | Reuse `scripts/gcp/tests/test_render_smoke_job.py` and bootstrap command tests under `scripts/bootstrap/tests/`. `scripts/gcp/render_smoke_job.py`, `scripts/bootstrap/gcp_smoke.py`, and `shifter/installation/gcp_migrations.py` own rendering and invocation. Check generated objects and recorded commands, including waits and failures. Do not duplicate migration or smoke orchestration. `scripts/gcp/tests/test_smoke_test_gcp.py` runs `scripts/smoke-test-gcp.sh` against a kubectl double and requires the Job and Secret cleanup on success and failure. |
| `test_portal_dockerfile.py` | Existing Trivy Dockerfile scans own generic container policy. The built-image smoke owns user/HOME/cache writability, real entrypoint startup, static assets, and worker execution. Preserve hash-locked production dependency selection and shipped-pack contents through the existing export/build and catalog contracts. A successful scan does not prove these product-specific properties. The repository Trivy checks accept only one form: the export and the hashed install in one `&&` chain. Each built Python image checks its installed distributions against the production export, and the portal image checks its compiled catalogs. |
| `test_guacamole_topology.py`, `test_ctf_scheduler_startup.py`, `test_gcp_guacamole_network_policy.py` | `platform/charts/shifter/tests/` already checks rendered chart contracts. Extend that owner for values-driven replicas, scheduler identity/startup, and both directions of the portal-to-client network path. Compose configuration remains a separate input; Helm rendering cannot validate it. `scripts/compose-checks/` reads the `docker compose config` model and tests the CTF scheduler service. |
| `test_gcp_job_launcher_rbac.py` | Keep parsed RBAC and token-mount assertions. Reuse chart checks and ADR-006 security/network checks under `scripts/adr_guard/_guard/checks/`. Generic manifest lint does not prove least-privilege subjects and verbs. |
| `test_gcp_job_launcher_manifests.py` | Preserve rendered policy/binding checks and CEL evaluation. Replace CEL substring needles with accepted and rejected Job cases. The module supplies helpers to other tests; do not delete it as a unit. |
| `test_gcp_job_launcher_resource_commands.py`, `test_gcp_native_database_admission.py` | These already evaluate admission behavior. Preserve command/generation grammar and host-selected database-proxy rejection cases. They are not raw infrastructure text tests. |
| `test_feature_artifact_acquisition_manifests.py` | Preserve launcher-built Job versus admission-policy compatibility and tampering cases. This test imports application code and uses Django; do not force that dependency into a standalone chart linter. |
| `test_admission_policy_apiserver.py` | Preserve the separate `admission-apiserver` job and `scripts/admission_apiserver/start.sh`. Real API-server compilation and dry-run admission cover Kubernetes CEL semantics that cel-python and kubeconform do not establish. |
| `test_clean_checkout_posture.py`, `test_manage_entrypoint.py`, `test_import_contracts.py` | Keep these application/settings/logging/import-checker behavior tests. A substring in captured command output is not an assertion about infrastructure source text. |
| Terraform rules, if encountered elsewhere | Reuse `.tflint.hcl`, `platform/terraform/.checkov.yaml`, `scripts/check_tf_*/`, and `platform/terraform/validation-inventory.yaml`. The `scripts/check_tf_roots/` inventory drives backendless validation and native contract tests. Do not revive `_hcl.py` as an HCL parser or equate source identifiers with resolved IAM behavior. |

The existing chart contract suite has `_render` and `VALUES_FILES` in `test_chart_contract.py`.
It also has selector helpers in `policy_selectors.py` and focused database, identity, and egress tests.
Reuse these fixtures where dependencies fit; do not create another general rendering framework.
Keep Python/application parity tests in their package when they need engine imports or Django.

Additional paths affect the issue's suite-wide acceptance criterion:

- `shifter/shifter_platform/tests/config/test_i18n_configuration.py` checks Dockerfile ordering and entrypoint text.
  Preserve its middleware/settings/template tests; transfer only infrastructure policy to the appropriate owner.
- `shifter/shifter_platform/tests/config/test_openfga_ci_contract.py` checks workflow commands, Makefile selection, and shell harness text.
  Preserve mandatory OpenFGA/browser gates, service-posture selection, coverage artifact delivery, and Sonar consumption through existing workflow policy checks.
  The released-server behavior tests remain separate and necessary.
- `shifter/shifter_platform/tests/_environment_packs.py` parses Dockerfile `COPY` lines.
  The root `tests/conftest.py` uses it to stage shipped packs for application tests.
  Avoid breaking catalog/conformance fixtures or replacing the parser with a second independently maintained pack inventory.
  The shipped inbox manifest and catalog loader remain the product authority; source paths and runtime `package_ref` values are different address spaces.

Reading fixture JSON/YAML or testing generated file contents does not itself violate this issue.
Do not broaden the change to every `read_text()` call or remove the application suite's native SQL startup tests.

## Layers the design must pass

| Layer | Required constraint and existing enforcement |
| --- | --- |
| Workflow input and authorization | Reuse the workflow model's safe YAML load, `on` normalization, `_DwShapeError`, and constrained expression evaluation. Respect workflow/job/step working directories and environment precedence. Preserve read-only quality-job permissions, credential-free smoke, action pins, and trusted-event boundaries. Never execute arbitrary workflow expressions to inspect them. |
| Quality routing and config shape | `.github/quality-path-filters.yaml` and `scripts/quality_ownership/contract.py` own schema, path containment, classification, and blocking-job responsibilities. Both an artifact edit and an edit to its policy/helper must reach enforcement. Preserve `deploy.yml` caller inputs, `_quality.yml` job conditions, and final PR-gate reachability. Do not create a second changed-file classifier. |
| Kubernetes objects | Render the sole chart under `platform/charts/shifter` before checking objects. Reuse Helm lint, strict kubeconform, `.kube-linter.yaml`, blocking Checkov Kubernetes scans, and ADR-006 checks. They cover different properties. Do not validate Helm template text as deployed YAML. |
| Admission and RBAC | Preserve `failurePolicy: Fail`, binding `Deny`, namespace selection, submitter identity, independent deployment image expectations, and both inline/external parameter modes. Keep RBAC checks separate from admission checks: the API-server fixture grants its synthetic launcher cluster-admin, so admission success proves no production RBAC grant. |
| Job arguments and environment | `engine/launch_commands.py`, engine forwarding lists, `shared/cloud/sensitive_env.py`, and `shared/cloud/kubernetes/_job_manifest.py` remain canonical. Preserve allowed commands, required/optional env keys, duplicate rejection, literal versus `valueFrom.secretKeyRef` shapes, forbidden `envFrom`, and exact provider/database-mode constraints. No copied allowlist or new validator may become a competing authority. |
| Secret lifecycle and persistence | `shared/cloud/kubernetes/_secrets.py` owns per-Job Secret creation, owner references, and unwind. Keep existing tests for cleanup and least-privilege Secret verbs. This work adds no database model, repository, migration, or persisted policy inventory. Synthetic manifests must not carry real credentials. |
| Runtime configuration and entrypoint | Preserve `config/_runtime_env.py`, settings validation, environment manifest ownership, and entrypoint secret hydration. `tests/test_entrypoint_native_sql.py` already executes startup against doubles. Tests must retain production startup validation, database duty separation, and real image ENTRYPOINT behavior. Do not set test/debug bypasses to make image checks pass. |
| Host and process exposure | Preserve non-root application execution, writable HOME/cache paths, private temporary files, bounded waits, and cleanup. Pass session/token file paths through argv, never their values. Keep `--session-file`, mode-0600 handoff, loopback-only probes, redirect rejection, and synthetic identity fixtures. Never substitute host administration or live cloud calls for test doubles. |
| Errors and observability | Reuse ADR guard `Violation` in `_guard/_common.py`, quality `ContractError`/`UnknownPathError`, and native tool exit codes. Preserve application `CloudTaskError`, `manage.log_uncaught_exception`, smoke `LoginError`, and bounded/redacted failure logs. Tool failures must not become empty success results. Do not print full environments, Secrets, sessions, callback queries, or unfiltered subprocess output into CI artifacts. |

Configuration schemas remain owned by their current tools and packages.
There is no reason to introduce DTOs, controllers, service classes, an exception hierarchy, or an API error envelope for this change.
Existing runtime logging and error sanitization stay at their service boundaries.
Policy diagnostics should identify the rule, file/object, and safe reason, without embedding rejected secret values.

## Coverage gaps and guardrails

Syntax lint cannot establish script ordering, real login, successful migrations, redaction, or resource cleanup.
Helm schema checks cannot establish CEL compilation, the intended RBAC grant, or effective network connectivity.
Trivy generic Dockerfile rules cannot establish the shipped dependency set, pack set, or generated Django artifacts.

The image smoke already compares installed pack contents and conformance records against the shipped inbox manifest.
Reuse that assertion rather than adding another pack inventory.
Retain an explicit enforcement owner for each necessary property before its old assertion disappears.
A short old-rule disposition in review evidence is sufficient; do not create a permanent duplicate rule registry.

The current CEL helper turns evaluation errors into denial.
A rejected malformed Job can therefore pass for an unrelated evaluator failure.
Always keep a canonical accepted case beside rejection cases and retain real API-server validation.
Match the intended denial where the API server supplies it.
Do not treat a dead renderer, absent tool, or invalid fixture as successful security enforcement.

Some current tests skip when Helm or API-server configuration is unavailable.
Required CI lanes must supply their tools and fail if those prerequisites are absent.
An explicitly selected local unit lane may omit external integration checks.
Do not let a silent skip replace blocking coverage.

Use existing tool rules before custom policy.
For a genuine repository-specific gap, keep a narrow check at its existing owner and use a standard parser or rendered artifact.
Do not move text matching into ADR guard, add a brace-scanning HCL parser, or invent an Actions interpreter.
The ADR guard has a small system-Python/PyYAML runtime; do not import Django, cloud SDKs, or a new parser stack into it.
Its limited workflow evaluator is a policy model, not a general workflow executor.

Prove replacement policies reject changed security properties with focused negative or mutation cases.
Also prove formatting, comments, and harmless resource-label renames cannot change the result when identity is not itself the contract.
Mutating a comment or asserting that a checker function exists supplies no useful assurance.
Do not relocate tests solely to make the Django directory look clean.

## Extension seams and non-goals

Parameterize profile, namespace, launcher identity, runtime bindings, image identity, and admission parameter mode through existing fixtures and chart values.
Keep provider and database-mode differences explicit; AWS and GCP forwarding contracts are not interchangeable.
Use existing chart profile discovery and canonical render sets rather than adding a new fixed profile list.
Keep named production roles, schemas, and service boundaries authoritative when test fixtures vary.

The smoke harness already exposes image/context, timeout, page, and worker-list parameters in `scripts/stack-smoke/README.md`.
Extend that data for the next worker or route instead of copying a harness or workflow.
Terraform validation roots and toolchains belong in their existing inventory.
Any newly discovered systemd input needs its native unit verification, not execution of service-management commands on the host.
Do not add a systemd toolchain merely because the issue's historical description mentions it.

This issue does not change application behavior, deployment topology, authentication, secret delivery, database duties, or pack ownership.
It does not replace behavioral tests with linters, remove all Python tests, or rebuild the repository's policy framework.
It does not build, deploy, publish, or qualify a tenant or image as part of this preflight.
Private pack material and operational evidence remain outside public guidance and fixtures.

Implementation must preserve the existing blocking gates and update affected ADR enforcement documentation when guardrail files change.
Run the full ADR guard and relevant native checks for the eventual changed surfaces.
Workflow changes require actionlint; chart changes require the existing render/schema/security checks; Terraform changes require their native checks.
Keep Makefile, CI, hooks, tool pins, suppressions, test selection, and quality routing consistent with their established ownership.

The root `make test` aggregate does not run every dedicated smoke or admission lane.
Its success alone cannot establish that those replacement checks execute.
No weakening through soft-fail, global exclusions, swallowed errors, or unreviewed exceptions is acceptable.
