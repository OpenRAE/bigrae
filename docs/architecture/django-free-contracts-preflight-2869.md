# Django-free provisioner contracts (#2869)

Architecture preflight, 2026-12-12, at `9fc774a51`.
Diataxis purpose: explanation for contributors.
[Issue #2869](https://github.com/OpenRAE/bigrae/issues/2869) requires a Django-free contract package and provisioner image, with unchanged behavior.
This note records design constraints. It does not implement the extraction or establish that a new guard passes.

## Package and image boundary

Use a regular `shared.contracts` subpackage under `shifter/shifter_platform/shared` for the provisioner's existing shared dependency closure.
This keeps contracts under `shared`, as ADR-001 requires, without another distribution, dependency resolver, or layer classification.
The portal and provisioner consume the same definitions.
Dependencies within that closure must resolve inside the subtree or through existing provisioner runtime dependencies.
Do not reach back into portal-only `shared` modules.

Keep `shared/__init__.py` and the new package initializer inert.
The provisioner image copies that parent initializer and the complete contracts subtree, rather than the full `shared` directory.
The parent initializer is necessary because Python executes it before a submodule.
Keep other existing image inputs, including `installation` and `shifter_adapter_sdk`, under their existing ownership.
The issue's phrase "only that package" concerns the replacement for copied platform `shared` code.
It cannot mean removing the provisioner itself or its required dependencies.

At this baseline, 35 directly referenced shared modules lead to a conservative static closure of 69 modules, including parent initializers.
That closure has no direct Django or DRF imports.
The count includes imports inside functions and type-checking blocks; it is inspection evidence, not a file manifest to maintain.
`shared.schemas.__init__` imports additional models and rebuilds Pydantic forward references.
`shared.warm_pool.__init__` imports compatibility and policy helpers.
Preserve these behaviors when relocating their packages; a leaf-only copy misses them.

The dependency closure includes existing runtime helpers, not only data transfer objects.
Examples include `guest_probe`, `remote_access`, `aws_session`, `aws_database_duties`, and GCP runtime compilation helpers.
Carry required existing helpers unchanged rather than copying their behavior into the provisioner or inventing a transport framework.
Do not move unrelated Django-free code merely because it is eligible.
If a module mixes contract declarations with portal-only wiring, separate only the necessary declarations and preserve the existing wiring owner.

Keep one definition of every schema, enum, exception, registry, and composition-bound provider.
Where existing portal callers or historical migrations need an old import path, use explicit re-exports of the canonical objects.
The contracts package must never import those compatibility modules.
Re-exports must preserve class identity and function globals, including the provider binding in `runtime_file_inputs` and the schema registry cache.
Do not duplicate mutable module state, load one source under two names, or add dynamic import aliases.

## Production dependencies are also image contents

The Dockerfile installs `requirements.lock` and `requirements-gcp.lock`, not `uv.lock` directly.
The production manifest and lock currently include `debugpy==1.8.20`.
Its installed vendored files include Django imports in `django_debug.py`, `pydevd_xml.py`, and `pydev_runfiles.py`.
No provisioner production Python source references `debugpy` at this baseline.
Thus removing the full `shared` copy alone cannot satisfy the literal image acceptance criterion.

Keep the debugger in development dependencies if needed; exclude it from the production export rather than deleting files from an installed wheel.
Verify the Python 3.12 image artifacts themselves; the inspected local environment uses Python 3.14.

Reuse `scripts/check_provisioner_locks/check_provisioner_locks.py` and the regeneration procedure in `rev1-build-deployment-provenance.md`.
Preserve hashes, the GCP overlay's resolved-version agreement, and the Dockerfile's `--require-hashes` installation.
Do not hand-edit generated hashes or add Django, DRF, or RAES to make an import test pass.
`shared.raes.contracts.provisioning_plan_producer()` reads installed RAES metadata only when called.
The provisioner may import the constants but must not start calling that portal producer helper.
Keep RAES tooling confined to its existing authoring and compilation boundary under ADR-031 and ADR-032.

## Cross-cutting controls to preserve

Paths below are relative to `shifter/shifter_platform`, unless marked otherwise.
The package move changes code ownership paths, not the following data flow or its trust decisions.

```mermaid
flowchart LR
  API[Authenticated portal request] --> Owner[Domain service authorization]
  Owner --> Input[Immutable Engine operation input]
  Input --> Worker[Provisioner validates identity and payload]
  Worker --> Cloud[Existing cloud and guest executors]
  Cloud --> Result[Append-only result envelope]
  Result --> Apply[Engine admission and result application]
```

| Layer and canonical incumbents | Required invariant |
| --- | --- |
| HTTP authentication and authorization: `config/_drf_settings.py`, `shared/api_tokens`, `shared/credentials.py`, `shared/authorization`, and owning domain services | Authentication, principal custody, ancestry resolution, and policy decisions remain portal responsibilities. A parseable contract is not permission to execute. No token, permission, endpoint, or authority change is needed. |
| Request shapes: `shared/api/strict_json.py`, `shared/api/closed_serializer.py`, and owning serializers | Keep HTTP shape validation separate from operation-input validation. Do not copy DRF serializers into contracts or replace closed requests with permissive dictionaries. |
| Launch authority: `engine/services/_launch/operation_inputs.py`, `_launch/payload_authority.py`, and `_launch/outbox.py` | Preserve immutable input composition, authorization rechecks, generation fencing, and dispatch ordering. No ORM query, service import, or startup binding belongs in the contracts subtree. |
| Worker identity and persistence: repository-root `shifter/engine/provisioner/db/operation_input.py`, `db/appends.py`, and Engine result application | Select the exact operation generation. Preserve request/resource/operation/version agreement, canonical digests, append identity, replay handling, and fail-closed missing-input behavior. Keep models, grants, transactions, locks, outbox, and retry ownership unchanged. |
| Native schemas and parsers: `shared/operation_envelope.py`, `operation_results.py`, `operation_result_payloads.py`, `persisted_envelope.py`, `schemas`, `raes/operation_input*`, and `warm_pool/activation_input.py` | Relocate the current definitions. Preserve keys, accepted versions, slugs, canonical serialization, size bounds, error types, and legacy cleanup acceptance. A module move is not a wire-version change. Do not merge Shifter operation envelopes with authored RAES intent or the SDK ABI. |
| Range admission and network policy: `shared/range_instantiation_policy.py`, `range_cells.py`, `range_escape.py`, `range_lifecycle_capability.py`, `subnet_coordination.py`, and `gcp_range_telemetry` | Preserve purpose/backend admission, escape checks, scenario-artifact validation, lifecycle capability decisions, allocation coordination, and closed telemetry policy values. A successful deserialization does not replace these policy gates. |
| Access and resource contracts: `shared/raes/{artifact_binding.py,content_delivery.py,participant_access.py,image_policy.py}`, `remote_access.py`, `sftp_root.py`, `vpn_pki.py`, `range_credentials.py`, `gcp_project_registration.py`, `gcp_range_projects.py`, `worker_trial.py`, and `worker_observations.py` | Preserve source identity, digests, allowed channels, image and username constraints, normalized file roots, PKI/rotation generations, project parity, trial identity, and bounded observations. Keep existing pinned guest transports and sanitized failure behavior. |
| SDK and runtime validation: repository-root `shifter/shifter_adapter_sdk/runtime.py`; `shared/runtime_plugin_binding.py`, `runtime_file_inputs.py`, and `runtime_plugin_preparation.py` | Reuse SDK `ClosedModel`, digest and decoding rules. Preserve extra-field rejection, instance revalidation, provider profile constraints, pin identity, preparation state, file verification, and concern authority. Do not replace existing models with another schema family. |
| Secret material: `shared/gcp_cloud_content.py`, `runtime_plugin_preparation.py`, `schemas/_raes_validation.py`, and existing credential resolvers | Keep ciphertext binding to the original plan, payload limits, secret rejection in reference-only records, and `repr=False` fields. Existing sidecar validation accepts its domain error class as a parameter. Reuse it rather than duplicating validation. Keep decryption and provider reads at their current authorized execution points. |
| Configuration and environment shapes: repository-root `shifter/installation/{registry.py,settings_gcp.py,render.py,runtime_inventory.py}`; platform `config/_runtime_env.py`, `_env_manifest.py`, and `env-manifest.json`; provisioner `config` | Preserve settings names, defaults, cloud/backend validation, and string-valued task environment mappings. Installer telemetry imports must resolve to the same policy class. No new setting or environment variable is required. Do not serialize a Pydantic object directly into a task environment. |
| Task secrets and admission: `shared/cloud/sensitive_env.py`, `cloud/kubernetes/_job_manifest.py`, and existing chart admission policies | Preserve `split_env`, Secret references, workload identity, fixed command shape, and file mounts. Keep credentials and payloads out of process arguments, literal Job environment values, build arguments, and image layers. The package move needs no change to Job profiles or admission policy. |
| Host and runtime: provisioner Dockerfile, repository-root `shifter/.dockerignore`, and Kubernetes hardening profiles | Preserve root-owned application code, UID/GID 10001, read-only root filesystem support, explicit writable workspace/cache mounts, and exclusion of local environments and virtual environments. Test the Python 3.12 provisioner as well as the Python 3.14 portal. Do not restore portal paths through `PYTHONPATH` to conceal missing packaged dependencies. |
| Error envelopes: `shared/exceptions.py`, `shared/api/errors.py`, `shared/errors.py`, and provisioner operation-specific failure classifiers | Preserve exception identity and existing translation boundaries. `OperationEnvelopeError` and `OperationResultError` alias the shared `ValidationError`. Keep DRF response rendering outside contracts. Truncation does not redact secrets: do not expose raw parser errors, provider diagnostics, Pydantic input values, or chained tracebacks. |
| Logs and audit: `shared/log_sanitize.py`, `shared/audit`, `config/_logging_config.py`, and provisioner `logging_config.py` / `log_redact.py` | Preserve request/operation correlation, structured fields, audit ownership, and safe failure classifications. Reuse existing sanitizers and identifier fingerprints. Do not introduce a logging framework or consolidate existing implementations as part of this extraction. |

Update `installation/settings_gcp.py` and `installation/render.py` to import the canonical telemetry policy in the new subtree.
Those imports run outside the portal too; portal-only re-exports will not exist in the reduced worker image.
The contract may validate a provider binding, but only the owning service authorizes and performs the effect.

## Other packaging consumers

These are required compatibility boundaries, even though the issue starts with the provisioner Dockerfile.

| Consumer | Existing artifact and extraction constraint |
| --- | --- |
| Installed configuration CLI | `shifter/installation/pyproject.toml` packages `shared.gcp_range_telemetry` through `package-dir` and the `canonical_gcp_range_telemetry` symlink. Align the mapping, symlink, parent package, and canonical import path. Test a built wheel outside the checkout; editable-source tests can conceal missing files. Keep one telemetry implementation. |
| GCP deployer | `platform/deployer/gcp/Dockerfile` copies telemetry into `/opt/bigrae/lib/shared/gcp_range_telemetry`. Its adjacent `Dockerfile.dockerignore` explicitly admits that source directory and excludes the installer symlinks. Align both files with the canonical policy location. Preserve other narrowly copied policies. |
| Artifact preparation worker | `shifter/packer/preparation/Dockerfile` copies `shared.enums`, `shared.exceptions`, and `shared.operation_envelope` individually. Its adjacent `Dockerfile.dockerignore` is also an explicit allowlist. Re-export wrappers alone will break the image unless their canonical definitions are shipped too. Preserve this worker's separate, restricted dependency and execution boundary. |
| Operator scripts and source assertions | `scripts/gcp/verify_range_audit_telemetry.py` imports the telemetry policy. `scripts/gcp/tests/test_ensure_vpn_pki.py` reads `shared/remote_access.py` to check the server-name constant. Update the import and source target where definitions move; keep the parity assertion rather than weakening it. |

The portal Dockerfile copies the platform tree; it will receive the subtree through that existing copy.
The deployer and preparation worker have different build contexts and Dockerfile-specific ignore files.
An allowlist update in `shifter/.dockerignore` cannot repair either context.
No additional package registry, image service, or published distribution is needed.

## Enforcement, consumers, and extension seam

Use the standard forbidden contract in repository-root `.importlinter` for `shared.contracts` against both `django` and `rest_framework`.
Keep indirect imports forbidden; checking only direct imports permits a dependency to reintroduce the framework.
Retain `include_external_packages = True` and all existing layer and cycle contracts.
Runtime isolation checks must also account for parent initializers and imports inside functions.
Do not use `TYPE_CHECKING`, lazy imports, optional-import fallbacks, or ignored edges to evade the boundary.
Record the effective rule in ADR-001 and `docs/technical/dev/adr-enforcement.md` when enforcement is implemented; do not claim it exists now.

Reuse the existing import-linter job, platform/provisioner lint and test lanes, and quality ownership machinery.
Review `.github/quality-path-filters.yaml` and `.github/workflows/deploy.yml` together with image build inputs.
The provisioner quality unit currently does not include platform `shared` paths.
Contract-only edits must select provisioner validation and relevant image builds, as well as platform validation.
Use the contracts directory pattern as that seam; a future contract module should not require another Dockerfile copy entry or module allowlist.
Include installer, preparation-worker, and deployer checks when their packaged dependencies change.

Keep `scripts/check_layer_imports/layer_imports.yaml`, `.importlinter`, Ruff configuration, coverage ownership, and source-to-handbook references consistent with moved paths.
Keeping contracts inside `shared` avoids a new top-level architecture classification.
Search maintained hidden guidance and runtime import strings, not only Python import statements.

Existing verification owners include these paths:

- `shifter/engine/provisioner/tests/test_dockerfile.py`: source layout and opt-in real-image runtime checks.
- `shifter/engine/provisioner/tests/test_provisioner_db_operation_input.py` and `test_wire_contract.py`: immutable input and wire behavior.
- `shifter/shifter_platform/tests/shared/test_operation_envelope.py`, `test_operation_results.py`, and `schemas/`: canonical schema and parser behavior.
- `shifter/shifter_platform/tests/shared/raes/test_plan_provisioner_parity.py`: producer/consumer parity without importing RAES into the worker.
- Installer telemetry tests, runtime-file/provider binding tests, sensitive-environment tests, and existing Django startup checks: non-provisioner consumers and process composition.
- `shifter/packer/tests/test_preparation_worker.py` and existing deployer checks: separately copied shared definitions and reduced build contexts.

Prove the boundary in a fresh process with only the shipped source layout and production dependencies available.
The current provisioner pytest configuration includes the full platform directory and can hide a missing copied dependency.
Exercise representative public entrypoints and contract imports without Django settings, portal source fallback, network calls, or import-time provider construction.
Preserve schema forward-reference resolution and object identity across supported old and new import paths.
Inspect the final image's copied source and installed Python modules for Django and DRF imports; successful import alone misses dormant optional code.

Extend the existing Docker tests rather than adding a second build harness.
The real-image smoke is opt-in today, so a skipped smoke cannot establish the image acceptance criterion.

For negative verification, a temporary direct Django import and an indirect import through a framework-dependent helper must each break the new contract.
A temporary reintroduction of the full `shared` copy must break the image-content check.
Remove these mutations after verification. Do not add a separate mutation-testing framework for this move.
Run the existing required ADR guard and import-linter commands; keep native checks for any workflows or other guardrails actually changed.

## Non-goals and current verification limit

This issue does not redesign APIs, schemas, exception hierarchies, cloud adapters, persistence, lifecycle workflows, authentication, or adapter installation.
It does not split every module in `shared`, add a published contracts distribution, change the RAES pin, or reorganize unrelated pure helpers.
It does not alter supported providers, migrate stored data, add compatibility switches, weaken enforcement, or publish a release.
No private pack content or operational evidence is needed.

At the preflight baseline, all 20 existing Import Linter contracts pass.
The full ADR guard fails because exception entry 19 for `ADR-004-R11` expired on 2026-12-11.
That existing policy failure needs its own valid resolution; this preflight does not extend an exception or bypass the check.
No extracted package or rebuilt image has been validated by this documentation-only preflight.
