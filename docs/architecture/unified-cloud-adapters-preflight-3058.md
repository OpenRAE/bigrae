# Unified cloud adapters: architecture preflight (#3058)

Status: design guidance before implementation. Date: 2026-12-12.
Diataxis purpose: explanation for contributors.
Evidence baseline: `0a7677fde`; paths below are repository-relative unless qualified.

[Issue #3058](https://github.com/OpenRAE/bigrae/issues/3058) consolidates event publishing, secrets, and object storage across the portal and provisioner.
This document defines boundaries and invariants, not an implementation sequence.
ADR-001-R7, ADR-005, ADR-019, ADR-032, ADR-037, and ADR-043 govern the change.

## Decisions and ownership

Use `shifter/shifter_platform/shared/contracts/cloud/` for the canonical adapters, service protocols, cloud exceptions, and their required provider helpers.
This extends the existing [Django-free package](django-free-contracts-design-2869.md), which already contains executable policy and runtime helpers.
Do not introduce a distribution, plugin system, universal cloud client, or second contract package.
Both parent initializers remain inert.
Shared code must not import either caller's configuration, facades, domain code, or Django, including through annotations and package initializers.

Retain `shared.cloud` and provisioner `cloud` as caller composition boundaries.
They resolve configuration, check installed capabilities, and construct the same canonical adapter classes with explicit arguments.
Compatibility modules may re-export canonical objects; they must not implement provider operations or define replacement exception classes.
Historical imports and `except` clauses must retain object identity.
Keep SDK imports lazy where they are lazy today; importing a factory must not discover credentials or contact metadata endpoints.

Keep provisioner `config_store`, `db_auth`, and `network`, their protocols, and caller-specific orchestration in the provisioner.
Current factory consumers are `range_terraform/ami.py`, `db/core.py`, and `components/network/_db.py` respectively.
The portal has no consumers of these provisioner ports.
Similar direct SDK use elsewhere is not evidence that these exact ports satisfy portal needs.
Shared exception ancestry must still work for retained provisioner errors.
Do not expand this issue into #2871's complete SDK confinement work.

The local tree contains the #2869 extraction and #2872 lifecycle changes, although #2869 remains open in GitHub at this assessment.
Treat those source contracts as prerequisites; an issue label alone does not establish integration or release status.
The earlier [#2872 boundary](provisioner-secret-boundary-2872.md) keeps domain naming and orchestration outside adapters.
Its prohibition on depending on platform cloud implementations permits dependency on the new Django-free canonical implementation.

```mermaid
flowchart LR
  P[Portal domain service] --> PF[shared.cloud composition]
  W[Provisioner domain operation] --> WF[cloud composition]
  PF --> C[shared.contracts.cloud adapters and protocols]
  WF --> C
  WF --> L[Provisioner-only config, database auth, network ports]
  C --> S[Provider SDK and workload identity]
  S --> D[(Existing cloud services)]
```

The arrows show calls and dependency direction.
Authorization precedes adapter calls; provider IAM remains an independent enforcement boundary.

## Contract reconciliation

| Concern | Canonical incumbent and required behavior |
| --- | --- |
| Event publishing | Both `cloud/*/event_bus.py` implementations have the same `publish` signature. Preserve SNS string attributes, Pub/Sub UTF-8 bytes, qualified topic handling, and the 30-second publish-result wait. Publishing confirms transport completion, not lifecycle success. |
| Object storage | Build on platform `shared/cloud/*/storage.py` for uploads, conditional copies, headers, bounded downloads, metadata, signing, and tags. Incorporate provisioner `upload_new_object` and keyword-only `object_version` signing. Keep one protocol with this supported method set, rather than a second worker protocol or methods that raise placeholders. |
| Storage identity | Retain `content_length`, `etag`, GCS `generation`, and S3 `version_id` where returned. ETag is not an immutable version selector. Pass explicit S3 VersionId or GCS generation through signing unchanged in meaning. Preserve file-path and caller-owned binary-sink downloads; do not close caller-owned sinks. |
| Secret operations | Build on provisioner `cloud/*/secrets.py` lifecycle operations and the platform's bounded read configuration. Keep one generic `SecretsStore` protocol with provider-specific contexts. Preserve `OwnedSecretContext`, `SecretLocations`, and `SecretRetrySettings`; do not replace them with a universal untyped mapping. |
| Secret lifecycle | AWS ownership checks retain exact name, ARN, tags, KMS key, and deletion state. Preserve create races, bounded visibility waits, version tokens, and guest-before-promotion ordering. GCP retains exact migration locations, empty-container waits, concurrent winners, and bounded publication retries. Permission failures are never absence. |
| Exceptions | Move the shared cloud base and overlapping service errors to one definition. Preserve `CloudError.code`, `ObjectPreconditionError` ancestry, and provider/capability attributes. Retain `Ec2SecretError` and `DynamicSecretPublicationPending` identities and classifications. Domain lifecycle handling must distinguish absence, ownership refusal, conflict, and pending publication before sanitization. |

The platform `ObjectStorage` protocol promises destination absence for conditional copies.
The AWS implementation explicitly provides only a source ETag precondition and relies on a fresh server-controlled destination key.
Do not claim stronger AWS guarantees during consolidation or reuse this copy as atomic create-if-absent.
`upload_new_object` is the existing create-only operation; preserve its provider preconditions.
GCP copy also checks destination generation zero.
Correct the shared protocol's description to state the actual provider guarantee and caller obligation.

Unify missing-object behavior deliberately: platform S3 recognizes several 404 forms, while the provisioner recognizes only the `404` code.
Platform GCS deletion treats absence as success; provisioner GCS deletion currently wraps it as failure.
Preserve idempotent deletion and fail closed on denied access or transport failure; test affected caller outcomes explicitly.
Do not silently erase immutable-version signing, stream support, or stricter safeguards by selecting whichever implementation is shorter.

## Cross-cutting layers

| Layer the design passes through | Existing owner and how the design satisfies it |
| --- | --- |
| Authentication and tenant authorization | Portal service admission, including `engine/services/_launch/`, remains authoritative. Adapters accept already-scoped operations; they must not become authorization services. Shared mutable methods do not grant the portal new IAM rights. Keep CMS custody and credential-domain ownership checks before provider effects. |
| Backend and capability validation | `config/_runtime_env.py`, provisioner `cloud/provider.py`, `installation.registry`, and `installation.contract.BackendCapability` remain owners. Both facades retain `_require_capability`. A missing deployed backend, unknown backend, or absent capability fails closed. Never add an AWS fallback inside adapters. |
| Configuration and environment shapes | Portal `config/_cloud.py` and `config/settings.py`, provisioner composition, installation settings models, `runtime_inventory_aws.py`, and `runtime_inventory_gcp.py` own resolution and role projections. Pass resolved values; preserve each caller's alias precedence and defaults. Use existing closed installation models and sanitized `ConfigIssue` conversion if a public setting changes. No new settings schema or adapter environment parser is needed. |
| Transport configuration | Parameterize region, project, endpoint, expected bucket owner, and service-specific timeout/retry inputs at construction. Preserve portal `secrets_client_config` and `secrets_request_timeout` bounds through Django-free helpers with explicit values. Preserve provisioner `AWSSecretsStore.open` client ownership and explicit session/config. `shared.contracts.aws_session.bounded_aws_session` already bounds credential-chain HTTP where used. Do not apply a secret-read deadline to large storage transfers or long-poll queues. |
| Secret and identity boundary | Preserve workload identity and ADC, IAM signing via `signBlob`, exact secret versions, and scoped session injection. GCP secret project locations may differ from the storage or management project. Never substitute ambient current configuration for persisted operation locations. Keep secret payloads, access tokens, and signed URLs out of constructor representations and diagnostics. |
| Job environment and admission | `shared/cloud/sensitive_env.py:split_env`, Kubernetes `_job_manifest.py`, installation forwarded-key inventories, runtime renderers, and `validatingadmissionpolicy-provisioner-jobs.yaml` remain owners. Reuse existing bindings; constructor parameters do not imply new environment variables. Any necessary binding change must satisfy every role projection and admission allowlist, with sensitive values in Secret references. Do not put hydrated values into ConfigMaps. |
| OS and process exposure | Use in-process SDK calls. Keep operation identifiers in task argv and existing scoped Secret mounts. Do not add a CLI subprocess, shell string, credential file, token argument, or signed-URL argument to connect the packages. Provisioner code remains root-owned and runs as UID/GID 10001 with existing workspace mounts. |
| Input and wire validation | `shared/contracts/operation_envelope.py`, RAES operation-input contracts, and provider realization parsers retain shape, digest, generation, authority, and resource validation. Shared adapter configuration is process configuration, not a new operation DTO. Do not serialize SDK clients, credentials, or lifecycle contexts into wire envelopes. |
| Storage safety | Existing adapters enforce conditional reads/copies, create-only uploads, positive byte bounds, and provider ownership parameters where currently applied. Preserve signed content-length behavior and server-side finalization checks. Keep bucket/key selection and destination trust in owning services. Source bodies close on every exit; failed or partial downloads must never count as completed artifacts. |
| Persistence and workflow | Engine operation input/result persistence, `RangeEventOutbox`, `drain_range_event_outbox`, CMS custody, and provisioner credential domains retain state transitions and recovery. No database or naming migration is needed. Do not add publish retries inside adapters that duplicate the durable outbox retry/DLQ policy. SDK transport retries and secret publication waits have separate existing purposes. |
| Errors and observability | Use `shared.contracts.log_sanitize`, existing process ECS formatters, and request/operation/range correlation. Fingerprint confidential locators; `safe_log_value` prevents injection but does not redact secrets. Keep payloads, raw SDK response text, credential-refresh proof, and exception chains out of shared-boundary diagnostics. Preserve machine classifications with authored messages. |
| Durable and public errors | Provisioner `realization/range/contract.py:_classify_failure`, portal `shared/errors.py`, and `shared/api/errors.py` retain their envelopes and authored public diagnostics. Outbox `last_error` persists `str(CloudEventBusError)`; sanitizing only HTTP responses leaves a durable leak. Shared event/storage failures must not copy provider payloads into messages or tracebacks. |

Current event and storage adapters include raw provider messages and `logger.exception` paths.
These are migration hazards, not approved redaction patterns to copy into the new boundary.
Secret read paths also differ: platform AWS handles malformed response decoding, while the provisioner wraps fewer failure types.
Keep malformed payloads value-free, and preserve provider classification inside lifecycle helpers where their callers require it.
Do not wrap every GCP lifecycle exception as a generic read error.

S3 ownership guards are optional today, and not every operation applies them.
The provisioner storage comment claims a deployed owner binding, but the inspected installation inventories and Terraform contain no such key.
Do not claim deployment-wide owner enforcement or silently invent a binding to match the comment.
Preserve existing behavior and make any necessary security change explicit and testable.
AWS endpoint overrides are trusted deployment configuration; never derive them from request or pack data.

## Extensibility and whole-repository enforcement

Explicit constructor inputs and existing injectable SDK clients are the extension seam.
They permit another region, project, endpoint, timeout, or signing identity without editing the canonical adapter.
Direct constructors in provisioner GDC and guest-secret code must receive the same resolved context as factory consumers.
Extend the existing injected GCP client protocol for timeout arguments; do not introduce a second client schema.

Do not add a global client cache: it can retain one caller's credentials or configuration for another scope.
Keep client ownership explicit so injected clients are not unexpectedly closed and adapter-owned clients cannot leak on failure.
Preserve AWS virtual-hosted S3 addressing and SigV4 where required by existing callers.
Keep lazy optional Google imports so an AWS-only factory import requires no Google SDK.

The installation registry remains the future-provider seam; this issue adds no provider or speculative capability.

The provisioner Dockerfile already copies `shared/contracts/**`; copying all of `shared` would undo #2869.
The preparation image, GCP deployer, and installation wheel copy selected contract subsets.
Keep initializers inert so those consumers do not acquire cloud SDK imports or dependencies.
Keep the root Ruff configuration, package manifests, frozen locks, and hash-pinned image requirements as dependency owners.
No additional runtime dependency is justified by consolidation alone.

Repository-root `.importlinter` already forbids direct and indirect Django/DRF imports from `shared.contracts`.
Keep that contract and `scripts/check_layer_imports/layer_imports.yaml` dependency directions intact.
The ADR guard's `cloud-factory-seam` currently scans only `shared/cloud` and provisioner `cloud`.
When implementations move, its canonical roots and parity tests must cover the new package without dropping coverage of retained adapters.
Matching filenames does not prove semantic parity.
Do not create dummy services merely to satisfy the filename check.

`.github/quality-path-filters.yaml` already routes all contract changes to platform and provisioner quality lanes.
`deploy.yml` also includes the contract tree for affected images.
Confirm these routes and coverage attribution remain effective after test relocation; do not suppress either consumer's checks.
Guardrail changes require matching ADR registry or enforcement documentation updates.
This preflight adds no exception and changes no executable enforcement.

## Verification obligations and non-goals

Consolidate provider behavior tests once, using existing SDK-boundary mocks and synthetic inputs.
Use the existing provisioner `tests/cloud/` suite for canonical adapter behavior, including distinct platform adapter regressions.
Keep separate portal composition, provisioner composition, and domain workflow tests: they verify different responsibilities.
Platform test configuration loads Django; it cannot establish that the worker imports without Django.
The two applications also use the top-level module name `config`; keep their composition tests in separate processes.

Do not copy whole suites, remove distinct regressions, or increase ADR-019 internal-patch allowances to accommodate moved imports.
Runtime protocol checks establish method presence only; signatures, return shapes, and failure semantics need behavioral checks.

Retain both storage suites' conditional/header/stream/size/signing tests, portal timeout tests, and provisioner secret-lifecycle tests.
Retain dynamic-secret, EC2 rotation, guest-before-promotion, VPN, redaction, and factory capability tests.
Exercise fresh imports without Django or credentials, both config/cloud import orders, and optional-SDK absence in the actual worker layout.
Use distinct configuration instances to detect cross-scope reuse.
Test synthetic secret markers against logs, exception chains, durable outbox errors, result envelopes, and argv.
Targeted mutation checks should prove rejection of lost preconditions, ownership checks, version pins, and capability gates.

Architecture completion requires `python3 scripts/adr_guard/adr_guard.py --all --level ci` and the existing stack-native checks for changed subsystems.
Implementation also requires platform and provisioner tests, Ruff, Import Linter, and applicable provisioner mypy checks.
Unit tests do not establish live-cloud qualification or image correctness.

Non-goals are new providers, IAM expansion, a universal secret lifecycle, persistence redesign, changed credential names, authentication changes, or queue/task-runner consolidation.
Do not move private scenario material, branch on scenario identity, install executable adapters, or widen management-secret projections.
Do not add a new workflow engine, error envelope, logging service, configuration framework, storage identity schema, or duplicate validator.
