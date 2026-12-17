# Provisioner responsibility packages, issue #2864

Status: architecture guidance and package design. This explanation adds no runtime behavior or new ADR rule.

Contract: issue #2864 requires responsibility packages, small public initializers, responsibility-based module names, the existing 500-line limit, and unchanged behavior.
There is no attached requirement. Existing requirement traceability still needs valid paths after moves.

Review baseline: `3b30e45f2e589fa3706940beeeaf8092559b8751`, 2026-11-24.
The checkout has 138 top-level Python files, compared with 140 in the issue description.
`raes_gcp_plan.py` has 538 physical lines; `gcp_range_cell_firewall.py` has 533.
Several other files have 497–499 lines. Relocation alone does not establish compliance with Sonar S104.

## Package boundaries

Use ordinary Python packages and explicit imports. No new runtime dependency, discovery mechanism, registry, or import loader is necessary.
Package names express ownership; leaf names express the module's responsibility without repeating the package prefix.
Identifiers inside modules need no mechanical renaming. Meaningful words such as `host_keys` are responsibilities, not redundant grouping prefixes.
Keep `main.py` as the existing standalone entrypoint.

The following scopes distinguish responsibilities. The first column names the module families before the move.

| Current family | Ownership and boundary |
| --- | --- |
| `raes_plan*`, `raes_acl`, `raes_composition`, `raes_service` | Plain-data plan reader, value objects, and authored-intent accessors. |
| `raes_gcp_*` | RAES-to-GCE realization, including planning, apply, verification, activation, and compensation. This consumes the reader and GCE primitives. |
| `gcp_range_cell_*`, `gcp_range_cells`, `gce_range_cell_power` | GCE resource plans, clients, API operations, network policy, and provider readback. Keep compatibility `RangeSpec` interpretation separate from RAES interpretation. |
| `gcp_project_*` | Registered-project baseline capture, authorized realization, independent inventory, readback, and restoration. These are not range-cell provisioning. |
| `ngfw_*` | Device lifecycle, polling, attachment state, Terraform adaptation, and post-provision operations. Existing `plans` and executors remain reusable collaborators. |
| `provisioner_db*` | Database connection, immutable input reads, result appends, and retained compatibility queries. Distinct modules retain their different transaction and failure policies. |
| `_gdc_vm_*`, `gdc_vmruntime_assets` | GDC VM Runtime manifests, credentials, templates, and lifecycle. Distinguish GDC from GCE and from GDC scenario Pods. |
| `gdc_vmseries_*`, `gdc_range_networks` | GDC device realization and GDC network realization respectively; reuse existing VM and Kubernetes operations. |
| `ec2_*`, `raes_ec2_*` | EC2 resource realization versus RAES-to-EC2 adaptation. Share existing EC2 primitives without making either depend on GCE orchestration. |
| Other `raes_*`, `range_*`, `terraform_*`, instance/setup helpers | Keep authored-intent interpretation, range orchestration, guest setup, and Terraform execution distinct. Reuse `range_ops`, `terraform_base`, `components`, `plans`, `executors`, and `orchestrators`. |
| `runtime_plugin_*`, `worker_trial_*`, `vpn_*` | Separate isolated adapter consumption, disposable trials, and participant VPN lifecycle. Do not fold these workflows into a generic runner. |
| Secret, host identity, output, logging, and configuration helpers | Retain one owner per cross-cutting concern. Reuse `config`, `cloud`, existing secret helpers, and `state_helpers` rather than creating provider copies. |

Do not introduce a top-level `raes` or `raes_runtime` package: these names belong to the external RAES module family.
Avoid standard-library and installed-package names such as `logging`, `secrets`, and `types` at the provisioner's import root.
The independently deployed provisioner has no Django or domain ORM dependency.
Its `config` and `cloud` packages are distinct from the platform composition root and platform cloud adapters.
Moving files does not permit imports across that deployment boundary.

`cloud/aws` and `cloud/gcp` contain paired service adapters, enforced by the existing `cloud-factory-seam` check.
Do not place provider-specific realization workflows there merely to group cloud code.

New package initializers expose only the public types and operations consumers need.
Internal modules import their defining siblings directly, rather than calling back through an initializer that imports them.
Preserve function-local imports and `TYPE_CHECKING` boundaries where they prevent cycles or defer optional provider dependencies.
Importing a reader or another provider's package must not start cloud clients, read secrets, connect to PostgreSQL, or require deployment configuration.

Existing `config` and `terraform_base` demonstrate responsibility packages.
Their historical collaborator re-exports for monkeypatching are not a reason to build new forwarding machinery.
There must be one definition of each DTO and exception class; re-exports retain object identity.
Do not load the same source under both a short module name and a qualified alias.

