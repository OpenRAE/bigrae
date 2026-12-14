# Packer behavior-test boundary (#3063)

Architecture preflight, 2026-12-12, at `061e97c561379b909a9e14f46b0dd8be95fdd68a`.
Diataxis purpose: explanation for contributors.
[Issue #3063](https://github.com/OpenRAE/bigrae/issues/3063) replaces Packer source-text assertions.
[Issue #2877](https://github.com/OpenRAE/bigrae/issues/2877) owns the corresponding Django infrastructure-test cleanup.
This record applies existing ADR-004, ADR-019, ADR-037, ADR-069, ADR-070, and ADR-073 boundaries.
It records design constraints, not completed implementation or image qualification.

## Decisions and existing owners

Keep three different claims separate: configuration validity, script behavior, and repository policy.
Removing a text assertion does not prove that another tool enforces its rule.
For each retained rule, identify its actual enforcing check and a negative case.
Delete obsolete rules and duplicates when their replacement owner is verified.
Keep that disposition evidence with the change; no permanent second coverage registry is needed.

| Concern | Canonical incumbent and design boundary |
| --- | --- |
| Packer configuration | `packer init` and full `packer validate` own HCL syntax, variable constraints, plugin configuration, and provisioner file references. Validate the AWS and GCP directories separately, with each directory's shared declarations. |
| Shell language rules | Reuse `.github/actions/install-shellcheck/action.yml` and ShellCheck. Cover both `shifter/packer/scripts/` and `shifter/packer/gcp/scripts/`; the old shell runner covers only the former. Coordinate the invocation and policy with #2877. |
| PowerShell language rules | Use local PSScriptAnalyzer on `.ps1` files in both script trees. There is no existing PSScriptAnalyzer configuration or installation in this checkout. Give the analyzer one reviewed version, settings owner, and blocking invocation shared with #2877. |
| Script behavior | Extend the pytest subprocess/shim pattern in `test_packer.py`, `test_packer_gcp.py`, and `test_gcp_validation_tunnel.py`. Run the actual script and assert exit status, structured command arguments, output artifacts, and forbidden side effects. |
| PowerShell behavior | Use PowerShell command doubles; Pester is the standard option when mock assertions are needed. PSScriptAnalyzer does not execute scripts. Windows-only APIs need an isolated Windows test environment, not an assumed Linux equivalent. |
| Workflow structure and authority | `actionlint`, `_guard/_workflow_model.py`, `_release_workflow_guests.py`, and `tests/test_release_workflow.py` already own YAML shape and protected guest publication. Extend those owners for uncovered workflow policy. Do not copy their expression evaluator into Packer tests. |
| GCP placement | `scripts/bootstrap/gcp_image_network.py` owns `ImagePlacement`, resource readback, private placement, and export-qualification fingerprints. Existing `run_image_placement` cases execute workflow steps against fake `gcloud`; preserve that behavior coverage. |
| Terraform identity/network policy | Keep the existing `scripts/check_tf_gcp_wif_trust/`, native Terraform tests, Checkov configuration, and ADR guard. Terraform resource-name assertions in `TestGcpPurposeIdentityWorkflows` do not belong in the Packer suite. |
| Python quality and coverage | Keep root `ruff.toml`, Packer's extending `pyproject.toml`, `uv.lock`, and the existing preparation-worker coverage target and floor. These tests cover more than image templates. |
| Quality routing | `.github/quality-path-filters.yaml`, `scripts/quality_ownership/`, `_quality.yml`, and `make test-packer` remain the routing and execution owners. New mandatory tool checks must be reachable and blocking. |

[Packer validation](https://developer.hashicorp.com/packer/docs/commands/validate) checks syntax and configuration; `-syntax-only` omits configuration checks.
It does not enforce every security policy or execute guest provisioning.
For example, syntactically valid plaintext WinRM still needs an independent security check.
Do not treat `packer inspect` as an evaluated security-policy engine.

Where necessary template policy lacks an incumbent, use a focused HCL lint rule.
Use a maintained parser such as [python-hcl2](https://github.com/amplify-education/python-hcl2), not regex block extraction or a new HCL interpreter.
Check parsed attributes and expression structure; an unevaluated expression is not an evaluated value.
Fail closed on unsupported security-relevant shapes, with a precise diagnostic.

Document any added rule in the existing ADR registry and enforcement reference.
Do not reproduce Packer's type checks, all template fields, or all old assertions as custom policy.

Reading source for parsing, execution, or digest calculation is different from asserting on source text.
Assertions on generated configuration, command JSON, stderr, and filesystem results remain valid behavior checks.
Changing substring assertions to regex, counts, source hashes, or exact-source equality does not satisfy this issue.
In particular, execute the decoded AWS SSM payload instead of comparing it with the original floor-script bytes.

## Cross-cutting security and runtime boundaries

The test data flow is reviewed source and synthetic inputs, native tools or isolated subprocesses, then assertions and existing CI results.
No test needs cloud authentication, tenant credentials, deployment resources, or a new artifact destination.

| Layer crossed | Required control and evidence |
| --- | --- |
| Input and configuration shapes | Retain AWS/GCP `variables.pkr.hcl` types and validation. Exercise malformed `source_revision`, `build_id`, and AWS WinRM values through Packer. Supply valid synthetic values for positive cases. Do not duplicate those validators in pytest. |
| Environment bindings | Packer consumes declared `PKR_VAR_<name>` inputs, not Django runtime settings. Script inputs remain the documented environment variables. Test missing values, invalid profile slugs, wrong candidate IDs, and wrong placement bindings at their existing gates. |
| Authentication and authorization | Quality jobs need `contents: read`, not OIDC or cloud keys. Preserve protected-ref checks before authentication, exact source revision, separate build/validate Environments and identities, local reusable-workflow binding, and restricted secret forwarding. ADR-004-R23 and the existing workflow/WIF checks own those rules. |
| Secret handling | Retain sensitive WinRM/DSRM variables, missing-secret rejection, and transcript/seed disposal. Supply synthetic sentinels only. `.gitleaks.toml` already allowlists Packer tests; this is not permission to use real secrets. Keep the existing secret and private-key scanners instead of password-word heuristics. |
| Process and OS exposure | Use argv arrays, explicit working directories, timeouts, and a minimal child environment. Resolve required executables explicitly. Real credentials must never enter command arguments, tracing, captured logs, or failure messages. `sensitive = true` does not hide process argv. Preserve the workflow's masked `PKR_VAR_*` delivery. |
| Host filesystem and command authority | PATH shims do not intercept shell redirection, absolute executables, glob expansion, or .NET filesystem APIs. Scripts write `/etc`, `/home`, `/var`, and Windows system paths. Use a disposable filesystem/runtime with no cloud identity or network for such execution. Unexpected commands must fail instead of reaching host tools. |
| Transport and provider boundaries | Preserve HTTPS WinRM, removal of plaintext listeners, AWS builder-IP restrictions, provider-specific DNS and sysprep, and private GCP placement. GCP validators/scanners remain credentialless and private. Test request arguments and rejection before mutation. |
| Parsing and publication evidence | Keep `verify-build-evidence.sh` schema version 1 and the workflow's validation-evidence schema version 3. Preserve exact numeric image ID, revision, family/profile, run/attempt, and digest binding. Missing, malformed, old-schema, and mismatched evidence must fail before publication. No competing Python DTO or evidence ledger is needed. |
| Candidate trust | Preserve runner-owned checks on both boots, external read-only SBOM collection, mount `ro,nosuid,nodev,noexec`, and trusted pinned tools. A guest marker, image label, or mocked success alone cannot establish qualification. |
| Errors and observations | Preserve nonzero command exits, PowerShell terminating errors, native-program exit checks, and existing `::error::` or script diagnostics. Check rejection and absence of effects, not exact prose alone. Do not print full environments, commands containing secrets, or raw private evidence on failure. |
| Persistence and retention | Temporary files belong to each test. Preserve existing build-resource cleanup and private retained evidence; only the existing redacted verdict can be public. Application SQL, repositories, audit chains, and operation ledgers need no new role. |

[Packer input variables](https://developer.hashicorp.com/packer/docs/templates/hcl_templates/variables) document environment-variable delivery and precedence.
Clear inherited Packer/cloud inputs so a developer's environment cannot change a test's selected configuration or identity.
Do not change the process-global working directory or common system environment variables to route tests.
Check initialization failure explicitly; an unchecked `packer init` result can leave stale cached plugins masking a broken installation.
Do not enable datasource evaluation, perform a build, or authenticate merely to validate templates.

Application authentication, serializers, controllers, services, repositories, and persistence are outside this change.
So are `config/_runtime_env.py`, `_env_manifest.py`, and the runtime environment manifest.
API envelopes, application exceptions, logging, and audit remain owned by `shared/api/errors.py`, `shared/exceptions.py`, `config/_logging_config.py`, and `shared/audit/`.
Keep those layers out of test-tool orchestration; native command outcomes already supply its error boundary.
The preparation worker's closed `PreparationWorkerResult` failure codes and secret-safe exception boundary also remain unchanged.

## Retained behavior that generic linters do not prove

| Test family | Required distinction or behavior |
| --- | --- |
| Packages and services | Observe installer/service invocations and generated files when the requirement matters. Exercise command failure and noninteractive package inputs. A package name in a comment proves nothing. |
| Interactive startup | Exercise allowed users, interactive terminal versus noninteractive invocation, missing binary, skip/once guards, repeated installation, and shell continuation. Do not install the application binary or execute a real agent. |
| Linux capture cleanup | Preserve daemon stop before identity removal, failure preventing removal, cache preservation, history/key cleanup, and cloud-init identity reset. Inspect a fixture filesystem and recorded calls. |
| PHP floor | Keep real Debian version comparison and package-state/Apache doubles. Test vulnerable and later versions, held/removed/unconfigured packages, inventory failure, missing modules, and unsupported OS releases. Preserve post-install and exact-candidate checks. |
| Windows services/PHP | Exercise installer failure, archive hash rejection, version/module/config checks, clean tree replacement, native stderr handling, and cleanup ordering. A successful analyzer run proves none of these. |
| Provider lifecycle/DNS | Preserve Linux terminate versus Windows sysprep-stop semantics, AWS fallback DNS without overriding DHCP precedence, first-boot-only EC2Launch changes, and GCE sysprep separation. Do not retain cleanup selectors solely for a retired workflow. |
| Pre-promoted DC | Distinguish feature-only/sysprepped DC from pre-promoted capture. Exercise missing DSRM/domain inputs, AD readiness timeout, optional AWS seed versus required GCP seed, seed failure, surviving artifacts, and firewall verification. Cleanup remains in the same authenticated finalize session. |
| GCP validation and cleanup | Preserve wrong-forest rejection, all-probes-failed rejection, SSH retry only for transport exit 255, and PHP failure propagation. Also preserve unsafe mount rejection, pending-image timeout, bad build-ID rejection, and resource deletion scope. Keep success cases alongside rejection cases. |

Packer template composition still needs policy coverage where script-level execution cannot establish wiring or provisioner order.
For example, a passing standalone PHP floor does not prove the template invokes it after service installation.
Likewise, PowerShell exit 16001 is an existing narrow finalize accommodation, not permission to ignore arbitrary script failures.
Use negative tests to prove changed security attributes, omitted gates, and reordered effects are detected.
Mutation evidence should show that removing the real guard makes its behavioral or policy test fail.
Mutating comments or duplicating the implementation in a test supplies no such evidence.

## Concrete hazards at the review baseline

- The issue's line and assertion counts describe an older snapshot; inspect all current Packer tests and `tests/test_scripts.sh`.
  The shell runner repeats text checks, skips missing tools, hides ShellCheck stderr, and ignores initialization failure.
  Do not preserve it as a second apparent source of assurance.
- `_quality.yml` installs Python dependencies for Packer, but does not explicitly install Packer, ShellCheck, PowerShell, or PSScriptAnalyzer there.
  Both pytest Packer validators skip if Packer is absent.
  Required CI tools must fail when unavailable; an explicit local unit-only selection can omit external-tool checks.
- `packer-gcp.yml` runs pytest before its Packer setup step.
  Mandatory native checks must have prerequisites before every invoking entrypoint, including local commands and this build caller.
- The build job defaults to working directory `shifter/packer`.
  Its variable-resolution step calls `scripts/bootstrap/gcp_image_network.py build` without overriding that directory, but the script exists at the repository root.
  `run_image_placement` always executes from the root and masks this path defect.
  Replacement tests must honor workflow/job/step working directories and environment precedence, including `$GITHUB_ENV` propagation.
  Include a successful build-placement case; an unrelated path error must not count as validation rejecting unsafe input.
- GCP `dc-profiles/example.pkrvars.hcl` references a seed absent from this checkout.
  Native DC validation needs an explicit temporary synthetic seed and domain/purpose inputs.
  Do not fetch a private seed, weaken file validation, or imply this example qualifies a real DC.
- The AWS directory requires a syntactically valid synthetic WinRM value even for whole-directory validation.
  GCP positive validation also needs complete synthetic build inputs and the required DC file input.
  Do not switch to syntax-only mode or drop Windows/DC sources to get a green result.
- Some current behavior fixtures rewrite source paths or inspect generated command-source fragments.
  Prefer executing unchanged scripts within isolation and executing their generated payloads against doubles.
  `run_image_placement` extracts YAML with regex; reuse the existing workflow model for structural selection, not another YAML/Actions parser.
- The PHP-floor fixture rewrites `/etc/os-release`; its existing design deliberately rejects caller overrides of that trusted OS identity.
  Preserve that boundary when replacing source rewriting with filesystem isolation; do not add a production bypass for the test.
- PowerShell scripts use Windows cmdlets, native executables, drive paths, transcripts, and direct .NET file writes.
  A Linux PowerShell installation alone cannot qualify those paths.
  Doubles must cover native exit codes and direct filesystem effects; mock fallthrough must never invoke real administration.
- Read-only ShellCheck on the 24 scripts in both primary trees reports three diagnostics: SC2086 and two SC1091 findings.
  Fix or narrowly explain them when enabling enforcement; do not globally silence quoting or source checks.
  PowerShell is absent locally, so this preflight makes no PSScriptAnalyzer or PowerShell execution claim.

## Extensibility and implementation boundary

The extension seam is explicit test data: template directory/provider, source selection, script path, synthetic inputs, command outcomes, and expected effects.
Keep provider cases separate while sharing small fixtures where their behavior is actually identical.
Discover lint inputs within the two owned script trees, with explicit exceptions; a new script must not evade checks through a fixed filename list.
Keep required tool versions/settings in one owning location rather than repeating them across CI, pytest, and shell wrappers.
Use the existing quality contract if another runner or check job is necessary.
Preserve the preparation-worker test lane, coverage reporting, and its distinct runtime/security ownership.

Existing container checks in `_quality.yml` already demonstrate `--network none`, read-only roots, dropped capabilities, and temporary writable paths.
Reuse those isolation controls when a script needs absolute guest paths.
Do not grant privileged mode, mount the Docker socket, or expose host system directories merely to make guest commands run.
Keep fixture writes confined to disposable storage, with repository source mounted read-only.
This does not require routing base-image tests through the separate preparation-worker service.

This issue does not redesign image contents, change guest security posture, restore retired AWS workflows, or deploy/build/publish images.
It does not introduce cloud calls into ordinary tests, a generic script framework, a workflow engine, an HCL evaluator, or application schemas.
It does not import private pack material, change production secret delivery, or add a new hosting/processing service.
Any production defect revealed by the replacement checks needs an explicit disposition; never weaken the check to hide it.

The implementation must retain full ADR enforcement and relevant native checks for any changed guardrail files.
Workflow edits require `actionlint` and matching ADR enforcement documentation; Terraform edits require their existing stack-native checks.
Check edited prose through the explicit-path Vale and STE commands in `CONTRIBUTING.md`.
Review technical meaning and Diataxis purpose separately from those automated checks.
Passing this documentation preflight does not establish that the replacement Packer lane passes or that any guest image is qualified.

## Implementation decisions

The user selected the lean replacement scope for #3063.
Guest shell scripts do not run in container isolation, and PowerShell scripts have no Pester suite.
ShellCheck and PSScriptAnalyzer lint the scripts, and the existing command-shim tests keep their behavior coverage.

The template policy is `shifter/packer/tests/test_template_policy.py` in the Packer test lane.
It does not use the ADR guard, because the guard runs on system Python with PyYAML only.
The Packer package has a locked environment that supplies `python-hcl2`.

## Review fixes

The first review found five security findings. The user selected a fix for each one in this change.

- The template policy rejects an interpolated script path and requires the shared cleanup, Ubuntu PHP floor, and GCP identity scripts.
- `pwsh` behavior tests run the WinRM bootstraps, the DSRM promotion, the DC finalize step, and the installers against PowerShell doubles.
- A command-shim test runs the GCP validation reset and recheck.
- The DSRM analyzer suppression covers only `Get-DsrmSecureString`. That function stops the build when `DC_DSRM_PASSWORD` is blank.
- Packer is 1.16.3. `packer-plugins.lock` pins each plugin version and the SHA-256 of its HashiCorp release archive.
- `install-packer-plugins.sh` installs only archives that match the lock. No workflow runs `packer init`.
- Each guest download has a pinned SHA-256 or a pinned apt signing key. A Packer file provisioner uploads the download helper before the scripts that use it.
- Caldera is pinned to one commit. Its Python packages and build dependencies install from hash locks.
- Each Windows build makes a one-build WinRM CA with `scripts/bake/winrm-tls.sh`. Name constraints limit the CA to the names that Packer dials.
- Packer verifies the WinRM certificate through `SSL_CERT_FILE`. No template sets `winrm_insecure`.
- GCP builders dial `localhost` through IAP. AWS builders dial the instance public DNS name.
- GCE builder VMs run as a service account with no IAM role, with only the `userinfo.email` scope.
- Only the build identity can attach the builder VM identity. The image-build IAP and egress rules select builder VMs by it.
- A network tag cannot select builder VMs, because the validation identity can set tags.

The second review found that the GCP Kali image kept the password `kali` for the `kali` account.

- The GCP Kali conversion sets the `kali` password field to `*`. No password matches it, and an unlock cannot make it empty.
- The shared cleanup stops the build when an account has a password hash or an empty password field.
- The template policy lets only the GCP identity re-arm run after the shared cleanup.

These changes are not verified by a real image build.

## Base integration

The download helper keeps one PowerShell API, `Invoke-VerifiedDownload`, after the base merge.
Each consuming script deletes its helper upload after loading it.
The template policy requires a fresh upload before each consumer.
The merged installer versions keep their reviewed SHA-256 values.

The shell download rules use the Tree-sitter Bash parser, alongside ShellCheck in `packer-lint`.
These rules replace the base branch's raw-text download tests.
Synthetic accepted and rejected scripts verify each rule.
Comments and package names cannot satisfy the rules.
The [Tree-sitter Python reference](https://tree-sitter.github.io/py-tree-sitter/) describes the parser API.

Both cloud templates use the shared DC promotion script in `scripts/dc-prebaked/promote-bake.ps1`.
AWS keeps its VPC-local DNS forwarder default.
GCP sets `DC_DNS_FORWARDER` to preserve its existing resolver.
The behavior tests run each template's selected script with its literal environment settings.
