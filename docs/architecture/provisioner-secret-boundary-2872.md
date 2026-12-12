# Provisioner secret and provider boundary (#2872)

Architecture preflight, 2026-12-11, at `52ccfc87a`.
Diataxis purpose: explanation for contributors.
[Issue #2872](https://github.com/OpenRAE/bigrae/issues/2872) requests a refactor that preserves behavior.
This record defines boundaries before implementation; it is not an implementation plan or evidence of delivery.

## Decision and scope

Extend the existing provisioner `cloud.types.SecretsStore` and its AWS/GCP adapters to cover the secret operations used by provisioner Python code.
Keep secret-store SDK construction, SDK request/response shapes, and provider exception interpretation inside `cloud/`.
Expose explicit operations with documented failure semantics, rather than a client accessor or arbitrary SDK request dictionaries.
Reading, conditional creation, publication, ownership verification, staged rotation, and deletion have different semantics; generic CRUD does not capture them.
Do not make an unsupported provider operation silently succeed or imitate another provider's behavior.

Domain code retains credential purpose, subject identity, generation, password policy, public-key derivation, and guest installation order.
Existing `VpnSecretOps`, `RaesGceSecretOps`, `RaesAccountCredentialOps`, and `RaesDirectorySecretOps` remain domain operation bindings.
They consume storage operations; they are not competing secret-store protocols.
Keep cloud adapters independent of realization, VPN orchestration, Django settings, models, and platform cloud implementations.
The provider SDKs, `typing.Protocol`, and existing helpers are sufficient; no dependency container, broker, plugin registry, or new library is needed.

ADR-005, ADR-008-R7, ADR-011, ADR-019, ADR-043, and ADR-073 already govern these boundaries.
No new ADR or exception is needed for this refactor.
The provisioner and platform have separate process responsibilities and intentionally separate cloud protocols.
Do not import the platform `SecretsStore` to remove that separation.
Its source currently exposes only `get_secret`; the cloud-adapter reference was corrected to match this source.

`ConfigStore` also uses Secret Manager on GCP, but retains its separate parameter contract.
Sharing a provider service does not merge configuration lookup, database authentication, and credential lifecycle.

## Storage interfaces and data flow

`SecretsStore[SecretContext]` exposes payload reads, conditional creation, and exact deletion.
The context parameter preserves the different provider contracts.
Provider-specific lifecycle methods retain their explicit context.
GCP conditional creation accepts its existing migration locations and retry settings.
The AWS owned-secret adapter accepts exact names, range ownership, KMS identity, and rotation tokens.
It does not interpret GCP migration locations.

Domain code supplies names and factories, then receives references and payloads.
Only cloud adapters construct SDK requests or interpret provider exceptions.

```mermaid
flowchart LR
    subgraph Process[Provisioner workload identity]
        Input[Validated operation input] -->|Range and generation| Domain[Credential domain operations]
        Domain -->|Exact references and value factories| Store[Cloud secret adapters]
        Store -->|References and payloads| Domain
        Domain -->|Credential over pinned channel| Guest[Guest management transport]
    end
    Store -->|Authenticated SDK requests| Provider[(Existing provider secret store)]
    Provider -->|Payload and metadata| Store
    Guest -->|Installed credential| Target[Untrusted guest]
```

The provider boundary uses existing workload IAM and authenticated SDK transport.
The guest boundary uses the existing pinned management connection.
Foreign AWS metadata must stop reads, writes, and deletion.
GCP permission failures must not trigger creation in another project.
Existing behavioral tests exercise these controls and concurrent publication.
No deployment, IAM, persistence, or public API change is required.

The system context diagram remains valid because these data flows already exist.

## Database transport correction

The security review found that password connections returned before the transport policy was applied.
Remote password connections must not inherit libpq's opportunistic TLS default.
AWS password connections use the existing RDS certificate and hostname verification policy.
GCP password connections require the native Cloud SQL connector instead of the legacy direct password path.
The current installation schema already requires native SQL through `GcpBackendSettings.validate_native_policy_datastore`.
The connector keeps its existing normalized IAM login and password-free contract.

Local password connections may disable TLS only for literal loopback addresses when the runtime permits development defaults.
The existing runtime-default predicate supplies this runtime decision.
A development signal does not permit plaintext connections to remote hosts.
Deployed loopback connections do not acquire a development exception.
Regression tests cover password authentication, TLS refusal, native GCP restrictions, and local exception bounds.
This correction changes refusal behavior for insecure password configurations.

## Preflight repository inventory

Paths below are relative to `shifter/engine/provisioner/`, unless marked otherwise.
The issue's historical filenames and module counts are not the current edit inventory.

| Owner at the preflight baseline | Load-bearing behavior |
| --- | --- |
| `config/_crypto.py`, `cloud/__init__.py` | `resolve_cloud_provider(env=None)` already normalizes and validates identity through `installation.registry`. Factories separately require the declared `BackendCapability`. |
| `db/core.py`, `realization/ec2/runtime.py` | Three consumer reads bypass the resolver: GCP proxy admission, AWS database TLS selection, and native EC2 admission. The historical enrollment module is absent. |
| `cloud/aws/secrets.py`, `cloud/gcp/secrets.py`, `cloud/gcp/base.py` | Existing payload reads, error suppression, identifier fingerprints, and GCP version-name resolution are canonical adapter behavior. |
| `gcp/dynamic_secrets.py` | Owns `DynamicSecretClass`, canonical naming, `SecretLocations`, `SecretRetrySettings`, publication waits, create-race handling, and exact-location deletion. It calls SDK-shaped methods despite using structural client types. |
| `gcp/guest_secrets.py`, `gdc/vm_runtime/_secrets.py`, `gdc/vmseries/assets.py` | Combine domain naming/key generation with Secret Manager construction and calls. GDC also creates Kubernetes image/cloud-init Secrets; those are a separate resource lifecycle. |
| `vpn/secret_store.py` | Separates static issuer reads from generation and individual participant profiles. Individual operations accept recorded storage project, environment, and issuer coordinates. |
| `gcp/range_cell/vertex_creds.py` | Deletes exact legacy credential copies only. It never reads their payload or manages service-account keys. |
| `realization/ec2/guest_secrets.py`, `realization/ec2/runtime.py` | Own AWS credential checks, first creation, readback, staging, promotion, deletion, and bounded client lifetime. These paths also need the storage boundary. |
| `realization/range/worker_observation.py` | Calls the existing GCP adapter's static `get_secret` directly for a fixed private management probe. Preserve this caller when changing adapter construction. |

`gcp/project/inventory.py` separately uses bounded authenticated REST calls for registered-project metadata and exact owned-version reads.
It is not a Secret Manager SDK bypass, nor permission to broaden the credential port into project administration.
Preserve its project/ownership checks, complete-inventory semantics, response bounds, and baseline-payload prohibition.
Terraform resources and `terraform/modules/range/templates/openvpn_gateway_aws.py.tpl` run in different contexts; they cannot import this Python package.
The issue does not authorize replacing guest runtime code or moving every repository secret integration into the provisioner.

## One provider resolver, without a cycle

Retain the semantics of `config.resolve_cloud_provider`; relocate its implementation to a dependency-light module under `cloud/` to satisfy the literal boundary.
A compatibility re-export can preserve existing callers, but must not contain a second environment read or policy implementation.
`cloud/__init__.py` must cease depending on the configuration facade for provider resolution.
Otherwise importing the new leaf through `cloud` can re-enter a partially initialized `config` package.
Keep imports free of credential resolution, client construction, network calls, and provider selection side effects.
Field decryption and `enc:v1:` compatibility remain with `config/_crypto.py`; moving provider resolution does not move or replace encryption policy.

Preserve the injectable environment mapping, normalization, registry validation, and existing development-default predicate.
Missing deployed configuration fails closed; `ENVIRONMENT=development` alone does not permit the historical AWS default.
Do not add caching, a second supported-provider list, or deployment selection through ambient SDK defaults.
Factories retain `_require_capability`; knowing a backend name does not prove that it implements a requested operation.
Provider resolution also rejects a registered bundle with no runtime capabilities.
The registry remains declarative and imports no runtime adapter implementation.

Raw comparisons currently differ from the resolver for uppercase, whitespace, missing values, and unsupported identities.
Characterize those cases at each migrated consumer; use the established normalized policy rather than preserving contradictory local interpretations.
In particular, normalization must never select weaker AWS TLS or make invalid configuration choose another provider.
Keep installation provider identity separate from persisted `range_backend`, resource generation, placement, and per-profile storage coordinates.
Destroy and retry must not reconstruct an existing credential's location from a changed deployment default.

## Storage invariants to preserve

GCP lifecycle code must reuse the existing dynamic-secret algorithm, not rewrite it around `get_secret` and catch-all creation.
Move SDK-dependent pieces below the boundary without copying their naming schema or exception class.
`gcp/__init__.py` imports guest helpers, so importing its facade from a cloud adapter can create a cycle.
Any moved shared values need a lower owner with compatibility re-exports, not a cloud-to-domain import.
Keep GCP-specific migration locations GCP-specific; do not make AWS interpret project paths or legacy/canonical pairs.

- Require explicit `GCP_DYNAMIC_SECRET_PROJECT_ID` and the existing valid `ENVIRONMENT` namespace.
  Explicit equality with the platform project remains supported; omission never implies equality.
- Preserve existing names and closed audience classification through `DynamicSecretClass` and `canonical_secret_id`.
  A secret name is part of IAM policy, not cosmetic metadata; callers cannot select an arbitrary participant audience.
- Read exact legacy locations before canonical locations. After project separation, create only in the configured dynamic project.
  A missing latest version does not prove a missing container: inspect the container and wait boundedly for publication.
- A concurrent loser reuses the winner. Generate a GCP value only after winning container creation.
  Retry publication with the same value and existing `SecretRetrySettings`; an empty container never receives a competing credential.
- Treat only provider absence as absence. Permission denial, exhausted publication waits, decoding failures, and unavailable projects must propagate safely.
  Delete the existing exact location set and ignore only already-absent secrets; do not add prefix enumeration.
- Preserve explicit version references through `build_secret_version_name` without appending another `/versions/latest`.
  Keep returned resource references distinct from payloads; do not silently change existing string/binary decoding behavior.

`SecretRetrySettings` bounds application publication loops, not individual network requests.
Current provisioner GCP calls omit explicit transport deadlines; the platform's separate `secrets_request_timeout()` does not govern them.
Preserve effective SDK retry behavior and identify any proposed timeout-policy change separately; do not add another retry loop or import platform settings.
GCP creation retains its existing automatic replication shape; AWS KMS parameters must not acquire unrelated GCP meanings.

AWS must retain `Ec2GuestSecrets` behavior while its SDK interaction moves behind the store boundary.
Keep deterministic opaque names, exact name/ARN checks, required range tags, deletion-state refusal, exact KMS identity, and payload bounds.
Keep `create=False` for an existing guest's management identity; missing credentials must not regenerate an inaccessible guest identity.
Preserve atomic create-race winner readback and the bounded post-create visibility wait.
Do not reuse GCP's container-first generation order for AWS's atomic value creation.

Rotation retains the existing operation-derived version token and `AWSPENDING` readback.
Guest mutation and proof precede `AWSCURRENT` promotion; retries reuse the staged value.
The previous management key remains usable until the new key is proven and current.
Guest host identity keys do not rotate.
Secret deletion and capacity release retain independent verified-resource-absence prerequisites in `realization/ec2/runtime.py`.
An unavailable observation or failed secret deletion cannot become successful cleanup.

## Cross-cutting layers and canonical owners

The flow remains authorized Engine admission, immutable operation input, provisioner domain operations, cloud adapters, then the existing provider store.
Results return through the existing inbox and Engine applier; no new process, store, public endpoint, or data flow is introduced.
The [architecture handbook](../technical/architecture.md#system-context-and-trust-boundaries) retains the system context and trust-boundary diagram.

| Layer | Canonical incumbent and required behavior |
| --- | --- |
| Application authority | Engine launch services and `shared.operation_authority` retain principal, credential ceiling, target, ownership, and generation checks before dispatch. Store access is workload IAM, not application authorization. This refactor grants no caller-controlled secret lookup. |
| Operation shapes and persistence | `db/operation_input.py`, `shared.operation_envelope`, and `shared.raes.operation_input` validate exact operation/request identity and closed input before effects. `db/appends.py`, `shared.operation_results`, and `shared.operation_result_payloads` retain versioned, bounded, secret-free results. No Django-table API, raw SDK response persistence, new DTO, or schema migration is needed. |
| Installation configuration | Repository-root `shifter/installation/schema.py`, backend settings, `contract/`, registry, renderers, and runtime inventories own shapes, sensitivity, destinations, and process roles. Consume existing bindings; do not parse installation YAML inside the provisioner or add undeclared environment configuration. |
| Job environment and admission | Platform `engine/ecs/_env.py`, `shared/cloud/sensitive_env.py`, and `shared/cloud/kubernetes/` own forwarding and Secret-backed values. `platform/charts/shifter/templates/validatingadmissionpolicy-provisioner-jobs.yaml` pins environment names, literal values, Secret references, workload identity, image, and command. Preserve those shapes; a naming suffix is not authority to transport credential material. |
| GCP IAM and secret identity | `platform/terraform/gcp/modules/portal/iam/main.tf` owns named static reads, parent create authority, dynamic lifecycle prefixes, and participant-only portal access. `scripts/check_tf_gcp_iam_resource_scope/` enforces that policy. Retain the canonical audience, project, name, and version shapes; no broader role or portal access is needed. |
| AWS IAM and ownership | `platform/terraform/modules/provisioner-iam/main.tf` and the existing EC2 secret checks own deployment namespace, allowed actions, KMS, tags, and exact ownership. Preserve those checks and the distinct `DEPLOYMENT_ENVIRONMENT` namespace; Django's `ENVIRONMENT` is not its substitute. |
| Database authentication | `db/core.py`, `cloud/*/db_auth.py`, and platform `shared/aws_database_duties.py` retain dedicated identities. GCP native mode requires loopback, normalized IAM login, no password, and no competing IAM-token mode. AWS IAM mode requires `verify-full` and its CA bundle. Keep password/local paths and authentication-token handling within their existing branches. |
| Host and credential transport | `shared/aws_session.py:bounded_aws_session`, native EC2 `_clients`, existing Google ADC, and `cloud/*/base.py` own client setup. Preserve native AWS region, proxy policy, timeouts, retries, credential-refresh bounds, and closing on failure. Preserve existing endpoint overrides where supported. Do not silently replace the native client with the generic factory's less constrained construction. |
| OS exposure and guest transport | `main.py`, `engine.launch_commands`, existing executors, and setup plans retain identifier-only argv and pinned management transport. Resolve values inside the process. No SDK CLI subprocess, shell interpolation, token in argv, extra environment payload, temporary credential file, or persistent credential cache is needed. Existing GDC Kubernetes Secret handling stays separate from provider-store ownership. |
| Exceptions and observability | Reuse `cloud.exceptions.CloudSecretsError`, existing `Ec2SecretError`, and `DynamicSecretPublicationPending` identities and classifications. Keep absence/conflict interpretation inside adapters before sanitization. `log_redact.safe_log_fingerprint` and `logging_config.ECSFormatter` own logs; emit authored messages, error classes/codes, and existing correlation fields. Never log payloads, SDK response bodies, raw locators, exception causes, or tracebacks containing provider data. |
| Result and HTTP errors | `realization/range/contract.py:_classify_failure`, `range_credentials/ops.py`, platform `shared/errors.py`, and `shared/api/errors.py` retain authored diagnostics and the standard envelope. Generic secret-read wrapping must not erase absence/conflict distinctions needed by lifecycle logic. No new exception hierarchy or public error schema is needed. |
| Build and quality ownership | Provisioner `Dockerfile`, `pyproject.toml`, frozen locks, root `ruff.toml`, `.github/quality-path-filters.yaml`, and `_quality.yml` remain owners. No Django runtime dependency or new SDK is required. ADR guard `cloud-factory-seam` requires matching AWS/GCP adapter module names, excluding `base.py` and `__init__.py`; extending existing `secrets.py` avoids accidental parity failures. |

## Extensibility, verification, and non-goals

The extension seam is explicit operation context and existing injectable clients, value factories, locations, and retry settings.
Keep injected SDK clients inside adapters; domain injection uses the existing operation ports.
An additional credential purpose should use the existing classified naming owner and domain binding, without editing a universal provider switch.
Persisted profile storage coordinates and AWS version tokens must remain explicit; do not substitute current environment values on recovery.
A later provider needs declared capabilities and real implementations, not speculative methods, AWS stage emulation, or a duplicate schema today.
Keep domain orchestration out of storage so another guest credential can reuse the same store operations.

Reuse existing cloud factory/protocol, provider resolver, dynamic-secret, guest-secret, VPN, GDC, EC2 rotation, and secret-failure redaction tests.
`test_worker_host_observation.py` also covers the direct static adapter caller.
Exercise denied access, existing empty containers, create races, publication retries, foreign ownership, missing management identity, and guest failure before promotion.
Check secrets and raw locators against captured logs, exception chains, results, and argv with synthetic markers.
Test resolver consumers outside pytest's implicit development default, including AWS TLS and GCP proxy refusal.
Import checks need fresh processes in both orders (`config` then `cloud`, and the reverse), without live credential discovery.

ADR-019 permits external-boundary mocks and existing explicit operation injection; do not grow the internal-patch baseline to accommodate moved imports.
Protocol `isinstance` tests check method presence, not lifecycle correctness or semantic provider parity.
Acceptance searches must include dynamic SDK imports and SDK-shaped client calls, not only named SDK imports or historical filenames.
Mutation checks should demonstrate rejection when absence handling, ownership refusal, or guest-before-promotion ordering is broken.

Use the existing provisioner Ruff, mypy, and test lanes; run the full ADR guard before declaring architecture work complete.
If platform imports, workflows, Terraform, or charts change, their existing stack-native checks also apply.
No such changes should be necessary merely to route these calls.

Non-goals are new providers, IAM expansion, credential rotation policy changes, secret-name migration, new encryption, persistence redesign, or a generic secret-management service.
Application authentication, HTTP routes, controllers, serializers, authorization policy, and public contracts keep their current owners and behavior.
Do not restore retired enrollment/key issuance, read private scenario material, or widen the worker's management-secret projection.
Do not weaken enforcement, change runtime configuration to satisfy a local import, or claim live-cloud qualification from unit tests.
