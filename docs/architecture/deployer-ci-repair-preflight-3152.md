# Deployer compatibility and ADR guard repair (#3152)

Architecture preflight at `23afcb96f`, 2026-12-18.
Diataxis purpose: explanation for contributors.
[Issue #3152](https://github.com/OpenRAE/bigrae/issues/3152) defines the acceptance criteria.
This record describes constraints before implementation. It does not establish that either CI failure is repaired.

## Decision and scope

Repair the existing bootstrap CLI and ADR guard in their current ownership boundaries.
No new abstraction, dependency, schema, exception hierarchy, or workflow is necessary.
Preserve the deployed Python minimum and the guard's accepted inputs, findings, and exit behavior.
ADR-002 and the [registry boundary](../design/adr-markdown-registry-preflight-2884.md) already govern this work.
No new ADR is needed.

The two flows are independent:

- The deployer starts `deploy.py`, imports `cli.py`, constructs the parser, and exits for help before dispatch.
- The ADR guard reads the index, records, and exceptions; validates their contracts; and emits existing findings.

Git remains the persistence and review record. This repair introduces no application request, database write, or deployment operation.

## Compatibility and validation boundaries

`scripts/bootstrap/pyproject.toml` declares Python 3.12 as the minimum.
The GCP deployer Dockerfile uses pinned Python 3.12 images, independently of the developer's interpreter.
On Python 3.12, evaluating `argparse._SubParsersAction[argparse.ArgumentParser]` raises `TypeError` before the CLI can handle help.
The eager annotation in `_add_onprem_subparsers` therefore breaks unrelated commands, including GCP commands.

Use the existing unsubscripted `argparse._SubParsersAction` annotation convention in `cli.py` and `gcp_cli.py`.
Postponed annotations are another existing convention, but they do not make unsupported subscriptions valid during runtime type introspection.
Do not introduce a custom parser protocol, compatibility shim, runtime monkeypatch, or interpreter-version branch for this defect.
Do not raise the minimum Python version or change the image to conceal an incompatible annotation.
Compilation alone does not execute annotations; a real Python 3.12 import and help invocation are necessary evidence.

The registry receives `object` because JSON inputs can be malformed.
At the baseline, the shape helper returned only text, so the caller's analyzer did not see the dictionary check.
`_read_entry` owns the shape rules and returns the checked dictionary or a `Violation`.
`_check_adr_entry` reads only the checked dictionary. The diagnostics and rejection behavior do not change.

Do not replace runtime validation with `cast`, `Any`, assertions, or an optimistic dictionary annotation on unvalidated input.
Do not add a parallel TypedDict, Pydantic model, or TypeGuard framework for this small local boundary.

## Markdown behavior is an executable contract

`adr_records.py` already owns record discovery and its small line-oriented parser.
`adr_registry.py` owns structural reconciliation; `adr_registry_contracts.py` and its support modules own typed contract meaning.
`documentation.py` also consumes the canonical record reader for ADR-024 prose and record paths.
A regex repair must preserve those consumers, not merely pass the current ADR corpus.

The heading regex has overlapping variable-length matches for content and trailing whitespace or hashes.
Separate bounded heading-prefix recognition from deterministic removal of trailing spaces, tabs, and hashes.
Keep the current grammar, including its treatment of trailing hashes without a separating space.
Use literal spaces for the fence's single-character space class; do not broaden it to arbitrary whitespace.
Do not replace the small reader with a general Markdown parser or change its grammar to match another Markdown implementation.

Behavioral evidence must cover these boundaries:

- Heading levels one through six, required spaces or tabs, empty heading text, and rejected seven-hash prefixes.
- Trailing spaces, tabs, hashes, mixed suffixes, and long lines that previously encouraged excessive regex backtracking.
- Backtick and tilde fences, zero through three leading spaces, longer closing fences, and mismatched fence characters.
- Rule-like headings inside fences, exact `json` language selection, section transitions, duplicate rules, and contract block counts.
- Malformed container types, missing or extra keys, invalid identifiers, duplicate JSON keys, and preserved empty check lists.

Keep the existing fence state machine and rule-text normalization.
Do not infer rule declarations from prose, execute code blocks, accept remote includes, or silently omit malformed records.

## Cross-cutting owners and security gates

| Layer | Canonical incumbent and required behavior |
| --- | --- |
| CLI authorization and dispatch | `deploy.py` owns pre-import checkout verification; `cli.py` and `gcp_cli.py` own parser and command dispatch. Preserve release-gated execution, sealed-image verification, and caller `PYTHONPATH` rejection. Help for a release-gated command has the same checkout verification, because it imports the same modules. Help exits before dependency checks or lifecycle dispatch. Help success grants no deployment authority. |
| Deployment config and environment shapes | `gcp_inputs.load_deployment_inputs`, `installation/schema.py`, and `settings_gcp_deploy.py` retain input validation. `installation/gcp_release.py` owns the closed release-manifest schema. No flags, defaults, environment keys, trust fields, or bindings change. Do not copy these schemas into a compatibility check. |
| Host process and secrets | `bootstrap_core.py` owns redacted command diagnostics and secret-stdin execution. `gcp_process.ProcessRunner` owns fixed argv, explicit child environments, and sensitive-output suppression. No credential is needed for help or synthetic parser tests. Do not put credentials in argv, print environments, load operator input bundles, or invoke real cloud tools to prove import compatibility. |
| ADR shapes and file containment | `_common.load_strict_json` rejects duplicate keys. `adr_records` retains unique discovery and resolved-path containment in `docs/adr`. `adr_registry` retains exact entry keys, rule reconciliation, unreadable-file findings, and required typed contracts. Keep exception validation and filtering in `_common`; add no waiver or suppression. |
| Errors and observations | Guard failures use `Violation`, `adr-registry`, `ADR-REGISTRY`, and `_guard/_cli.py` text or JSON output with nonzero exits. Preserve path attribution and message semantics. CLI help retains argparse's normal output and zero exit. Do not catch import failures and continue, dump full input documents, or add application error envelopes or telemetry. |
| Image and supply chain | `platform/deployer/gcp/Dockerfile` owns copied packages, non-root execution, frozen workspace exports, hashed wheels, pinned tools, and offline build checks. Its release build context and `SOURCE_REVISION` must agree through the existing manifest loader. Preserve those checks and `Dockerfile.dockerignore`; no image pin or dependency change is required. |
| CI and quality routing | `.github/quality-path-filters.yaml` and `scripts/quality_ownership/classify_paths.py` own routing. `_quality.yml` owns the deployer image, ADR conformance, guard tests, and Sonar jobs. Reuse those jobs and `_python-tests.yml` / `_python-lint.yml`; do not add a second build script or workflow. Preserve permissions, checkout policy, security scans, and blocking gates. |
| Static analysis and documentation | `scripts/adr_guard/ruff.toml` targets Python 3.11 for guard tooling; bootstrap extends root `ruff.toml` for Python 3.12. Preserve both compatibility levels. `sonar-project.properties` and `.ground-control.yaml` own analysis scope and identity configuration. ADR-002 requires a matching enforcement-document update when guard code changes. |

Application authentication, serializers, DTOs, services, repositories, logging, and database transactions are outside these flows.
Do not import Django, application error handling, or shared application contracts into the guard or CLI compatibility repair.
Portal runtime environment manifests do not govern this annotation; adding an environment workaround would create an unnecessary configuration surface.

## Evidence, extensibility, and non-goals

Reuse bootstrap's pytest tests, including their external-operation fakes, and `AdrRecordRegistryTests` in `scripts/adr_guard/tests/test_adr_guard.py`.
Parser tests that already imported the module cannot alone prove startup compatibility in a fresh interpreter.
Regression coverage should assert observable parsing, rejection, and diagnostic behavior rather than require a particular regex string.
Avoid fragile elapsed-time thresholds for long-line checks. Mutation testing remains CI-only.

Use an explicit interpreter selection for minimum-version evidence.
The extension seam is the interpreter selection in the existing test invocation, not another runtime setting or duplicated Dockerfile version constant.
Keep command registration in existing subparser helpers and future ADR contract kinds in the existing contract dispatcher.
Do not add issue-specific paths, fixed ADR counts, or scenario identities to production logic.

The existing image job supplies a synthetic manifest, builds without publishing, starts `gcp-deploy --help`, and checks installed distributions.
A source-only bootstrap diff does not itself match the `gcp_deployer` path unit at this baseline.
`deploy.yml` already selects the full matrix for `dev`, `main`, and manual runs; pull request checks remain path-gated.
Do not assume bootstrap tests imply that the image job ran; obtain an actual build result through the existing job or local recipe.
Use existing full-matrix selection when needed, rather than weakening routing or changing production files solely to trigger CI.
The image build is distinct from a deployment, and its success does not prove live range qualification.

The full ADR guard can pass while these Sonar findings remain.
Require the existing SonarCloud gate to confirm resolution of all seven findings without suppression or changed analysis scope.
Ruff, guard tests, and the full ADR guard establish different properties; none substitutes for that result.

This preflight does not repair source, add tests, build or publish images, run deployment commands, or change requirement status.
Implementation excludes parser redesign, CLI option changes, new config schemas, deployment behavior, Python upgrades, and unrelated guard refactoring.