## Package map

Each row is one package below `shifter/engine/provisioner`.
The package name states the responsibility; the leaf names state the module role.

| Package | Responsibility | Modules |
| --- | --- | --- |
| `realization.plan` | Plain-data reader for the serialized RAES plan, its authored-intent accessors, and pure projections | `reader`, `types`, `values`, `contract`, `domain`, `resources`, `addressing`, `acl`, `composition`, `services`, `access`, `identity`, `snapshot`, `bootstrap` |
| `realization.guest` | Provider-neutral guest realization and its readback | `targets`, `account_credentials`, `active_directory`, `content_delivery`, `content_payload`, `delivery_contract`, `composition_verification`, `operating_system`, `participant_host_keys`, `preconfigured_host_readiness` |
| `realization.gcp` | RAES-to-GCE planning, apply, verification, and teardown | `plan`, `plan_errors`, `adapter`, `addressing`, `apply`, `apply_types`, `attempt_cleanup`, `destroy`, `firewall`, `image`, `inventory`, `network_allocation`, `openvpn`, `secret_ops`, `substrate_observation`, `verification`, `vpn_apply`, `vpn_plan` |
| `realization.gcp.activation` | Warm-pool activation: scrub, realize, and negative verification | `activate`, `gce_ops`, `claimant_access`, `existing_cell` |
| `realization.ec2` | RAES-to-EC2 realization and the native EC2 resources it owns | `apply`, `image`, `runtime`, `guest_instance`, `guest_secrets`, `network`, `network_apply`, `cleanup` |
| `realization.range` | Native range lifecycle operations and bounded results | `ops`, `cloud`, `contract`, `members`, `worker_observation` |
| `gcp.range_cell` | GCE range-cell resource plans, API operations, network policy, and readback | `backend`, `clients`, `credentials`, `destroy`, `escape_checks`, `firewall`, `host_binding`, `host_identity`, `naming`, `ops`, `outputs`, `placement`, `plan`, `power`, `resources`, `scenario`, `shared_nat`, `types`, `vertex_creds` |
| `gcp.project` | Registered-project baselines, realization, inventory, readback, and restoration | `baselines`, `inventory`, `readback`, `registration`, `runtime`, `terraform` |
| `gcp` | GCP range secret identities and guest credentials | `dynamic_secrets`, `guest_secrets` |
| `gdc.vm_runtime` | GDC VM Runtime guest lifecycle | `assets` and private helpers `_disks`, `_image_source`, `_kube`, `_naming`, `_runner`, `_secrets`, `_templates` |
| `gdc.vmseries` | VM-Series device lifecycle on GDC | `lifecycle`, `assets`, `common` |
| `gdc` | GDC network realization and scenario Pods | `networks`, `scenario_pods` |
| `ngfw` | NGFW device lifecycle, polling, state, and Terraform adaptation | `provisioning`, `deprovision`, `provider_state`, `terraform_runner`, `runtime`, `runtime_ops`, `polling`, `post_provision`, `native_identity` |
| `db` | Provisioner database access | `core`, `appends`, `ngfw`, `operation_input` |
| `instances` | Per-instance guest setup | `setup`, `orchestrator`, `password_setup`, `dc_setup`, `agent_assets` |
| `guest` | Provider-neutral guest contracts | `host_keys`, `outputs` |
| `range_terraform` | Terraform-backed range provision and destroy | `ops`, `variables`, `runner`, `backend_resolution`, `ngfw`, `ami` |
| `runtime_plugin` | Isolated adapter preparation and execution | `preparation`, `execution`, `values` |
| `vpn` | Participant OpenVPN profiles, issuance, and secret storage | `profiles`, `profile_ops`, `secret_store` |
| `worker_trial` | Disposable worker trials | `ops`, `target` |
| `plans.ngfw` | Setup plans for NGFW device lifecycle and policy | `provision`, `deprovision`, `start`, `stop`, `configure_subnets`, `add_address`, `remove_address`, `add_rule`, `remove_rule` |
| `plans.raes` | Setup plans for RAES guest realization | `active_directory`, `content_delivery`, `composition_verification`, `feature_service`, and private script modules |
| `executors.aws` | AWS API command executor | `api` and private helpers `_ec2`, `_routes`, `_vpc_endpoints` |
| `executors.guest_ssh` | Guest SSH executors over private networking | `direct`, `range_pod`, and private helpers `_process`, `_readiness` |
| `orchestrators.setup` | Setup plan orchestration | `orchestrator` and private mixins `_logging`, `_panos`, `_types` |
| `config._gce` | GCE range-cell configuration | `range_cell`, `profile`, `image_keys`, `required` |

