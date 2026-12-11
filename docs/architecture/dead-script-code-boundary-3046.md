# Unreferenced script code: removal boundary (#3046)

Status: architecture preflight, 2026-12-11. This explanation records design constraints, not implementation steps or delivery evidence.
Source baseline: `57e0cf6c99a477160100f72dfcc373bb9b6a8d27`.
Scope: [issue #3046](https://github.com/OpenRAE/bigrae/issues/3046), including its comments, and the current repository.

## Decision and reachability

Remove the listed unused surfaces and their exclusively supporting code without changing production behavior.
Do not connect an unused helper to production merely to retain it.
Existing architecture rules cover this change; no new ADR, abstraction, service, schema, or exception hierarchy is needed.

A definition, import, re-export, annotation, historical document, or self-contained unit test does not establish a production caller.
Follow imports through to executable callers, including facade exports, command dispatch, workflow strings, shell invocations, and package entry points.
Keep assertions about retained behavior even when they currently call a removed accessor.

The issue inventory predates this baseline:

| Issue location or surface | Current boundary |
| --- | --- |
| `scripts/bootstrap/aws_bootstrap.py`, its two DynamoDB helpers, `BootstrapConfig.table_prefix`, and `runner.walkthrough_runner_setup` | Already absent. Do not recreate them or use historical guidance as evidence that they remain supported. |
| `provisioner/raes_gcp_adapter.py` | The unused predicate now lives in `shifter/engine/provisioner/realization/gcp/adapter.py`. Keep `adapt_raes_plan_for_gce` and its validation. |
| `provisioner/terraform_vars.py` | The unused forwarding wrapper now lives in `shifter/engine/provisioner/range_terraform/variables.py`. Keep `_resolve_agent_presigned_url`, called by `_build_tf_instance`. |
| `bootstrap_core.prompt_required_value`, `_format_sample_env_assignment`, and `assume_yes_enabled` | Remove the unused functions. Keep confirmation behavior, `set_assume_yes`, and the shared command gateway. |
| `gcp_control_plane.validate_image_tag`, `_helm_ingress_values`, and `_helm_network_policy_values` | Remove the unused functions. Actual values and digest checks belong to `render_gcp_helm_values` and `_helm_image_values`. |
| `gcp_control_plane._load_python_script_module` | Test callers exercise retained renderers and rollout inventories. Keep that coverage; script-loading support belongs in tests. |
| `gcp_kube.kubectl_json` and `apply_manifest` | Remove the unused wrappers. Keep `kube_env`, `read_job_log`, and production-sensitive manifest application paths. |
| `check_rds_pending_modifications.collect_instance_ids_from_tf_outputs` | Remove only the file wrapper. The CLI calls `collect_instance_ids_from_tf_outputs_payload` after reading Terraform output in memory. |
| Provisioner `get_available_instance_types`, `get_attacker_types`, `get_victim_types`, `get_dc_types`, and `InstanceType.default_instance_type` | The associated `InstanceType`, `INSTANCE_CATALOG`, and `get_instance_type` metadata branch also has no production caller. Its re-export is not one. Keep the four directly called environment getters. |
| `components.instance.validate_s3_path` | Remove the unused predicate and its exclusive tests. Keep `sanitize_hostname`, used by instance setup and GDC naming. |
| OpenVPN `Controller.session_count` | Remove the accessor without removing authorization, disconnection, CRL, revocation, or outage verification. See the test boundary below. |
| `BackendBundle.supports_profile` | Remove the convenience method. Keep the `supported_profiles` field, registry derivations, and profile validation. |
| UAT `reject_forbidden_keys` | Remove the disconnected helper and its exclusive constant/tests. The active input boundary is described below. |
| `scripts/gcp/quiesce_identity_cutover_manifest.py` and `scripts/gcp/render_identity_cutover_job.py` | Remove the unused command wrappers and exclusive tests. Keep the installation projection library and bootstrap lifecycle. |
| `scripts/bake/golden-verify.sh`, `scripts/bake/verify-encrypted-ami.sh`, and `scripts/kali/sshpass.sh`, under `shifter/packer` | Remove these unused scripts and exclusive tests. Keep active image setup and qualification. |

Only the exact obsolete surfaces and their exclusively supporting dependencies belong to this cleanup.
Do not turn this issue into a repository-wide removal of every test helper or apparently unused public method.

## Canonical owners and retained contracts

Paths below are repository-relative unless a table explicitly names a directory.

| Concern | Canonical incumbent and invariant |
| --- | --- |
| Deployment dispatch and compatibility | `scripts/bootstrap/cli.py` and `deploy.py`. The facade dynamically copies core and owner exports and synchronizes patched globals. Preserve retained entry points, export ownership, and patch behavior. |
| Installation input and errors | `shifter/installation/loader.py`, `schema.py`, `registry.py`, `settings_aws.py`, and `settings_gcp.py`. Keep duplicate/merge-key rejection, closed settings, secret-reference checks, and sanitized `ConfigIssue` / `InstallationConfigError`. |
| Backend contract publication | `shifter/installation/contract/_bundle.py` and `publication.py`. Removing a method must leave generated bundle data, JSON schema, contract versions, and immutable snapshots unchanged. |
| GCP runtime and chart rendering | `scripts/bootstrap/gcp_inputs.py`, `gcp_runtime.py`, `gcp_helm.py`, `gcp_control_plane.py`, and `scripts/gcp/render_runtime_env.py`. Keep validated inputs, isolated renderer environment, exact image digests, TLS prerequisites, and chart-owned network policies. |
| Identity cutover | `scripts/bootstrap/gcp_identity_cutover.py` directly calls `shifter/installation/gcp_identity_cutover.py`. Keep the projection library, bounded facts/status parsing, maintenance ordering, verified activation, and private-fact cleanup. |
| AWS sizing and image selection | `range_terraform/variables.py`, `range_terraform/ami.py`, and the four `_get_*_instance_type` functions in `catalog/instances.py`, under `shifter/engine/provisioner`. Preserve override precedence and environment lookup at call time. GCP does not require AWS sizing variables. |
| Portable plan and GCE allocation | `shifter/engine/provisioner/realization/plan/reader.py`, `realization/gcp/network_allocation.py`, and `realization/gcp/adapter.py`. Keep version checks, generation-bound allocation, exact subnet identity/prefix/overlap checks, and teardown reconstruction. |
| Agent object access | `shifter/engine/provisioner/range_terraform/variables.py` and `config/_crypto.py`. Keep pinned egress behavior and provider-owned URL signing. The distinct `instances/agent_assets.py` path is not a reason to merge workflows here. |
| RDS completion | `scripts/check_rds_pending_modifications/check_rds_pending_modifications.py`. Preserve bounded polling, parameter-group status checks, failure exit codes, and password-value redaction. |
| Image setup and qualification | `shifter/packer/*.pkr.hcl`, `scripts/kali/tools.sh` under that directory, and the active GCP build/validation workflows. Kali still installs `sshpass` through `tools.sh`. No `.github/workflows/packer.yml` exists at this baseline. |
| VPN policy | `shifter/engine/openvpn/shifter_openvpn/controller.py`, `portal.py`, `management.py`, `crl.py`, and `firewall.py`. Preserve locks, fail-closed admission, heartbeat grace, revocation, and authored error/log handling. |
| UAT input and evidence | `uat/range-functional-smoke/range_functional_smoke/cli.py`, `profile.py`, `session.py`, `results.py`, and `report.py`. Keep logical selectors, genuine participant sessions, transport rules, bounded waits, and redacted fail-closed verdicts. |

The provisioner catalog dataclass is not the Django `cms.models.InstanceType` model.
Neither is an EC2 machine-size string nor a GCE image profile.
Removing the catalog metadata must not change CMS models, database rows, image registries, or provider schemas.
Update maintained descriptions that would otherwise advertise removed metadata, including the AWS related-files entry in `docs/technical/platform_infrastructure/ami-management.md`.
Preserve generated changelogs and historical evidence.

## Security boundaries the deletion must preserve

| Layer | How the intended design satisfies it |
| --- | --- |
| Authentication and authorization | No login, application policy, IAM, or adapter-binding change. Deployment retains purpose-specific identities and private kubeconfig. UAT retains the existing participant session; VPN retains portal decisions and CRL checks. |
| Configuration parsing | `load_root_config` and backend models remain the input owners. `supported_profiles` still drives `ALLOWED_PROFILES` and schema validation. Removing `supports_profile` does not remove profile admission. |
| Runtime environment shapes | Keep `gcp_runtime.compose_runtime_env`, `scripts/gcp/render_runtime_env.py`, and provisioner configuration loaders, including `config/_gce/range_cell.py` and `required.py`. Preserve `installation/runtime_inventory.py`, `runtime_inventory_aws.py`, and `runtime_inventory_gcp.py` key inventories. No environment names, reference/value distinctions, required inputs, or normalization change. |
| Kubernetes environment admission | Keep `shifter/shifter_platform/engine/ecs/_env.py`, `shared/cloud/sensitive_env.py`, and `shared/cloud/kubernetes/_job_manifest.py` under that platform directory. Keep literal/Secret allowlists in `platform/charts/shifter/templates/validatingadmissionpolicy-provisioner-jobs.yaml`. No replacement env map, `envFrom`, or new binding is needed. |
| Manifest and identity shapes | Keep `installation.gcp_identity_cutover.render` checks for the exact portal workload and bounded Job name. Keep private regular facts files, duplicate-field/size checks, status parsing, and Secret cleanup in bootstrap. Deleting command wrappers does not delete these validators. |
| Chart values and portable wire shapes | Keep `platform/charts/shifter/values.schema.json`, the plan reader and `realization/plan/contract.py` under the provisioner, and the shared wire-key contract. The retained Terraform builder must still satisfy `shifter/engine/provisioner/tests/test_wire_contract.py`. No new DTO or copied schema is needed. |
| OS process and secret exposure | Retain `bootstrap_core.run_cmd`, `_validate_argv`, `_redact_argv_for_log`, `run_cmd_secret_stdin`, and `gcp_process.ProcessRunner`. Sensitive content stays on existing stdin/private-file paths. Logging redaction does not make secret-bearing argv safe. |
| Logs and error envelopes | Preserve `ProcessRunner` sensitive-stream suppression, existing deployment exceptions, installation issues, VPN authored refusals and `logging_config.py` format, UAT `ProfileError` / `SessionError`, and report redaction. Do not print raw config, manifests, provider exceptions, credentials, or presigned URLs. No new HTTP endpoint or error envelope is needed. |
| Persistence and lifecycle | No database migration or resource deletion. Keep identity-cutover journals, subnet reservations, native operation state, RDS completion checks, and Terraform state ownership. S3 `use_lockfile` does not retire the separate live DynamoDB Engine lock table. |
| Build and release trust | Unused shell gates can leave without changing active Packer templates, GCP validation, provenance, image digest checks, or release publication. Do not transfer scenario-specific checks or content into core. |

`runner.mint_registration_token` still has a production caller in `gcp_runner.register_runner`; keep that path.
Its local handoff uses stdin, but the upstream registration command receives the token in argv on the dedicated runner VM.
`gcp_runner._registration_remote_command` documents this existing remote process exposure.
Do not claim end-to-end argv secrecy, widen that exposure, or redesign runner registration in this cleanup.

### UAT validation decision

There is no general profile-file loader at this baseline.
`cli.main` passes explicit argparse fields to the frozen `RunProfile` dataclass.
Argparse rejects unknown flags; the dataclass constructor rejects unknown keyword arguments before its existing semantic checks.
No accepted profile field supplies realized connection credentials.
`Credential` and the session-file path own authentication input separately.

Delete `reject_forbidden_keys`; do not wire it into a nonexistent loader or add a new loader for this issue.
Retain `RunProfile.__post_init__`, `Deadlines`, URL/TLS and production-target checks, and the prohibition on range destruction.
Retain environment-based credential input and private session-file checks; never add a password or token argv option.
An eventual mapping/file input belongs at this same boundary, with unknown fields rejected before constructing `RunProfile`.
It must not silently filter keys or duplicate the profile schema.

## Test ownership and verification limits

Tests exclusively for removed behavior can leave.
Tests for retained workflows must survive, even when they currently depend on an obsolete inspection helper.

- `_load_python_script_module` supports runtime-renderer and release-inventory assertions in bootstrap tests, including `gcp_test_support.py`.
  Use the existing test-support location and standard-library import machinery; do not retain a production loader for test convenience.
- Assertions using `assume_yes_enabled` sit inside installation behavior tests too.
  Preserve confirmation, explicit `--yes`, and state-restoration coverage through retained behavior.
- `session_count` is used by controller safety tests and `openvpn/tests/native_pki_runner.py` under `shifter/engine`.
  `shifter/engine/provisioner/tests/test_vpn_native_pki.py` mounts and invokes that runner by path.
  Preserve real disconnection, forwarding removal, certificate revocation, and outage timing checks.
  Existing management/firewall fakes and native client observations provide the behavior seams.
  Do not remove the runner, introduce a production counter solely for tests, or replace its checks with unsynchronized private-state reads.
- Delete the two GCP wrapper `--help` tests without deleting `installation/tests/test_gcp_identity_cutover.py` or bootstrap cutover tests.
- Delete `TestScenarioBakeScripts` with its two scripts; keep active image structure, tool-installation, builder cleanup, and validation tests.

The existing package `pyproject.toml` files, `.pre-commit-config.yaml`, `.github/quality-path-filters.yaml`,
and [testing reference](../dev/testing.md) own lint, coverage, security, and test selection.
Preserve their thresholds, integration markers, and skip boundaries.
Keep `.importlinter` and ADR-024 dependency directions; the provisioner must not import Django owners to replace removed helpers.
Relevant packages are bootstrap, GCP scripts, provisioner, Packer, OpenVPN, installation, RDS checks, and range functional smoke.
The full ADR guard applies; changed shell/workflow/chart artifacts also use their existing native checks.
No quality exception, new scanner, or replacement workflow belongs to this cleanup.

This preflight inspects source and caller relationships.
It does not establish live deployment, native-image qualification, or cloud acceptance.

## Extension seams and non-goals

Retain configuration parameters at their existing owners:

- Instance sizing uses the per-instance override, provider decision, and four environment getters.
- GCE networking uses configured network mode and the existing allocated-CIDR projection.
- Runtime rendering receives validated configuration, exact image identities, and the selected deployment profile.
- UAT variations use `RunProfile.target_role`, `Protocol`, `Deadlines`, and explicit environment selection.
  Credentials remain separate from that non-secret profile.

Do not add another catalog, validation registry, generic script loader, process runner, exception tree, session store, or lifecycle implementation.
Do not preserve dead aliases, callbacks, fields, imports, or tests merely to avoid reducing a module.
Do not broaden this into NGFW plans, GDC cleanup, `check_layer_imports`, the public adapter SDK, or client APIs.
Private pack content, external repositories, deployed resources, secrets, public API contracts, and release metadata remain outside this issue.
