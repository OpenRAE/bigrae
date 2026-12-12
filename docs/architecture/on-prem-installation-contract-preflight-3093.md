# Dedicated installation contract preflight (#3093)

This explanation records architecture constraints for [issue #3093](https://github.com/OpenRAE/bigrae/issues/3093), delivery P01.
Source baseline: `52ccfc87a737878316f22e0a85cf5fe66b8c9669`, inspected on 2026-12-11.
It supplements [ADR-075](../adr/075-dedicated-on-premises-deployment.md) and the [accepted design](on-prem-deployment-design-3083.md).
It neither changes that decision nor establishes deployment support.
The [delivery boundaries](on-prem-deployment-delivery-3083.md) remain authoritative.

## Contract recognition and runtime authority

Use the existing `installation.registry.BACKEND_BUNDLES` entry point for `onprem`, with only the `dedicated` profile.
Use `BackendMaturity.EXPERIMENTAL` and an empty `BackendBundle.capabilities` set for P01.
Do not copy `AWS_AND_GCP_CAPABILITIES` from `_bundle_common.py`.
An accepted target architecture is not evidence that an adapter exists.
Describe target capabilities in the design; do not publish them as executable capability claims.

Registry membership permits installation parsing and affects both runtime provider resolvers.
`config._runtime_env.resolve_cloud_provider` and provisioner `config._crypto.resolve_cloud_provider` validate identity against `KNOWN_BACKENDS`.
Neither resolver proves adapter availability, and maturity is not an admission gate.
Both cloud factory packages already enforce `BackendCapability` through `_require_capability`.
P01 must preserve their `CloudProviderNotImplementedError` behavior without constructing cloud clients or submitting work.

Capability gates do not cover every startup path.
Service proof selection currently treats non-AWS as Google; secret hydration treats non-GCP as AWS.
Browser CSP and capacity-metrics selection separately reject unknown providers.
Keep on-prem runtime admission closed; do not make these paths accept the new identity through a fallback.

Leave deploy and teardown entrypoints unset until their implementations exist.
Declare only existing files, executable local checks, and tools that those checks actually use.
`CommandSpec` requires structured, repository-relative argv and a declared executable in `required_tools`.
Do not publish proposed Ansible commands, cloud checks, or successful health probes as implemented behavior.
Local validation and doctor success establish contract validity only.

The generic `render-runtime` provider literal also proves no runtime capability.
Keep the AWS/GCP deployment-input loaders restricted to their existing backends.
P18 alone opens the qualified support profile.

Installation backend, deployment profile, authentication provider, range substrate, and RAES apparatus capabilities are separate concepts.
Keep `onprem`, `dedicated`, Keycloak, and Proxmox in their respective boundaries.
Do not add `dedicated` to `BackendCapability`, overload `AUTH_PROVIDER`, or widen the RAES manifest for this issue.
The persisted range backend remains the lifecycle adapter authority under ADR-039.

## Settings, inventory, and version ownership

Build on `schema.RootConfig`, `loader.load_root_config`, and `BackendBundle.settings_model`.
The canonical authoring filename is `bigrae.yaml`; the loader retains the checked `shifter.yaml` compatibility path.
Do not use `.shifter.yaml`, which has a different operations-policy purpose.
Use one backend-owned Pydantic settings model, with `extra="forbid"` on every nested record.
Prefer schema-expressible types, patterns, bounds, and literals over custom string parsers.
Reject booleans as capacity numbers and avoid coercions that change a supplied identity or security setting.

The settings represent operator intent: host identities, disk serials, networks, virtual IPs, trust references, and bounded capacity.
Keep observed resources, generated credentials, provider API payloads, and deployment journals outside that intent.
Derive any later Ansible inventory from the validated settings; do not create a second independently editable inventory schema.
Use a synthetic root example that passes the same loader as other backends.
Label its addresses, fingerprints, disk serials, and artifact identities as synthetic.

The local contract must enforce the selected footprint and reject inconsistent assignments:

- Exactly three platform hosts, at least one separate range host, and a separate backup host.
- Unique inventory identities and management endpoints; no host assigned to incompatible physical roles.
- Explicit boot/data disk ownership, nonempty serials, and no reuse of one disk for incompatible duties on the same host.
- IPv4 addresses and networks, valid pool bounds, and no forbidden overlap between the design's separated network segments.
- Virtual IP membership, reserved-address exclusion, and positive capacity limits with explicit units.
- Explicit host-key and CA trust references; no permissive host-key or TLS verification switches.

Use standard `ipaddress` types and operations where applicable.
Keep the existing root hostname validator; it does not require public DNS publication.
Schema validity cannot prove physical separation, free disks, reachable hosts, effective firewall rules, or available capacity.
Later host readback must verify those facts before destructive operations or admission.
Inventory identifiers and a deployment label alone cannot authorize disk erasure or establish installation ownership.
Preserve the accepted deployment-identity, host-fingerprint, lock, and journal-generation boundaries for P16.

`range_egress`, `warm_pool`, and `mission_control_leases` already have cross-backend owners in `installation.loader`.
Do not redeclare their schemas inside the on-prem settings model.
Their parsing defaults do not assert that on-prem implements warm activation, a Mission Control feature, or an egress renderer.
Unsupported execution remains closed through its existing owning gate.

The version manifest is release-owned data, separate from customer host inventory and installation secrets.
Use a closed, versioned dedicated manifest beside the existing installation release contract.
Reuse `gcp_release.py` conventions for source revision, exact artifact identity, canonical serialization, and `InstallationConfigError`.
Do not subclass its GCP-specific schema or require its GCP-only image roles.
Do not build a generic release framework or another deployment orchestrator.

Cover the accepted stack's OS media, Proxmox packages, cluster components, service operators/charts, and runtime images.
Require exact versions and applicable digests or checksums; reject mutable tags, image families, version ranges, and `latest`.
Retain artifact origin and architecture so a valid checksum cannot select the wrong installation medium.
Respect native package version syntax; Debian package versions are not necessarily semantic versions.
Synthetic pins prove schema behavior, not artifact availability, provenance, compatibility, or support.
P01 must not invent a qualified version combination.

The extension parameters are the selected bundle/profile, inventory host collection, and release component pins.
Another range host changes inventory data; an exact version update changes manifest data.
Neither change should require a second registry, parser, or provider branch in a domain service.
An approved mirror changes transport, not retained artifact identity or signer trust.
Reuse ADR-069 repository identity and configured release trust rather than hardcoding a repository or registry owner.

## Cross-cutting gates

The [root bundle design](root-configured-backend-bundles.md#runtime-validation-and-security-gates) defines the common derivation path.
The following inventory distinguishes P01 obligations from gates that later runtime bindings must satisfy.
Paths beginning with `config`, `shared`, or `engine` below refer to `shifter/shifter_platform` unless marked as provisioner paths.

| Layer and canonical incumbent | Required treatment |
| --- | --- |
| YAML and root validation: `installation.loader`, `schema`, default-filename resolver | Reuse duplicate/merge rejection, root/backend/profile checks, normalization, and conflict detection. No second YAML reader for embedded installation settings. |
| Settings and secret-reference validation: `BackendBundle.validate_settings`, `secret_reference_issues`, `RequiredSecret` | Keep all nested shapes closed. Declare a narrow reference grammar and reject credential-bearing URLs, raw keys, and payload fields. `prompt` remains the existing deferred-reference sentinel, not a resolver. P01 resolves no OpenBao credential. |
| Publication: `installation.publication`, `_schema_compat`, `published_contract/` | Generate the current artifact from models and registry. Preserve frozen v1/v2 snapshots. Use the existing compatibility gate and migration mechanism for breaking changes. |
| Schema parity: `settings_model.model_json_schema`, publication tests | Use the same adverse fixtures against Python validation and published JSON Schema. Enable format checking for address formats. Custom validators do not automatically appear in JSON Schema; encode necessary schema constraints explicitly and document checks that require canonical semantic validation. |
| Classification: `GeneratedOutput`, `OutputSensitivity`, `OutputDestination`, `ProcessRole` | Classify every actual output by owner, destination, sensitivity, and role. Secret values cannot enter Helm values, ConfigMaps, Terraform variables, generated public files, or diagnostics. A reference classification does not authorize public disclosure of infrastructure details. |
| Environment and startup: `installation.runtime_inventory`, `config/env-manifest.json`, `config._runtime_env`, provisioner `config._crypto` | Publish no invented runtime projection in P01. Later bindings need exact role-specific inventories and fail-closed startup. Do not mount the root config into application processes. |
| Authentication and authorization: `config._oidc_settings`, `oidc`, `session_credentials`, `service_identity`, `shared.authorization` | P01 grants no human, workload, or operator authority. Later Keycloak bindings must preserve issuer/subject/audience validation, MFA, session rechecks, Principal, ResourceScope, credential ceilings, and OpenFGA denial on unavailability. |
| Secret hydration and transport: `entrypoint-lib.sh`, `config._database_settings`, Redis/Channels validation | Non-GCP hydration currently follows AWS behavior. Do not send on-prem into that path. Future OpenBao/TLS bindings must be implemented together; remote SQL must not reuse Cloud SQL's local proxy exception. |
| Job construction and admission: `engine.ecs`, `shared.cloud.sensitive_env`, `shared.cloud.kubernetes`, chart admission policies | Preserve Secret-backed sensitive values, pinned commands/images, exact forwarding allowlists, RBAC, and restricted workloads. The chart task-runner schema currently admits only AWS/GCP. `provider.name: neutral` is not runtime support. |
| OS and subprocesses: `CommandSpec`, doctor execution seams, `scripts/bootstrap/gcp_process.ProcessRunner`, `gcp_inputs` private-file helpers | No shell interpolation, root-config blobs, secret values, or secret references in argv. Later commands use explicit environments or private input files. Suppress sensitive child streams; redacted logging does not hide argv from the OS. |
| Diagnostics and errors: `ConfigIssue`, `InstallationConfigError`, contract sanitizers, cloud exceptions, `shared.api.errors`, `shared.errors` | Preserve installation versus runtime error boundaries. Do not expose rejected values, raw Pydantic errors, chained tracebacks, parser excerpts, secret references, or provider responses. Public envelopes retain fixed/sanitized messages. |
| Logging: `shared.log_sanitize`, `config._posture`, provisioner `log_redact` | Log only bounded safe facts. Do not dump settings, inventory, environment mappings, credential locations, or private host details. Avoid importing Django logging into the standalone installation package. |
| Lifecycle and persistence: `shared.range_instantiation_policy`, `shared.range_lifecycle_capability`, Engine launch/inbox/outbox services | Keep Proxmox unavailable in P01. No new database model, operation DTO, controller, result envelope, queue workflow, or installation-state service. Preserve generation fences and retained reservations after uncertain cleanup. |
| Release and host qualification: release provenance/scan paths, accepted P02–P18 boundaries | Shape-valid pins cannot authorize downloads, installation, privileged components, or live support. Preserve signer verification, scoped system policies, host readback, and measured qualification. |

Sanitization must cover error locations and custom-validator messages, not only Pydantic's rejected `input` field.
Untrusted mapping keys can also carry sensitive text.
Exercise malformed nested inventory, invalid references, custom validation, YAML/JSON parse failures, and CLI text/JSON diagnostics with synthetic sentinels.
Do not assume the current GCP release error converter sanitizes new on-prem custom validators.
Published schema defaults, examples, and descriptions must also contain only synthetic, non-secret material.

Doctor's current health probe rejects private/non-global DNS answers and redirects.
Private on-prem services therefore cannot reuse that probe by weakening its SSRF checks.
P01 needs no network probe; a later private-management probe belongs in the existing injectable probe boundary with explicit target authority.
Do not turn inventory parsing into DNS resolution, host access, secret fetching, or artifact downloads.

## Verification and delivery limits

Relevant incumbents are installation tests for registry, schema, loader, examples, contract, publication, doctor, errors, and runtime inventory.
Preserve AWS/GCP expectations while distinguishing a contract-only entry from executable bundles in registry tests.
Assert unsupported capability denial in both factory consumers without constructing provider clients.
Use mutation checks for new validation and denial behavior; a mirrored assertion over constants is insufficient.
Test semantic invariants separately from schema generation and snapshot drift.

The installation package is consumed by both application and provisioner images.
Keep its Python 3.12 compatibility, package data, and wheel contents correct; source-tree tests alone do not prove packaged availability.
Preserve `.github/quality-path-filters.yaml` routing to installation lint, SAST, tests, and affected image consumers.
Use the native checks in `docs/dev/testing.md`, contract publication check, runtime inventory check, and repository ADR guard.
Changes to runtime imports, chart manifests, workflows, or Terraform additionally require their existing stack-native checks.
Keep documentation and support tables explicit about contract recognition versus qualified deployment support.

No infrastructure provisioning, new external service, host mutation, secret resolver, runtime adapter, or live acceptance claim belongs to P01.
Customer infrastructure integration, air-gapped deployment, new identity workflows, foundation-policy exceptions, and backup orchestration remain outside this issue.
No private pack content, identifiers, repositories, credentials, or operational evidence may enter the fixtures or delivery metadata.