`main`, `events`, `logging_config`, `log_redact`, `state_helpers`, and `subnet_allocation` stay at the import root.
They have one responsibility each and no group.
The existing `catalog`, `cloud`, `components`, `range_ops`, `terraform_base`, and `utils` packages do not change.
The existing `config`, `executors`, `orchestrators`, and `plans` packages keep their other modules; their prefixed groups become the subpackages in the table.
`gdc_scenario_pods` moves without change to `gdc.scenario_pods`.
The `executors` leaf names avoid `executor`, because the ADR-019-R1 guard treats every module stem as a first-party import root.

The `realization` root avoids the `raes` name of the installed RAES runtime.
Leaf names such as `types` stay inside a package, so they do not shadow standard-library modules.

### Package interfaces

A package initializer imports and lists only the public names that other packages use.
A module imports a sibling module in its own package directly.
A module-level import of a public name from another package uses that package initializer.
A private name stays on its defining module path.
Tests import and patch the defining module, as the `unittest.mock` "where to patch" rule requires.

Importing `realization.plan` loads only plain-data modules, so the platform parity tests import it by its package path.
The setup orchestration modules log on the fixed channel `orchestrators.setup_orchestrator`, because callers pin handlers to that name.
At import time, the dependencies between packages form an acyclic graph.
Function-local and `TYPE_CHECKING` imports use the defining module, so they load no extra modules and keep their cycle protection.

### Contract and guard identifiers

ADR-032 records the plan reader as `shifter.engine.provisioner.realization.plan`.
`docs/adr/index.yaml`, the ADR registry contract check, and its fixture change together.
The ADR-019-R1 baseline keeps its aggregate count of 407; 59 entries change to the new patch-target paths.
A dated exception records that change, as the #687 bootstrap test split did.
The two modules above 500 physical lines have no open Sonar S104 issue; the move does not change their content.

## Preserved trust and data flow

