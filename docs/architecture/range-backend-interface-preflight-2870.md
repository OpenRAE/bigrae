# Range backend interface preflight (#2870)

Status: design constraints before implementation. Date: 2026-12-13.
Source baseline: `15caa5e7d`. Diataxis purpose: explanation for contributors.

[Issue #2870](https://github.com/OpenRAE/bigrae/issues/2870) requests one backend selection and one guest verification sequence, with unchanged behavior.
This record defines boundaries and hazards; it is not an implementation plan or delivery evidence.
ADR-001, ADR-019, ADR-031, ADR-032, ADR-043, and ADR-063 already govern the change.
No new ADR, policy exception, dependency, or public contract is needed.

Paths below are relative to `shifter/engine/provisioner/`, unless marked as platform, installation, or repository paths.
Platform paths start at `shifter/shifter_platform/`.

## Existing owners and intended boundary

The issue's flat filenames have moved.
`raes_range_ops.py` is now `realization/range/ops.py`; the provider drivers are under `realization/gcp/` and `realization/ec2/`.
Composition and credential behavior already lives under `realization/guest/`.
The remaining duplication is lifecycle selection, guest verification ordering, and GCP defaults inside neutral credential modules.

Use one small provisioner-local backend interface, expressed with standard Python typing and existing callable bindings.
Select its implementation once for each operation from the validated immutable `RaesOperationRun.input.range_backend`.
Keep selection explicit and closed to the existing native EC2 and GCE implementations.
Unknown, missing, GDC, or otherwise inadmissible bindings must retain their current refusal behavior; never use GCE as a fallback.
Selection is dispatch, not authorization or capability evidence.

| Owner | Responsibility after the refactor |
| --- | --- |
| `realization/range/ops.py` | Generation requirement, exact input loading, lifecycle reporting, shared evidence assembly, failure classification, and terminal result publication |
| Backend selection boundary | Choose the implementation from the input; retain backend/purpose and operation-specific admission before effects |
| GCE implementation under `realization/gcp/` | Placement/configuration, allocation, GCE apply/destroy, OpenVPN, project realization/restoration, worker observation, and provider readback |
| EC2 implementation under `realization/ec2/` | Existing runtime functions, bounded clients, image/network admission, original-resource ownership, credential storage, and independent cleanup inventory |
| Shared verification under `realization/guest/` | The single ordered guest sequence, using existing realizers, observers, and injected execution operations |
| Existing `realization/plan/` and `shared.contracts` | Canonical plan reader, operation inputs, bindings, completion evidence, and result schemas |

The backend operation boundary covers provision and destroy without exposing provider SDK clients or GCE configuration to neutral orchestration.
Return the existing observations, provider completion fragments, and cleanup inventory using their current contracts.
Any necessary return wrapper is an internal typed value, not another serialized schema or result-envelope family.
Keep result append authority in the common lifecycle owner; adapters must not create parallel reporting workflows.

Activation remains GCE-only and retains its separate activation input and scrub/verification contract.
Its provider binding must also leave `ops.py` without backend-name comparisons; reuse the same selection boundary or delegate to its GCE owner.
Do not add EC2 activation support or generalize pause/resume, rotation, Terraform, GDC, or worker-trial dispatch into this interface.
Unsupported-operation refusal belongs at the backend boundary, without inventing success-shaped no-op methods.

## Shared verification and credential bindings

`realization/gcp/verification.py::_verify_raes_apply` and `realization/ec2/apply.py::_verify` already implement the same sequence.
The shared sequence preserves this order:

1. Realize directory topology and collect verified domain-account addresses.
2. Deliver source-backed content and service features, collecting their verified addresses.
3. Execute the admitted runtime plugin.
4. Verify preconfigured-host readiness, then observe participant SSH host keys.
5. Verify bootstrap composition.
6. Observe operating systems and call `validate_operating_systems`.
7. Obtain independent provider substrate observations.
8. Call `snapshot_resources` with the complete verified address set before returning evidence.

Use the existing options and injected operations rather than a pipeline registry, stage classes, or a workflow engine.
The substrate observer is the provider seam: GCE retains `observe_gce_substrates`; EC2 retains `observe_ec2_guest` and strict guest/output pairing.
Adapt each callback at its provider boundary, preserving execution-builder injection and the existing verifier signatures.
Do not close over default callables so early that existing injected operations cease to work.

This sequence runs inside each provider's apply compensation boundary.
A directory, plugin, readiness, host-key, OS, substrate, or composition failure must still trigger the incumbent cleanup behavior.
It must not publish partial proof or READY.
Provider preflight still precedes every provider mutation, including GCE registered-project work through `before_provider_mutation`.
Reuse composition-target checks, content-binding completeness, participant-access joins, image contracts, management-login separation, and provider network checks.

`RaesAccountCredentialOps` and `RaesDirectorySecretOps` already provide neutral secret-operation bindings.
Keep these types and their realizers in `realization/guest/`.
Move only their GCP default binding builders to the GCE owner; construct them there from the existing `gcp/guest_secrets.py` functions.
EC2 continues to bind `Ec2GuestSecrets.account_ops()` and `.directory_ops()` explicitly.
Do not rename GCP storage algorithms as neutral code or replace them with a lowest-common-denominator secret store.
The [secret boundary record](provisioner-secret-boundary-2872.md) describes the existing cloud adapter and credential-domain separation.

`RaesRealizationError` is currently defined in `realization/gcp/network_allocation.py` and imported by neutral `contract.py` and `members.py`.
Give this existing exception a neutral owner and retain one class identity through any required provider re-export.
Do not create a second exception hierarchy, widen the authored-message allowlist, or rename unrelated historical plan errors.
GCE-only `range/cloud.py` and `range/worker_observation.py` work belongs behind the GCE implementation.
Neutral modules must not reach it indirectly through a renamed facade or local import.
Existing GCP-specific wire contracts remain GCP-specific; this refactor does not rename their fields or imply support on EC2.

The import inventory also includes `realization/plan/reader.py` and `runtime_plugin/preparation.py` importing helpers from `shared.contracts.gcp_runtime_plan`.
An acceptance check limited to the issue's historical filenames would miss these dependencies.
Keep provider lowering behind its owner; move genuinely neutral helper definitions once to a neutral contract owner when needed.
Do not duplicate their validation, conceal imports in a facade, or rewrite explicit GCP payload schemas to satisfy a filename check.
`worker_trial/target.py` consumes `prepare_cloud_plan` through the range package export; preserve that caller when the GCE helper moves.

## Cross-cutting validation and security

The runtime flow remains: authorized launch, immutable input, worker validation, backend admission, provider/guest effects, bounded result append, Engine application.
The new interface introduces no trust boundary, credential destination, service, or executable adapter mechanism.

| Layer and canonical incumbent | Required preservation |
| --- | --- |
| Caller authority: platform `cms/services/_range_backend_admission.py`, `engine/services/_range/backend_binding.py`, `_launch/payload_authority.py`, `_launch_authority/` | Keep workspace/principal authority, trusted purpose, write-once backend binding, reauthorization, and generation fences. A registered backend or constructible admission object is not authority. |
| Input transport: `db/operation_input.py`, `shared.contracts.operation_envelope`, `shared.contracts.raes.operation_input` | Select the exact operation row and bind request/resource/operation/version to the validated envelope. Preserve closed keys, collection/byte bounds, UUIDs, digests, and reference-only bindings. No latest-row lookup, ORM access, or domain-table fallback. |
| Authored plan: `realization/plan/`, platform RAES admission, `shared.contracts.raes.completion_evidence` | Keep producer/version, authority, resource, substrate, and composition gates. Retain cleanup-only compatibility. Do not copy upstream semantic validation into a new backend schema. |
| Backend/configuration: `shared.contracts.range_instantiation_policy`, `cloud.provider.resolve_cloud_provider`, installation `registry.py`, `config/_gce/range_cell.py`, `realization/ec2/runtime.py::_scope` | Distinguish deployment provider from persisted range backend. Reuse purpose/egress admission, normalized provider identity, placement, exact EC2 environment/KMS/network coordinates, and GCE config checks. No new environment selector or permissive default. |
| Preparation: `runtime_plugin/preparation.py`, `runtime_plugin/execution.py`, `shared.contracts.runtime_plugin_binding`, `shared.contracts.runtime_plugin_preparation` | Preserve immutable pin/request/digest authorization, bounded decode, encrypted accepted preparation, and private execution-only secret payloads. Keep authored and effective plans distinct. No direct import of external adapter code. |
| Secrets: `cloud/types.py`, `cloud/aws/secrets.py`, `cloud/gcp/secrets.py`, `gcp/dynamic_secrets.py`, `realization/ec2/guest_secrets.py` | Preserve audience/name policy, exact locations, conditional creation/races, bounded publication retries, ownership/tags/KMS checks, deletion semantics, and existing references. Never infer absence from permission errors or expose management credentials as participant access. |
| Guest transport: `executors/factory.py`, `executors/ec2_guest_transport.py`, `executors/guest_ssh/`, `guest/outputs.py`, `realization/guest/participant_host_keys.py` | Retain private pinned management SSH, channel separation, parsed host keys, readiness limits, and context closure. Use `instance_field` for existing neutral/legacy field compatibility. EC2 must not acquire GCP fields or fall back to legacy SSM. |
| Job/env admission: platform `engine/ecs/_env.py`, `shared/cloud/sensitive_env.py`, `shared/cloud/kubernetes/`, repository `platform/charts/shifter/templates/validatingadmissionpolicy-provisioner-jobs.yaml` | Preserve explicit literal versus Secret-reference environment shapes, approved image/command/identity, and workload admission. Internal selection requires no new env field, Secret projection, ConfigMap key, or chart exception. |
| OS/process: `main.py`, platform `engine/launch_commands.py`, `executors/guest_ssh/_process.py`, provisioner Dockerfile | Retain identifier-only launch arguments, existing stdin/file secret channels, host verification, private temporary material, non-root execution, immutable application files, and cleanup. Do not put credentials, signed URLs, or payload JSON in argv. |
| Persistence/results: `db/core.py`, `db/appends.py`, `shared.contracts.operation_results`, `shared.contracts.operation_result_payloads`, platform `engine/services/_operation_apply/` | Preserve canonical DB authentication/transport, parameterized SQL, grants, append idempotency, generation/ownership/digest checks, legal step ordering, and atomic state/audit/outbox writes. No adapter-owned status writes or alternate repository layer. |
| Errors/logs: `realization/range/contract.py::_classify_failure`, `logging_config.py`, `log_redact.py`, platform `shared/errors.py`, `shared/api/errors.py` | Retain reason codes and authored-message exception identity. Log correlation and exception type without raw provider responses, credentials, guest output, or preparation material. Truncation and character escaping do not redact secrets. Keep public API error envelopes unchanged. |

The implementation must preserve failure classification, its timing, and successful outputs.
For example, unsupported management targets currently fail during input loading with `dependency_unavailable`, before RUNNING or guest effects.
EC2 OpenVPN refusal currently follows prepared-input loading and precedes EC2 provisioning; keep the same failure and compensation behavior.
Do not promote GCE-only management observation or registered-project capabilities through a generic backend flag.

Existing GCE apply compensation and range cleanup inventory use traceback logging.
`ECSFormatter` emits those tracebacks without automatic secret redaction; the current logging setup does not prove confidentiality.
Audit moved exception paths against the existing secret-safe wrappers, and do not add raw exception logging at the interface.
Keep this existing exposure visible as a hardening concern; it does not justify broad logging changes in this behavior-preserving refactor.

## Cleanup and evidence hazards

- Keep `operation_id` separate from `resource_generation`. EC2 teardown scopes original resources by the latter, not the current destroy generation.
- Preserve placement from the persisted range zone. Destroy must not choose a zone from a changed pool or deployment default.
- Build final completion from the original authored plan and operation identity. Effective preparation values govern execution, not a rewritten evidence identity.
- Keep worker management observations private and separately validated; participant members use the existing bounded projection.
- Preserve runtime-preparation's proven no-effects destroy path. It must not load current plugins, images, provider clients, or unnecessary configuration.
- Normal destroy uses retained preparation and cleanup-compatible plans; disabled plugins and changed image registries must not prevent cleanup.
- Provider delete-loop completion is not absence proof. Retain independent inventory and `INCOMPLETE` on unknown readback.
- GCE project restoration must follow VM absence and contribute its own restoration proof before custody/allocation release.
- Release CIDRs only at the existing pre-mutation or verified-absence points. Compensation failures must not hide the original apply failure.
- Result append rejection still terminalizes the generation and retains allocations for normal destroy. Do not move publication into provider compensation.
- Audit eager package exports and fresh-process imports. Moving default builders must not create `realization.guest`/GCP/cloud import cycles or construct clients at import time.

## Extensibility, verification, and non-goals

The next backend belongs at the explicit factory and operation interface, with its own admission and readback.
Its guest variation belongs in the existing secret-operation, execution-builder, and substrate-observer parameters.
It must not require another backend branch in lifecycle reporting or another copy of the verification sequence.
The installation bundle registry owns provider capabilities; `RANGE_BACKENDS` owns range admission.
The local factory maps admitted native implementations and must not become a second capability registry.

Behavioral evidence must exercise both providers, verification order, every proof failure, refusal timing, cleanup retention/release, and unchanged envelopes.
Reuse `tests/test_raes_range_ops.py`, `test_raes_gcp_apply.py`, `test_raes_ec2_apply.py`, and `test_raes_ec2_runtime.py`.
Operation-input/result, runtime-preparation, credential, guest-executor, activation, placement, and provider ownership suites cover the surrounding boundaries.
Platform plan-parity and operation-applier tests cover consumers outside the provisioner.

Targeted mutation checks should demonstrate that changed admission/proof gates matter; no mutation claim follows from this documentation-only preflight.
Prefer injected provider/transport operations and behavior assertions; do not expand ADR-019 internal-mock allowances to preserve old patch paths.

Repository gates remain `.github/quality-path-filters.yaml`, `.github/workflows/_shifter-engine.yml`, `.pre-commit-config.yaml`, and provisioner `pyproject.toml`.
Preserve Ruff, mypy, security, coverage, and file-size enforcement.
Run the full ADR guard and platform Import Linter for architecture changes; the latter does not validate standalone provisioner imports.
The Dockerfile ships only `shared.contracts` from platform shared code; a platform test environment must not conceal a runtime-only import failure.

No workflow, chart, Terraform, IAM, persistence, wire-version, retry-policy, image dependency, public API, or supported-backend change is required.
No generic cloud framework, dependency container, dynamic plugin registry, duplicate DTOs, parallel validators, or new exception family is justified.
Private pack content, names, adapters, and acceptance evidence remain in their owning repositories.
