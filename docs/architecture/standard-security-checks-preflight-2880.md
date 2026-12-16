# Standard security checks: architecture preflight (#2880)

Status: pre-implementation guidance. Date: 2026-12-16.
Diataxis purpose: explanation for contributors.

[Issue #2880](https://github.com/OpenRAE/bigrae/issues/2880) requires standard tools to replace custom checks without weaker rules.
This note records boundaries and evidence, not an implementation plan.
Source inspected: `abd6a5255`; the initial worktree was clean.

No requirement UID appears in the issue.
Existing ADR-002, ADR-003, ADR-004, ADR-006, ADR-007, ADR-037, ADR-042, ADR-044, ADR-069, and ADR-070 govern this change.
No new ADR or application abstraction is needed.
Retain existing application, admission, and release contracts; this issue changes enforcement ownership.

## Design decisions

Use the existing blocking scanner jobs before adding another job or scanner.
`.kube-linter.yaml` owns KubeLinter configuration; `_quality.yml` already runs Kubernetes Checkov separately.
Helm remains the only Kubernetes renderer.
Raw chart templates are not scanner input.
Use standard built-in rules or their supported configuration before retaining custom predicates.
Writing the same Python predicate as a scanner plugin does not meet the simplification goal.

Zizmor is a suitable local candidate for workflow pinning, subject to the coverage conditions below.
It is installed locally, but the repository does not yet configure it in CI.
Use its offline mode against local workflow files; this control needs neither GitHub credentials nor remote source processing.
Keep actionlint for workflow syntax and expression checks.
Do not replace either tool with regular expressions or a new workflow parser.

Deletion depends on demonstrated rule coverage, not file count or a successful scan of compliant manifests.
Retain only residual predicates that the selected standard rules and supported configuration cannot express.
Record the exact limitation for each retained predicate.
Do not claim that every possible standard policy engine was evaluated here.
A new general policy engine is not justified merely to move bespoke predicates into another language.

## Rule coverage that must survive

The incumbents are `_deploy_workflow_action_pin.py`, `_k8s_security_manifests.py`, and `_k8s_security_network_policy.py` under `scripts/adr_guard/_guard/checks/`.
Their tests define important distinctions that generic security descriptions omit.

| Current obligation | Standard-tool boundary and remaining proof |
| --- | --- |
| Every non-local action in a credentialed workflow has a full immutable reference | Zizmor `unpinned-uses`; require SHA pins for `actions/*`, third-party actions, and remote reusable workflows. Preserve local `./` references. |
| Credential classification covers OIDC, self-hosted/computed runners, cloud-auth inputs, named secrets, forwarded secrets, and workflow-level secret env | Scanning all workflows avoids duplicating this classifier. Document this broader coverage in ADR-037; do not retain a classifier merely to avoid enforcing pins elsewhere. |
| Docker `uses:` actions require `sha256` digests | Zizmor `unpinned-images` with pedantic findings enabled. Regular mode accepts version tags. Verify the effective blocking configuration, including its persona. |
| Malformed workflow cannot pass classification | actionlint plus strict Zizmor collection; malformed YAML/schema and missing inputs must fail. |
| Deployment pod seccomp is exactly `RuntimeDefault`; container override cannot weaken it | No corresponding KubeLinter 0.7.2 template was found. Check the existing Checkov rule's exact behavior before assigning ownership; retain uncovered semantics. |
| Every normal and init container rejects privileged execution and requires explicit escalation false and root filesystem read-only true | KubeLinter `privileged-container`, `privilege-escalation-container`, and `no-read-only-root-fs` cover parts. Missing escalation false needs Checkov `CKV_K8S_20` or equivalent verified enforcement. |
| Effective `runAsNonRoot` is true AND effective UID and GID are positive integers | KubeLinter non-root is insufficient. Preserve pod inheritance and container override precedence. Booleans and strings are invalid integers. Checkov non-root/high-UID rules are not assumed equivalent. |
| Capabilities are exactly `drop: [ALL]`, with no `add` key, even empty | Configure KubeLinter's `verify-container-capabilities` template before writing code. Its all-capabilities mode covers much, but accepts empty `add` and extra drop entries; retain those exact residual distinctions unless another incumbent covers them. |
| Malformed security-context nesting and container lists fail | Strict Kubernetes schemas plus Helm values schema own shape validation. Prove coverage for scalar contexts, invalid entries, missing/empty containers, and boolean IDs. Do not retain a duplicate Kubernetes schema parser. |
| Every declared OR referenced `shifter-` namespace has default-deny for both directions | Requires cross-document namespace coverage, empty `podSelector`, both policy types, and absent/empty ingress and egress. KubeLinter `non-isolated-pod` is not equivalent. |
| Broad IPv4 and IPv6 egress is rejected, with one narrowly defined proxy exception | Preserve the existing proxy-boundary predicates and exclusion set unless standard-tool parity is demonstrated. Policy presence and PSS admission do not cover this rule. |

For network coverage, preserve `DESIGNATED_EGRESS_PROXIES` and `REQUIRED_PUBLIC_EGRESS_EXCEPT` as the existing policy authority.
The IPv4 exception requires an exact component-only selector, pod-only ingress peers, TCP 443 only, and the complete exclusion set.
It does not permit broad IPv6 egress.
Evaluate each profile's document set independently; another profile must not supply a missing policy.
The current KubeLinter job scans a directory containing all profiles together.
Do not use that combined context as proof of relational policy coverage.

ADR-006 is stricter than the Kubernetes restricted Pod Security Standard in several fields.
In particular, positive GID, a read-only root filesystem, exact capability shape, and exact seccomp placement are separate obligations.
Neither PSS labels nor admission success prove scanner parity.

## Cross-cutting layers and canonical incumbents

| Layer | Reuse and required behavior |
| --- | --- |
| Workflow trust and authorization | `.github/workflows/_quality.yml` uses hosted runners and `contents: read`. Scanner execution requires no cloud identity, secret inheritance, elevated token, or live cluster. Preserve release environment, OIDC, provenance, and runner-exposure gates. |
| Secret handling and host exposure | Use local offline scans and synthetic Helm values. Never provide a token through process argv. Never render production secret values or upload chart outputs for scanning. Tool installation follows ADR-037 checksum/hash verification. |
| Workflow and tool config shapes | actionlint, Zizmor strict collection, and native scanner configuration validation own their schemas. Unknown checks or invalid configuration must fail. Do not confuse a template key such as `privileged` with its check name `privileged-container`. |
| Values and manifest shapes | `platform/charts/shifter/values.schema.json`, `helm lint`, and strict kubeconform own validation. Keep Kubernetes 1.31.0 and the pinned GKE CRD catalog. No missing-schema escape or invalid-resource skip. |
| Render/runtime boundary | Preserve default, AWS dev/prod, and GCP dev/prod renders already used by CI. The custom guard currently scans only the four provider profiles. Keep per-profile association for relational checks. |
| CI routing | `.github/quality-path-filters.yaml` and `scripts/quality_ownership/{contract,classify_paths}.py` own path classification. New scanner config must trigger its gate; chart policy changes must trigger every gate that owns part of parity. Preserve guard self-check routing. |
| Blocking completion | `deploy.yml`'s `quality` call and `pr-gate` aggregate failures. `_deploy_workflow_plan_scope.py` protects security/lint from `skip_tests`. Keep job identifiers where possible; no soft failure, ignored exit code, or severity filter that hides required findings. |
| Diagnostics and errors | Keep native scanner diagnostics and exit codes. Residual guards reuse `_common.Violation`, `_DwShapeError`, and existing CLI/exception handling. Do not add an exception hierarchy or a scanner-result DTO. Do not dump rejected env values, whole manifests, or parser payloads into logs. |
| Exceptions and policy records | Reuse owner, reason, expiry, and path scope in `docs/adr/exceptions.yaml`. Native ignore annotations/config must not bypass that record. Avoid blanket `ignore-all` suppressions. Kubernetes Checkov and Terraform Checkov remain separate policy surfaces. |
| Persistence and observability | This is repository policy, not an application service. Native CI logs and existing review/check evidence suffice. No database, migrations, audit-event schema, dashboard, or new evidence store. |

A native scanner reporting success after finding no objects is not valid evidence.
KubeLinter exposes `--fail-if-no-objects-found` and `--fail-on-invalid-resource`; check their behavior with empty and mixed-validity inputs.
Rendering, parsing, scanner startup, and schema failures must remain blocking.
Use `set -euo pipefail` and quoted paths in the existing runner pattern.
Do not evaluate checked YAML as executable shell input.

## Deletion and integration hazards

The action-pin file is also a shared-helper module.
`_deploy_workflow_runner_exposure.py`, `_release_workflow_{caller,common,guests}.py`, `release_workflow.py`, and the deploy facade import it.
Move still-used workflow enumeration, step traversal, and cloud-auth identification into the existing `_workflow_model` boundary where appropriate.
Do not duplicate these helpers or delete release/runner protections with the pin classifier.
`release_workflow._pin_violations` is a second action-pin implementation; remove that duplicate only when the standard gate covers it.
Keep the rest of release provenance enforcement.

Reconcile `_guard/_registry.py`, `adr_guard.py` facade exports, and their tests with deleted checks.
`.pre-commit-config.yaml` explicitly invokes `k8s-deployment-security-context` and the fast level includes action pinning.
Do not leave invalid check names or silently lose local feedback.
Use the same native policy configuration locally and in CI where a check moves.

Chart-only changes currently select `charts`, not `adr_guard`, in the quality ownership contract.
Any residual Kubernetes predicate in `adr-conformance` needs explicit chart routing or execution in the selected chart gate.
A complete manual `--all` run does not prove CI reachability.

ADR registry check identifiers are strings, not necessarily Python callables.
Existing records already reference native external check names.
Do not add dummy Python wrappers merely to preserve a retired identifier.
Update mappings for ADR-006-R2/R3, ADR-037-R1, ADR-042-R5, ADR-044-R4, and ADR-070-R1 to actual enforcing checks.
Update the affected ADR enforcement prose and `docs/technical/dev/adr-enforcement.md` together.
The preflight itself does not change those rules or mappings.

## Extensibility and verification boundary

The required seam is configuration: action-reference policy and supported render profiles, not another scanner framework.
Keep a single policy configuration per tool and reuse it across callers.
A future provider profile must enter the supported render set and receive the same checks without editing security predicates.
Reuse existing render/profile conventions; do not add another independent list or renderer.
Keep namespace names and proxy components in the existing policy authority, not scattered across new checkers.

Retain compact synthetic pass/fail fixtures that exercise the configured standard tools and their real exit status.
Remove tests of retired implementation helpers, not evidence that each rule still blocks.
Mutation cases must distinguish omitted/false fields, inherited values/overrides, init containers, exact capabilities, and malformed shapes.
Network cases include a newly referenced namespace, missing default-deny direction, incomplete proxy exclusions, and broad IPv6 egress.
Workflow cases include first-party tags, remote reusable tags, Docker tags/digests, local references, and malformed workflow input.
Also prove routing when only policy configuration changes, and failure when tooling or rendered objects are missing.

Existing chart contract tests cover actual renders but do not prove that the configured scanner rejects mutations.

Zizmor's pedantic image rule also examines workflow job/service images.
Do not silently expand this refactor into hardening unrelated images or enabling every unrelated audit.
Any configuration that limits scope must preserve all required action-pin cases.
The installed version, enabled rules, collection mode, ignores, and persona together define the effective control.
Verify the actual scanner engine and check bundle behind an action pin; the action SHA alone does not establish their versions.
Current upstream documentation describes evolving lockfile behavior; pin and test the selected version rather than assuming future defaults preserve explicit SHA requirements.

## Evidence and limits

Local synthetic probes used KubeLinter 0.7.2 and Zizmor 1.31.1 without network access.
KubeLinter accepted omitted escalation false, UID, GID, seccomp, and non-root flag with a positive inherited UID.
Its capability template with `forbiddenCapabilities: [all]` rejected added capabilities and partial drops.
It accepted empty `add` and `drop: [ALL, NET_RAW]`, unlike the current guard.
It rejected a privileged init container.

Zizmor flagged tagged repository actions in regular mode and tagged Docker actions only in pedantic mode.
Digest-pinned Docker actions had no pinning finding.
Remote reusable workflow tags were flagged; full SHAs and local workflow references had no pinning finding.
These probes establish gaps; they are not exhaustive parity tests or CI validation.
Checkov was not installed locally; its deployed action/version behavior still needs direct parity evidence.

Useful upstream references:

- [KubeLinter v0.7.2 configuration](https://github.com/stackrox/kube-linter/blob/v0.7.2/docs/configuring-kubelinter.md)
- [Zizmor audit configuration and pinning rules](https://docs.zizmor.sh/audits/#unpinned-uses)
- [Checkov Kubernetes checks](https://www.checkov.io/5.Policy%20Index/kubernetes.html)

## Non-goals

No application contracts, controllers, authorization semantics, environment-binding shapes, or persistence changes.
No runtime UID migration, image changes, admission-policy relaxation, new cloud deployment, or live-cluster test.
No rewrite of all ADR guards, new policy language, scanner framework, custom exception hierarchy, or publication.
Do not reduce checks, profiles, parser strictness, or proxy restrictions to make a smaller diff pass.
