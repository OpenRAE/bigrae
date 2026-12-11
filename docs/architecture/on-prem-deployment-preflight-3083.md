# On-prem deployment architecture preflight (#3083)

## Status and scope

This explanation records constraints for the design in [issue #3083](https://github.com/OpenRAE/bigrae/issues/3083).
Source baseline: `57e0cf6c99a477160100f72dfcc373bb9b6a8d27`, reviewed on 2026-12-11.
It is a preflight, not the agreed deployment design, an installation guide, or an implementation plan.
It does not establish on-prem support or live qualification.
No infrastructure product, hosting service, or external data destination is selected here.

The issue requires user agreement, new ADRs, a complete high-level design, an implementation backlog, and resolution of contradictory guidance.
Those outcomes remain with the design work.
Air-gapped deployment is explicitly outside its scope.
Internet connectivity does not authorize public exposure, unrestricted guest egress, or transfer of customer data to a new service.

## Findings that determine the design

| Severity | Source | Risk and required design correction |
| --- | --- | --- |
| Blocking | `shifter/installation/registry.py`; both cloud factory packages | Only AWS and GCP bundles and adapters exist. Define an on-prem capability mapping before claiming that chart configuration provides runtime support. |
| Blocking | `shared/range_instantiation_policy.py`; ADR-030; GDC provisioner | Existing GDC VM Runtime is not an approved live-fire boundary. Specify containment outside the management plane and its qualification evidence. |
| Blocking | `config/_oidc_settings.py`, `config/oidc.py`, `config/session_credentials.py`, `config/service_identity.py` | OIDC settings and session rechecks assume Cognito; native service proofs select AWS or Google. Specify human and service authentication independently, including revocation and bootstrap. |
| Blocking | `entrypoint-lib.sh`; `engine/ecs/_env.py`; chart admission policy | Startup secret hydration treats non-GCP as AWS. Job admission separately pins provider-specific environment shapes. Cover hydration, forwarding, classification, and admission together. |
| Blocking if required | `shared/cloud/kubernetes/_profile.py`; provisioner Job admission | The runner supports private-registry credentials and read-only Secret mounts. Current provisioner admission rejects image-pull secrets and additional volumes. Resolve both sides for the selected registry and CA delivery. |
| High | `shared/cloud/types.py`; provisioner `cloud/types.py`; ADR-025 | Storage and queues have correctness obligations beyond basic upload and delivery. Specify conditional writes, bounded reads, durable delivery, retry, and cleanup semantics. |
| High | `config/_database_settings.py`; entrypoint; OpenFGA chart | A reachable PostgreSQL server does not establish runtime duties, policy activation, TLS trust, rotation, or restore correctness. Preserve those boundaries explicitly. |
| High | `scripts/bootstrap/*`; ADR-037/070/073 | Release delivery, deployment inputs, trust, locks, evidence, and teardown are separate from application hosting. Reuse existing owners rather than copy a deploy script. |

Paths beginning with `config`, `shared`, `engine`, or `cms` refer to `shifter/shifter_platform/` unless stated otherwise.
Provisioner paths refer to `shifter/engine/provisioner/`.

## Decisions that need agreement

The high-level design must name one initial supported deployment profile.
It must identify the customer-owned prerequisites and the resources that BigRAE installs and maintains.
Do not silently expand the first profile into support for every Kubernetes distribution, hypervisor, or enterprise identity provider.

| Decision | Required answer |
| --- | --- |
| Meaning of on-prem | Which control-plane, guest, storage, identity, and evidence services remain on customer premises? Which external dependencies are permitted? |
| Platform prerequisite | Existing customer Kubernetes or a product-installed cluster; supported versions, operating systems, architecture, CNI enforcement, storage, and admission capabilities. |
| Guest substrate | One concrete VM/network substrate, its containment boundary, capacity ownership, management API, image import, and lifecycle guarantees. |
| Human identity | Supported identity-provider protocol/profile; verified identity, MFA policy, account disablement, logout, session rechecks, and first administrator. |
| Service and controller identity | Trust issuer, audience, immutable subjects, credential lifetime, rotation, revocation, and explicit application admission. Include gateway authority. |
| Durable services | Selected PostgreSQL, Redis, object storage, transport, secret/config storage, and policy datastore; existing customer services versus installed services. |
| Operations | Availability and capacity target, backup/restore objectives, key custody, upgrade compatibility, recovery from partial updates, and support ownership. |
| Connectivity | Browser and operator routes, DNS, PKI, time synchronization, registry access, allowed external APIs, email, and optional integrations. |

Use the existing Kubernetes control-plane packaging as the reuse baseline.
Keep platform hosting separate from guest placement and identity-provider choice.
Requiring a service on premises differs from requiring that BigRAE install or operate that service.
A cloud-backed hybrid profile needs explicit agreement; it cannot silently satisfy a wholly on-prem requirement.

## Ownership and reuse boundaries

| Concern | Canonical incumbent | Design constraint |
| --- | --- | --- |
| Installation intent | `installation.schema`, `loader`, `contract`, `registry`, `settings_*`, `render`, `doctor` | One root installation contract, one closed backend settings model, and declared capabilities. The loader already rejects duplicate and merge YAML keys. |
| Generated configuration | `installation.runtime_inventory*`; `config/_env_manifest.py`; provider renderers | Runtime environment and chart values are derived artifacts. Extend existing inventories and role parity checks; do not make a second operator schema. |
| Published backend contract | `installation.publication`; `installation/published_contract/`; `installation/tests/test_publication.py` | Generate the published artifact from the existing contract. Preserve schema/runtime validation parity, compatibility checks, and registry conformance. Root schema version and bundle contract version remain separate. |
| Application provider services | `shared.cloud` factories and protocols | Reuse object storage, task runner, queue consumer/publisher, secrets, event bus, and capacity inventory ports. Declare only implemented capabilities. |
| Executor provider services | Provisioner `cloud` factories and protocols | Cover config store, database authentication, network inventory, storage, secrets, and events without importing Django. Keep process boundaries intact. |
| Job execution | `shared.cloud.kubernetes.KubernetesTaskRunner`, `KubernetesTaskProfile`, `standard_provisioner_hardening` | Reuse deterministic create-or-observe, ambiguous-submit recovery, interruption, Secret projection, and bounded output. No second Job launcher. |
| Domain authority | `management.services`, `workspaces.services`, `shared.credentials`, `shared.authorization` | Preserve Account, Principal, ResourceScope, credential ceiling, and pinned OpenFGA checks. Infrastructure administration grants no application role. |
| Desired and realized state | CMS services; Engine services, models, `_launch`, operation inputs/results | CMS owns intent; Engine owns generations and accepted results. A deployment adapter must not add its own lifecycle controller or database truth. |
| Scenario intent | `shared.schemas`, `shared.raes`, pinned RAES contracts, public adapter SDK | Reuse existing validated intent and closed operation contracts. No on-prem topology schema or private pack special cases. |
| Range lifecycle | ADR-039; `shared.range_instantiation_policy`, `shared.range_lifecycle_capability` | Backend bundle selects installation services; persisted range backend selects guest lifecycle. These are different selections. |
| Delivery and recovery | `shared.messages`; Engine outboxes/result inbox; `run_worker`; existing reconcilers | Preserve durable intents, generation fences, idempotency, ack-after-handler, bounded retry, and dead-letter behavior. Redis channels remain advisory. |
| Remote access | Engine access resolvers; Mission Control bootstrap/session services; Guacamole and guacd | Resolve credentials only after current authority and target/channel checks. Keep management access separate from participant access. |
| Install and release | `scripts/bootstrap/deploy.py`, `preflight.py`, input loaders, release gates, shared Helm chart | Extend existing deployment conventions. `aws_inputs.py` already reuses private-file helpers and `gcp_process.ProcessRunner`; their names do not require duplication. |
| Operations and evidence | `config.logging.ECSFormatter`, `shared.log_sanitize`, `shared.audit`, health checks, worker heartbeats | Reuse structured logs, audit attribution/integrity, coarse health responses, and bounded metrics. Select an approved operational destination explicitly. |

The `local` backend mentioned in old guidance is not registered.
Historical references to local-backend issue #1119 are stale: canonical #1119 is the closed DRF conventions issue.
Do not use that number as an on-prem dependency or infer production support from development Compose and LocalStack.

## Security and validation layers

Each row is a separate boundary that the intended deployment must satisfy.
A valid Helm render cannot establish compliance at another boundary.

| Layer and canonical source | Required treatment |
| --- | --- |
| Configuration ingress: `installation.loader`, `schema`, `BackendBundle.validate_settings`, `secret_reference_issues` | Preserve closed shapes, version/profile checks, duplicate-key rejection, and backend secret-reference grammar. Reject unsupported configuration before effects. Reuse sanitized `InstallationConfigError` and `ConfigIssue`. |
| Output classification: `installation.contract` | Keep `SECRET_VALUE` out of Helm values, ConfigMaps, Terraform variables, generated public files, and dry-run output. Secret references and secret values remain distinct. |
| Runtime selection: `config/_runtime_env.py`; provisioner `config/_crypto.py`; capability factories | Validate the projected bundle identity in every process. No AWS fallback, cloud impersonation through a false provider name, or production `DJANGO_DEBUG`/`TESTING` workaround. |
| Secret hydration and binding: portal `entrypoint.sh`, `entrypoint-lib.sh`; provider secret adapters | Define startup reads, failures, permissions, rotation, and consumer refresh. Extend the existing hydration boundary explicitly; its non-GCP AWS fallback is not safe for a new backend. |
| Environment projection: `engine/ecs/_env.py`; runtime inventories; `shared.cloud.sensitive_env` | Match renderer, forwarded keys, process role, Secret shape, and admission allowlists. `_URL`, `_FILE`, and other pointer suffixes win classification: never put credentials inside an apparently public URL. |
| Human authentication: `config/oidc.py`, `_oidc_settings.py`, `session_credentials.py`, `shared.verified_identity` | Preserve signature, issuer, audience/authorized-party, immutable subject, verified email, assurance limits, and fail-closed account rechecks. Endpoint suffixes, group mapping, logout, and Cognito directory calls need explicit compatibility treatment. |
| Service authentication: `config/service_identity.py`, `shared.service_proof`, `management.service_credentials` | Bind an explicitly supported verifier to the existing profile and admission services. A new non-AWS backend currently reaches Google verification. A Kubernetes service-account token is not automatically application authority. |
| Authorization and admission: `shared.authorization`; `config.identity_runtime`; ADR-066 | Pin the OpenFGA store/model, complete native activation, and bootstrap one verified administrator. Preserve SQL ancestry, credential ceilings, object scope, strict audit, and unavailable-policy denial. |
| HTTP and socket ingress: `shared.api`; existing session/socket checks | Reuse `ClosedSerializer`, bounded duplicate-aware JSON parsers, session CSRF, bearer rules, and continuing access checks where applicable. Infrastructure credentials must not become browser/API fields. |
| Kubernetes API: chart schema, service accounts, launcher RBAC, provisioner/plugin/acquisition admission policies | Preserve exact image, launcher identity, command/args, environment values and Secret references, mounts, sidecars, and resource limits. Admission expectations must come from deployment configuration, never the submitted Job. |
| Host and process execution: task hardening, provisioner CLI, `engine.launch_commands`, `gcp_process.ProcessRunner` | Keep structured argv and existing command grammar. Tokens, passwords, private keys, and configuration blobs must not enter argv, shell interpolation, image layers, process logs, or diagnostics. Use private temporary files and bounded workspaces. |
| Host and runtime isolation: standard Job profile; chart `_helpers.tpl`; cluster prerequisites | Retain non-root UID, read-only root, dropped capabilities, seccomp, bounded writable storage, and scoped identities. No host paths, privileged runtime shortcut, or shared cluster-admin kubeconfig. |
| Transport and PKI: database settings/entrypoint, `config/_redis.py`, `_channels.py`, OpenFGA, ingress and gateway | Specify verified server trust and rotation for SQL, Redis, policy, identity, and management APIs. Reuse Redis connection validation for Channels and the launch-admission cache. Keep separate database duties. Do not copy Cloud SQL's local proxy TLS exception onto a remote connection. |
| Reachability: chart NetworkPolicies, `content-egress`, range egress policy, provider network realization | Cover DNS, CNI behavior, load-balancer source identity, API/secret/storage/queue paths, and distinct management/access/guest networks. Private service paths need explicit rules; do not weaken the public CONNECT proxy's nonglobal-address rejection. |
| Results, errors, and logs: `shared.operation_*`, `shared.messages`, `shared.api.errors`, `shared.errors`, cloud exceptions, provisioner `log_redact` | Validate closed shapes and generation/owner binding. Map failures through existing classifications and error envelopes. Bound and sanitize diagnostics; suppress sensitive child-process streams. Never expose raw SDK, SQL, Terraform, token, or provider responses. |
| Supply chain: ADR-037, `gcp_provenance.py`, release scan/image readback | Verify the exact digest, source revision, signer repository/owner, provenance, and vulnerability policy before mutation. Preserve referrers through an approved mirror. Pinning a tag or checking a digest's format proves neither provenance nor runtime identity. |

The installation domain validator requires a hostname with multiple labels, not an IP address or short host name.
The chart's `provider.name: neutral` is a rendering option, not a registered runtime backend.
Its provisioner task-runner schema currently admits only AWS/GCP.
An on-prem profile must also satisfy startup scripts and admission, not merely extend one enum.

`KubernetesTaskProfile.image_pull_secrets` and `read_only_secret_mounts` are existing extension points, not proof of provisioner admission support.
Current admission requires exactly four `emptyDir` volumes, their exact mounts, and no image-pull secrets.
It also disables automatic service-account token mounting and pins the optional database proxy to Cloud SQL.

Define the selected workload identity, registry authentication, and CA delivery against those exact constraints.
An explicitly projected workload token also needs an approved shape if the selected identity mechanism requires one.
Keep allowed Secret names, keys, mount destinations, and audiences under deployment control; tenant or Job input cannot authorize them.
Job admission occurs before controller-created Pods receive identity-related mutations.
Include trusted admission webhooks and the resulting Pod credentials in the selected identity profile's verification.

Secret-backed environment variables protect Job literals, but remain visible to the receiving process and sufficiently privileged host operators.
The design must define node administration, process/debug access, Kubernetes Secret RBAC, encryption at rest, and backup custody.
Do not pass credentials through shell tracing, support archives, or process arguments, including when logs mask those arguments.
Reuse `gcp_inputs.private_workdir`, `write_private_file`, and the existing process runner for operator-side private inputs.
Run secret-bearing child commands with `capture=True` and `sensitive=True`.
Suppression of failure text does not sanitize a directly streamed child process.

Enterprise PKI trust must reach each actual TLS client, including Java Guacamole, Python clients, guest-image tooling, and container registry consumers.
Ingress TLS alone does not establish internal service authentication or authenticated pod-to-pod encryption.
Specify trusted proxy headers, secure cookies, CSRF origins, WebSocket upgrade behavior, and session timeouts at the selected edge.
Reuse the single-origin portal and existing browser CSP.
Do not add browser-loaded external assets to solve deployment configuration.

`config.logging.ECSFormatter` formats messages and exception traces; it does not redact their contents.
Sanitize values before logging through `shared.log_sanitize` or provisioner `log_redact`, and use authored public errors at the response boundary.
The application and standalone provisioner already have their own cloud exception modules.
Reuse each process's existing exceptions; do not merge their packages across the process boundary or add an on-prem exception family.

## Data flows and persistence obligations

The existing [identity and lifecycle contracts](../technical/shifter_platform/identity-lifecycle-contracts.md) remain the application data-flow authority.
The on-prem design must give the deployment-specific identities, destinations, and trust controls for these flows:

| Flow | Boundary and retained invariant |
| --- | --- |
| Operator to deployer to infrastructure | Private input bundle, exact release, preflight, purpose authority, deployment lock, saved state/plan, and redacted evidence. Operator install authority does not grant catalog authority. |
| Browser/client to identity and application | TLS, verified provider evidence, session/service credential, explicit Principal/Account binding, and current OpenFGA authorization. |
| Domain service to PostgreSQL to launcher | Atomic durable intent and audit; immutable operation, request, resource generation, and exact workload binding. No database lock across provider calls. |
| Provisioner to infrastructure and guests | Scoped management identity, validated realization intent, bounded host evidence, and secret references. Guest tokens carry no platform management authority. |
| Result to Engine to event consumers | Append-only result, expected identity/generation checks, authoritative SQL update, durable outbox, transport delivery, and idempotent projection. Task exit alone proves no resource postcondition. |
| Participant to remote-access gateway to guest | Current participant/resource/channel authority, approved target binding, bounded credentials, session rechecks, and revocation on ownership/state changes. |
| Content, uploads, trial archives, and evidence to storage | Scoped custody, byte bounds, digest/version binding, conditional operations, retention, and exact-key cleanup. Presigned URLs must be reachable by their intended clients. |

An S3-compatible API does not prove atomic conditional copy, version identity, or immutable upload behavior.
A replacement transport must cover subscriptions/fanout, acknowledgement, redelivery, poison messages, dead letters, and visibility/lease behavior used by existing workers.
Adapt provider delivery into the existing `message_id`, `body`, and `receipt_handle` record consumed by `run_worker`.
Preserve `shared.messages` payloads and shared envelope handling; historical SNS/SQS names do not justify another application event schema.
Do not substitute Redis channels for correctness-critical event delivery or treat a database-backed intent as already delivered.
Do not expand provisioner access to unrelated Django tables or introduce an adapter-owned repository.

The design must identify state that survives cluster replacement: application SQL, policy tuples/model bindings, object versions, secrets, signing/encryption keys, and infrastructure ownership/state.
Define encryption, backup custody, restore consistency, rotation, storage exhaustion behavior, and verification of restored resources before accepting writes.
Deleting Kubernetes resources must not silently destroy customer data or shared foundation services.
Partial destroy preserves recovery evidence and occupied capacity until absence is verified.

## Extensibility without another framework

Place backend-specific endpoints, CA references, storage identifiers, placement, image mappings, and supported capabilities in the selected bundle's closed settings and generated projections.
Declare required protocol semantics rather than assume that a service brand supplies them.
Keep concrete credentials outside that settings model.
Human identity and guest substrate selection must not be inferred from platform placement.

The next reasonable variation is a different customer endpoint, certificate authority, registry mirror, or second qualified guest substrate.
Endpoint/trust/placement parameters belong at existing configuration and adapter seams.
A second substrate uses the persisted range-backend registration and per-mix capability evidence.
It must not require a new scenario schema, public lifecycle enum, domain workflow branch, or edit to a canonical deployment template's embedded customer values.
These are extension points, not a requirement to build a multi-service dependency-injection framework or support multiple substrates now.

## Whole-repository policy and evidence

The eventual design touches installation, runtime settings and entrypoints, both provider adapter packages, domain service facades, persistence, release tooling, and Helm admission/network policy.
It also reaches guest images/host management, the browser/gateway edge, and operator procedures.
Include existing plugin/preparation/acquisition Jobs and optional model access, email, telemetry, and VPN in the supported-capability inventory.
Explicitly describe an unavailable optional capability; do not retain hidden AWS/Google fallback calls.
Existing `mcp/ops` commands are largely AWS-specific and do not establish an on-prem operations transport.

Reuse configuration/contract tests in `shifter/installation/tests`, runtime role parity tests, and `scripts/bootstrap/tests`.
Include publication drift and schema/runtime parity tests when a backend bundle is added.
Reuse task-runner tests, `tests/contracts/identity_authorization_surfaces.json`, session/service identity tests, and PostgreSQL concurrency/authority tests.
Rendered CEL tests do not replace the real API-server tests in `tests/platform/test_admission_policy_apiserver.py`.
Register the supported Kubernetes version/profile with that test surface; preserve valid-Job and tampered-Job cases.

The generic runner's private-registry unit test proves rendering only; it does not exercise provisioner admission.
Test any approved image-pull Secret, CA mount, or token projection against admission, including altered names, keys, paths, and audiences.
Real network, isolation, credential scope, restore, and four-operation lifecycle evidence is required before advertising the new profile.
Use ADR-039's conformance obligations; its text alone is not evidence that a complete shared suite already exists.

Keep `.ground-control.yaml`, `.gc/plan-rules.md`, `.importlinter`, ADR registry/exceptions, quality path ownership, and security scanners authoritative.
Architecture work requires `python3 scripts/adr_guard/adr_guard.py --all --level ci`.
Affected implementations also need their native import, workflow, Terraform, rendered Helm, kube-linter, kubeconform, Checkov, and admission checks.
Use the repository's existing quality lanes; do not bypass cloud-specific guards merely to make a new profile render.

ADR-005/011 govern provider seams and configuration; ADR-025 owns durable events.
ADR-030/039 govern guest containment and lifecycle; ADR-066 owns identity and authorization.
ADR-037/069/070/073 supply release integrity, repository trust, and operator-deployment conventions.
The new ADRs should extend their applicable contracts and supersede only specific conflicting clauses.
AWS/GCP decisions do not become obsolete because a third deployment target is added.

Reconcile the current handbook, interface reference, backend-bundle guidance, deployment guides, requirements, and maintained hidden guidance against the chosen design.
Current source takes precedence over stale path names and traceability descriptions.

Issue #3083 names no requirement UIDs; do not invent requirement scope or mark it delivered.
The eventual backlog uses one pull request per implementation issue and the On Prem milestone.
Ground Control owns issue creation and requirement sections; issue blockers use the GitHub blocking API.
This preflight does not create, move, or close issues, supersede ADRs, or claim user agreement.

## Non-goals and prohibited shortcuts

- No implementation, deployment, release publication, migration, or backlog mutation in this preflight.
- No air-gap mirror/synchronization framework, disconnected identity mode, or offline update mechanism.
- No silent selection of a hypervisor, cluster distribution, storage/queue product, identity service, or external hosting destination.
- No production Compose/LocalStack shortcut or arbitrary-command operator endpoint.
- No new public DTO/schema, exception hierarchy, lifecycle controller, authorization system, or event vocabulary for on-prem placement.
- No reuse of management Kubernetes namespaces as proof of live-fire containment, or pod recreation presented as lossless VM pause/resume.
- No disabling OpenFGA, native identity activation, admission, TLS verification, secret classification, provenance, or security checks for convenience.
- No private scenario content, identities, operational logs, or acceptance evidence in public guidance or review metadata.

The preflight is complete when these constraints are available to the design work.
Issue #3083 remains incomplete until its agreed design, ADRs, reconciled guidance, and verified backlog satisfy its acceptance criteria.