The [current handbook](../technical/architecture.md#commands-results-and-events) and ADR-031, ADR-032, ADR-041, and ADR-043 govern these boundaries.
The package refactor preserves this flow:

```mermaid
flowchart LR
    A[Authorized CMS and Engine command] --> B[Immutable operation input]
    B --> C[Provisioner envelope and payload validators]
    C --> D[Plain-data reader and backend admission]
    D --> E[Provider and guest execution]
    E --> F[Bounded versioned result append]
    F --> G[Engine generation and ownership validation]
    G --> H[Atomic domain state, audit, and event outbox]
```

Retained compatibility families still have their incumbent SQL writers and shadow results.
Do not turn them into authoritative appends, or turn authoritative appends into best-effort writes, during packaging.
The diagram describes the authoritative operation boundary; it does not claim that every compatibility path has completed cutover.

Paths in the next table are relative to `shifter/engine/provisioner`, unless a platform or installation prefix is stated.
`shared` and `engine.services` refer to `shifter/shifter_platform` packages; deployment ownership remains unchanged.

| Cross-cutting layer | Canonical incumbent and invariant |
| --- | --- |
| Authentication and authorization | Existing CMS services and serializers authorize callers; `engine/launch_payload_authority.py` authorizes dispatch. `engine/launch_intents.py` validates commands. Packaging adds no public action, scope, or authority from argv or environment. |
| Operation identity and transport shape | `db.operation_input` reads the exact operation generation. `shared.operation_envelope` validates version and discriminators; `shared.raes.operation_input` and `shared.warm_pool.activation_input` validate payloads. Missing or mismatched input fails closed, without a domain-table fallback. |
| Authored plan and realization policy | `realization.plan` and its contract/value/domain helpers retain exact producer-version, kind, resource, authority, scalar, and network checks. `shared.range_instantiation_policy`, `range_terraform.backend_resolution`, and `realization.range.contract` retain backend/purpose admission. Validation precedes provider mutation. Do not introduce another plan schema. |
| Configuration and environment binding | `config._env`, `config._crypto.resolve_cloud_provider`, GCE/GDC loaders, `installation.registry`, and `cloud._require_capability` own existing parsing and provider capability selection. Preserve defaults, precedence, explicit backend binding, and fail-closed behavior. Do not consolidate distinct boolean parsers merely because their names resemble each other. |
| Launch environment and workload admission | Platform `engine/ecs/_env.py`, `shared.cloud.sensitive_env`, `shared.cloud.kubernetes`, installation renderers, and `platform/charts/shifter/templates/validatingadmissionpolicy-provisioner-jobs.yaml` own environment projection and Job admission. Keep command, image, identity, namespace, and Secret-reference shapes unchanged. No package-name environment selector is needed. |
| Credential and target isolation | `config._crypto.decrypt_field`, `cloud` secret-store factories, `gcp.dynamic_secrets`, provider guest-secret helpers, and `executors.factory` retain existing encryption, audience classification, secret naming, host-key verification, and management/participant separation. Do not derive cloud names or secret IDs from Python module paths. |
| Provider ownership and isolation | `gcp.range_cell.host_binding` retains image, ownership, and hardware readback checks. `realization.ec2.cleanup` retains original-generation ownership fencing. Firewall planners retain CIDR and access checks; `gcp.range_cell.escape_checks` remains the static isolation checker. GCP project leases and baselines retain `authorize` checks, material verification, and independent setup/restoration readback through `gcp.project.runtime`, `gcp.project.baselines`, and `gcp.project.readback`. |
| Private adapters | `runtime_plugin.preparation`, `runtime_plugin.execution`, `shared.runtime_plugin_binding`, `shared.runtime_plugin_preparation`, and `shifter_adapter_sdk` validate immutable bindings, digests, authorized targets, and bounded plans. Adapter code stays in the isolated worker; moving modules never authorizes direct plugin imports or pack-specific branches. |
| Trial and VPN inputs | `shared.worker_trial.parse_worker_trial_input`, SDK `parse_trial_output`, and existing size limits treat worker output as untrusted data. Output cannot select a command, path, or destination. `shared.vpn_pki` parsers and `vpn.profile_ops` retain profile/generation matching, certificate verification, and immutable material checks. |
| OS and subprocess exposure | `main.py` and platform `engine/launch_intents.py` retain canonical identifier-only launch argv. `terraform_base`, `executors`, and the provisioner Dockerfile retain argv-list subprocess calls, existing stdin/file secret channels, non-root execution, immutable code, private workspaces, and cleanup. Do not place credentials, signed URLs, or payload JSON in process arguments. |
| Database and coordination | `db.core.get_db_connection` retains RDS IAM/TLS verification and the explicitly validated loopback Cloud SQL proxy mode. `components/network/_allocate.py` and `shared.subnet_coordination` retain synchronous Engine-owned allocation functions. `_db.py` delegates to the canonical connection factory and supplies provider network observation. Keep parameterized SQL, grants, lock scope, savepoints, atomic appends, idempotency keys, and generation fencing unchanged. No ORM, new repository framework, migration, or wider grant is needed. |
| Results, state, audit, and events | `db.appends`, `shared.operation_results`, `shared.operation_result_payloads`, `shared.enums.ResourceStatus`, and `state_helpers` retain existing shapes. Platform `engine.services._operation_apply` validates ownership, digest, generation, and legal ordering before atomic state/audit/outbox writes. Keep audit and event ownership there. |
| Exceptions and error envelopes | Preserve existing `RaesPlanError`, `OperationInputError`, `CloudError`, `TerraformCommandError`, and domain exceptions as the same classes. `realization.range.contract._classify_failure` and `state_helpers._authored_failure_message` retain authored diagnostics. Platform `shared.errors` and `shared.api.errors` retain public error envelopes. Raw provider, guest, SQL, or Terraform exceptions must not enter durable results or public messages. |
| Logging and observability | `logging_config.configure_logging`, its ECS formatter, `log_redact`, and `shared.log_sanitize` remain the incumbents. Preserve correlation fields and diagnostic classification. Character escaping or truncation is not secret redaction. Module moves change `logging.getLogger(__name__)`; retain known consumer-facing logger names or verify their consumers before accepting the change. |

## Relocation hazards and evidence boundaries

| Hazard found in this checkout | Required preservation |
| --- | --- |
| `Path(__file__).parent` in `gdc.vm_runtime._templates`, `range_terraform.runner`, `ngfw.terraform_runner`, and `gcp.project.terraform` | Resolve the same existing templates and Terraform modules after relocation. Reuse `pathlib` and existing runner/workspace configuration. Do not duplicate assets or add cwd-dependent discovery, a resource registry, or user-controlled search paths. |
| Dockerfile copies provisioner contents into `/app`, with `shared`, installation, and SDK under `/opt/shifter-libs` | Preserve `python main.py`, the image's `PYTHONPATH`, and local `engine/ecs/_local.py` dispatch. Imports must work without the test fixture's `sys.path` injection or dependencies installed only in the platform environment. |
| ADR-032 executable `cross_process_validation` identifier | The identifier changes to `shifter.engine.provisioner.realization.plan`. `docs/adr/index.yaml`, `scripts/adr_guard/_guard/checks/adr_registry_contracts.py`, and its fixture in `scripts/adr_guard/tests/test_adr_guard.py` change together. The closed contract keeps all other values. |
| Platform `tests/shared/raes/test_plan_provisioner_parity.py` loaded the plan reader by path and a synthetic module name | Adapt the harness to the real package and preserve producer-to-consumer assertions. A relative-import package initializer cannot be loaded as an unrelated flat module. Do not accidentally replace the platform's installed RAES package. |
| String imports, source inspection, and cached modules | Preserve `ngfw.runtime_ops._load_ngfw_ops_plan` operation mappings. Update affected `patch` targets, `sys.modules` entrypoint fakes, and source paths such as `tests/test_wire_contract.py`. A source-scanning guard must still inspect implementation, rather than an empty initializer. |
| Existing import cycles | Lazy/type-only edges connect DB/appends, NGFW runtime/DB, RAES apply/activation-apply, and activation/range orchestration. Do not make them eager through aggregate re-exports. Import-order checks need fresh processes; a populated `sys.modules` can hide a cycle. |
| ADR-019 internal-patch baseline | `scripts/adr_guard/boundary_mock_baseline.json` records legacy targets. Renaming a target is an addition under its ratchet. Prefer external-boundary assertions or existing injected fakes. Do not increase allowances or add facade callbacks solely to preserve internal mocks. |
| Maintained path references | Update affected ADR evidence, `docs/adr/documentation-coverage.yaml`, and existing requirement links, including PLAT-003 and PLAT-238 where their targets move. This creates no requirement for #2864. Preserve historical records as historical evidence. |
| CI, static analysis, and file-size enforcement | `.github/quality-path-filters.yaml`, `_quality.yml`, `_shifter-engine.yml`, `.pre-commit-config.yaml`, `sonar-project.properties`, and package `pyproject.toml` own coverage, lint, type, security, and test scopes. Nested files must remain covered. Retain S104, Ruff C901, coverage floors, and existing exclusions without broadening them. |

Behavior evidence must cover accepted outputs and rejected inputs, including failure classification, cleanup, activation ordering, and generation fencing.
Activation retains scrub-before-realize-before-negative-verification ordering; module organization must not create a shortcut around it.
Keep deterministic provider names, tags, ownership labels, secret references, and teardown reconstruction identical for retained resources.
Useful incumbents include provisioner CLI, operation-input/result, wire-contract, subnet-coordination, Terraform-workspace, backend, and guest-execution tests.
Platform parity and effective-privilege tests cover consumers outside the moved package.
Test external transports or existing injected ports; do not add tests whose sole assertion is the new directory layout.

Targeted mutation checks are useful for touched validation or error-classification behavior; directory renames alone have no meaningful mutation target.
Full suites and image qualification belong to existing CI lanes, without publishing or deploying from this preflight.

Required architecture checks remain `python3 scripts/adr_guard/adr_guard.py --all --level ci` and the platform import-linter command from `AGENTS.md`.
The platform import-linter checks Django package boundaries; it does not prove standalone provisioner imports or resource lookup.
Use provisioner Ruff, formatting, mypy, and targeted behavioral checks for the affected packages.
Run actionlint if workflows change. Other stack validators apply only if their corresponding artifacts change.
Document architecture-guard changes with the existing ADR enforcement records; packaging does not justify policy exceptions.

## Extensibility and non-goals

The next provider or realization variation belongs behind existing cloud capabilities, typed clients, and planner/apply options.
Preserve `RaesGcePlanOptions`, `RaesGceApplyOptions`, injected clients/secret operations, `ActivationOps`, and explicit per-operation backend arguments.
Keep operation identity and contract versions independent of package paths.
A new leaf responsibility should fit inside its owner without adding eager imports to unrelated providers or changing shared wire contracts.
No new plugin registry, universal workflow object, schema, exception hierarchy, or package-selection configuration is warranted.

This issue changes organization and the references necessary to preserve behavior.
It does not redesign lifecycle orchestration, finish persistence cutover, unify setup plans with authored RAES plans, upgrade dependencies, or broaden backend support.
It does not change public commands, status vocabulary, payload contracts, Terraform state keys, cloud identities, credentials, authorization, retries, or cleanup semantics.
Split files above the limit along existing responsibilities; do not merge responsibilities to reduce file count or hide code in initializers.
Do not leave prefixed compatibility modules, wildcard exports, `sys.modules` aliases, or custom import hooks as the final grouping mechanism.
Keep private pack content, adapters, scripts, images, and operational evidence in their owning repositories.
