# Cloud SDK confinement: architecture preflight (#2871)

Status: guidance before implementation. Date: 2026-12-13.
Diataxis purpose: explanation for contributors.
Evidence baseline: `15caa5e7d`. Paths below are relative to `shifter/shifter_platform/` unless identified as repository-root paths.

[Issue #2871](https://github.com/OpenRAE/bigrae/issues/2871) confines application cloud SDK use to adapters without changing behavior.
ADR-001, ADR-005, ADR-009, ADR-011, ADR-019, and ADR-071 govern this boundary.
PLAT-2005 requires validated backend selection; PLAT-2006 requires preservation of existing security controls.
This document states ownership and invariants, not an implementation sequence.

## Ownership

Build on `shared.cloud` and the canonical Django-free `shared.contracts.cloud` adapters established by [#3058](unified-cloud-adapters-preflight-3058.md).
The issue's older `shared/cloud` path does not justify moving these implementations back or creating another adapter family.
`shared.cloud` owns portal composition and portal-specific provider integration.
Portable implementations, protocols, exceptions, and provider helpers belong in `shared.contracts.cloud` when standalone consumers need them.
Both `shared/__init__.py` and `shared/contracts/__init__.py` remain inert.
The `shared-contracts-django-free` import contract also applies to annotations, helper dependencies, and parent initializers.

Move provider mechanics, not application policy, into adapters.
Adapters accept resolved scope and configuration; they do not import `config`, domain services, ORM models, or authorization facades.
Keep existing public service boundaries, return contracts, exception identity, transaction boundaries, and retry ownership.
Compatibility re-exports bind the same objects rather than defining replacements.

Use the existing storage, secrets, queue, event, task, and capacity-observation ports wherever their semantics fit.
Where no port fits, extract the smallest provider operation behind the cloud boundary.
An AWS-only integration can remain explicitly AWS-only, as `shared.cloud.eks_node_pool_labeler` already demonstrates.
Do not invent a universal cloud client, service registry, provider base class, or generic request dictionary to satisfy the import rule.
Raw SDK clients, response objects, exception classes, and SDK configuration objects must not become application-facing replacement ports.
Provider library objects needed by a third-party backend stay inside that integration.

```mermaid
flowchart LR
  Request[Authenticated request or existing worker] --> Owner[Existing policy and workflow owner]
  Owner --> Composition[shared.cloud composition and narrow integrations]
  Composition --> Portable[shared.contracts.cloud portable adapters]
  Composition --> SDK[Provider SDK and workload identity]
  Portable --> SDK
  SDK --> Destination[(Existing configured cloud destination)]
```

The arrows show calls and dependency direction.
Provider proof verification can precede request admission, but SQL binding and application authorization remain outside the cloud adapter.
There is no new runtime process, destination, database, or trust grant.

## Current inventory and incumbents

The current Import Linter graph identifies 19 application modules outside these two adapter roots.
This includes local imports and annotations, and includes Firebase Admin as a Google identity SDK.
The issue's count of 17 is not an acceptance allowlist.

| Current modules | Canonical incumbent and boundary |
| --- | --- |
| `ctf/s3.py`, `shared/s3.py` | `shared.cloud.get_object_storage`, `shared.contracts.cloud.types.ObjectStorage`, and the canonical AWS/GCP storage adapters already cover streaming upload, delete, and signing. Keep filename sanitation, content inspection, size/count limits, hashing, event authorization, and row locks with CTF. |
| `shared/management/commands/audit_archive.py` | Reuse the canonical storage implementation where its semantics fit. Preserve deterministic JSONL/gzip serialization, checksum verification, destination resolution, batching, dry-run, and permanent hot-ledger retention in the command. Its exact conditional archive write needs narrower adapter support than generic upload currently provides. |
| `shared/feature_artifacts/job.py` | `ArtifactStore.put`, `AcquisitionResult`, and the existing acquisition/independent-readback workflow remain the owners. Reuse canonical storage operations only when their request and IAM requirements match the isolated writer. The Job must remain Django-free. |
| `config/capacity_metrics.py`, `config/capacity_metrics_gcp.py`, `shared/warm_pool/metrics.py`, `ctf/services/communication/metrics.py` | Reuse their common `put_metric_data` publisher shape for provider transport. Keep collectors, closed dimensions, emission cadence, fail-soft handling, and business counters with their current owners. `CapacityInventory.observe` is a read/admission port, not a metrics publication port. |
| `shared/email.py`, `shared/email_classification.py`, `shared/email_deadline.py` | `shared.email.attempt_email`, `EmailAttempt`, `EmailOutcome`, `REASONS`, `Deadline`, and `deadline_session` remain canonical. Isolate SES configuration, signed-request adaptation, and SDK exception inspection behind the cloud boundary. Keep Django mail, SMTP, Anymail, and the communication ledger intact. |
| `config/service_identity.py`, `shared/control_identity.py`, `cms/api/vpn_control.py`, `mission_control/api/guacamole_control.py` | Isolate Google verification/transport mechanics. Preserve the existing service admission and controller-specific assertion checks. Keep `ControlAssertionError`, `CredentialContext`, and `ServiceProofProfile`; do not merge controller, human, and service identities. |
| `config/identity_platform.py`, `config/cognito_directory.py` | Isolate Firebase/Cognito SDK calls while retaining provider-specific session policy, `VerifiedIdentity`, SQL identity binding, group reconciliation, and audit ownership. Preserve `ProviderUserState` and `CognitoUserState` contracts rather than exposing SDK user records as a new public schema. |
| `config/db_backends/rds_iam/base.py` | Keep Django's `DatabaseWrapper` integration and its configuration errors. Move RDS token-signing mechanics and the region-keyed, locked client cache behind the cloud boundary. The provisioner's separate `cloud.db_auth` contract is not automatically a matching portal port. |
| `shared/contracts/aws_session.py` | This is executable SDK integration despite its contracts path. Its canonical helper belongs under the Django-free cloud boundary, with compatibility identity preserved. Keep bounded credential-chain refresh and the standalone provisioner consumer at repository-root `shifter/engine/provisioner/realization/ec2/runtime.py`. |

## Behavior traps and extensibility

### Storage is not one interchangeable upload

`ObjectStorage.generate_presigned_download_url` already supports keyword-only `object_version`.
It does not currently accept CTF's attachment `Content-Disposition`.
Extend that existing signing seam with an optional download-filename/disposition argument instead of adding a second signer or exposing `generate_presigned_url`.
Keep existing callers compatible and retain CTF's header-injection sanitation, configured bucket, key structure, content type, and 300-second expiry.
Keep `object_version` opaque and preserve immutable S3 version and GCS generation behavior.

CTF's `_validate_s3_url` currently accepts AWS hosts and local development hosts only.
A provider-selected storage call must not silently broaden this policy or disguise a failed GCP download as a missing file.
Preserve established provider support; any additional supported URL form needs a backend-specific trust decision and tests.
Do not add a blanket Google-domain allowlist or remove URL checking merely to make a test pass.

The canonical AWS factory resolves expected bucket ownership and signing can issue `HeadBucket`.
The old CTF helper did neither; verify deployed permissions before substituting the factory.
Do not weaken the canonical owner check or silently grant IAM rights to preserve a mock's call count.
`AWS_ENDPOINT_URL`, region precedence, virtual-host addressing, and SigV4 must retain their intended meaning.

Audit archival requires `IfNoneMatch="*"`, SHA-256 request checksums, `ContentEncoding="gzip"`, and checksum-enabled readback on an existing object.
Generic `upload_file` and current `upload_new_object` do not express all these options.
Keep these operations explicit inside a narrow archive integration or a justified extension of the existing storage port.
Do not replace them with overwrite upload, ETag comparison, conditional copy, or an existence check followed by a write.
The current archive owner lookup uses an explicit account or STS, warns on lookup failure, and continues without that optional check.
Preserve that distinct behavior; do not silently substitute the general factory's stricter owner policy.

Neither a successful upload nor a matching checksum authorizes deletion from the hot audit ledger.

The artifact writer has write-only permissions for its configured content prefix.
Preserve AWS's unconditional content-addressed PUT and GCP's generation-zero create, with an existing GCP object treated as success.
`upload_new_object` can supply GCP create-only behavior, but its conflict must retain the Job's idempotent meaning.
It must not accidentally make AWS create-only, require `HEAD`/list/delete permissions, or change content metadata.
The launcher's independent verification remains authoritative; successful transport alone does not finalize inventory.

### One metrics transport must preserve three series contracts

The portal-capacity GCP adapter uses `custom.googleapis.com/shifter/portal_capacity/<MetricName>` and converts label keys to snake case.
Warm-pool and CTF communication adapters lowercase metric names and map slash-separated namespaces to dotted prefixes; they retain dimension-name casing.
Consolidating those adapters with one default mapping would silently break alarms and dashboards.
The shared publication seam needs explicit namespace and GCP series/label translation parameters for these existing variations.
Keep the current payload shape; do not introduce a second metrics DTO family or infer translation from a domain name inside the adapter.

Keep clocks and provider clients injectable at the existing transport boundary.
Do not merge capacity observation, capacity admission, portal utilization, warm-pool state, and communication outcomes into one domain concept.
Do not reuse the read-only `CAPACITY_INVENTORY` capability or its IAM identity to authorize publication.
Transport extraction does not require a new backend-bundle settings shape.

### Identity proof is not application authority

Preserve Google issuer/audience checks, literal `email_verified is True`, immutable subject checks, and bounded verification transports.
Service credentials still require the exact SQL `ServiceCredentialAdmission`; a valid Google token alone is insufficient.
VPN and gateway controller checks retain their configured email, immutable subject, bearer shape, 16,384-byte bound, and five-second certificate-request timeout.
Service verification retains its ten-second transport bound and its separate subject grammar.
Keep assertion material out of representations, exceptions, logs, metrics, and audit payloads.

The existing controller error suppresses provider exception context because token-verifier failures can echo the assertion.

Firebase verification retains revocation checks, project audience/issuer agreement, and exact tenant matching.
The current independent account lookup, email-verification, MFA, and recent-sign-in checks must still precede session creation.
Cognito retains the validated issuer-to-region/pool binding, bounded client timeouts, and exact subject lookup.
A deleted Cognito user maps to disabled state; provider failures must still deny admission rather than become absence.
Share transport mechanics where appropriate, without merging these distinct proof and lifecycle policies.

### Deadlines, credentials, and errors retain their owners

SES must retain the `before-send` hook that routes the signed request through the same wall-clock deadline.
Ordinary SDK connect/read limits alone do not enforce that deadline.
Keep one send, disabled SDK retries/throttling sleeps, connection cleanup, closed outcome classification, and the validated receipt.
The communication worker owns retries; an adapter must not add another retry loop or outbox.
Move SDK-specific classification without duplicating `EmailOutcome` or changing reason codes.

RDS IAM tokens remain fresh per connection and are used only as the database password.
Keep region resolution, thread-safe region-keyed client reuse, and existing SSL configuration.
`config/_database_settings.py::_validate_rds_iam_runtime` independently requires AWS, no stored `DB_PASSWORD`, `DB_SSLMODE=verify-full`, and `DB_SSL_ROOT_CERT`.
Preserve this startup gate and the backend's host/user checks; a correctly signed token cannot replace either validation.
Do not cache tokens with the client, log them, or replace local signing with a subprocess or token-bearing connection URL.

`bounded_aws_session` also bounds implicit web-identity and metadata credential resolution, not only the final service client.
Relocation must preserve those defaults and any proxy argument.

## Cross-cutting gates

| Layer and canonical owner | Required invariant |
| --- | --- |
| HTTP shapes and authorization: `shared/api/strict_json.py`, `closed_serializer.py`, `shared/api_tokens`, `shared/authorization`, and owning services | Keep existing closed requests and authenticated principal custody. Adapter extraction introduces no endpoint, scope, user model, or alternate authorization path. CTF attachment authorization and inspection stay before storage effects. |
| Identity policy: the identity modules above, `config/session_credentials.py`, `shared/verified_identity.py`, and `management.services` | Provider verification supplies proof or lifecycle facts. Existing issuer/tenant/subject, revocation, MFA, SQL binding, and policy checks still decide admission. Adapters never create users, reconcile roles, or authorize controllers. |
| Backend/configuration shapes: `config/_cloud.py`, `_runtime_env.py`, `_env_manifest.py`, `env-manifest.json`; repository-root `shifter/installation/{registry.py,contract,settings_aws.py,settings_gcp.py,render.py}` | Reuse validated provider selection and declared capabilities. Preserve aliases, defaults, project/region/endpoint resolution, and configured destinations. No new environment variable or parallel settings model is required. Unknown or contract-only backends must not fall through to AWS. |
| Secret custody and cloud IAM: existing workload identity, `engine/secrets.py`, canonical `SecretsStore`, and provider client configuration | Keep secret resolution at the authorized execution point, existing cache failure semantics, explicit scope, and least-privilege grants. No credential discovery, client construction, thread startup, or network call belongs at module import time. Do not copy secret material into adapter configuration records. |
| Worker environment and host exposure: `shared/cloud/sensitive_env.py`, `kubernetes/_job_manifest.py`, `feature_artifact_jobs.py`, and repository-root `platform/charts/shifter/templates/feature-artifact-acquisition.yaml` | Preserve string-valued environment mappings, `split_env` Secret references, fixed worker command, validated arguments, image identity, namespace, and workload identity. Do not serialize SDK/Pydantic objects into env values or put tokens, passwords, or signed URLs in process argv or literal Job metadata. |
| Error envelopes: canonical `shared.contracts.cloud.exceptions`, `shared.errors`, `shared/api/errors.py`, existing domain errors, and controller authentication errors | Retain `CloudError.code`, subclass identity, precondition distinctions, and existing HTTP codes. Translate provider errors at the adapter and domain boundaries. Public responses and logs must not contain raw SDK messages, claims, signed URLs, recipients, or tracebacks. Formatting/escaping is not confidentiality. |
| Persistence and workflows: `ctf/services/attachment.py`, the communication ledger, audit command, and feature acquisition/readback services | Preserve transactions, row locks, immutable evidence, generation fencing, retries, and independent verification. Adapters perform provider I/O; they do not become repositories or workflow engines. No migration or second persistence schema is needed. |
| Observability: `shared.log_sanitize`, canonical adapter loggers, `shared.email` and existing metric emitters | Preserve meaningful logger continuity, bounded identifiers, fail-soft metrics, closed dimensions, and class/code-only provider failure reporting. Sanitizing newlines does not remove secrets. Provider availability must not change authoritative delivery or lifecycle truth. |
| Packaging and policy: repository-root `.importlinter`, `scripts/check_layer_imports/layer_imports.yaml`, `.github/quality-path-filters.yaml`, `.github/workflows/_quality.yml`, provisioner Dockerfile, and cloud-factory parity guard | Keep Django-free import closure, existing quality routing, inert initializers, and runtime image file selection. A helper needed by the provisioner must ship under its copied `shared/contracts` subtree. Do not copy all portal modules into the image to repair an import. |

The acquisition Job has a stricter environment shape than the generic provisioner Job.
Its chart admission policy accepts only literal, non-secret values and at most seven named entries.
They are `AWS_REGION`, `CLOUD_PROVIDER`, `HOME`, `PYTHONDONTWRITEBYTECODE`, `RAES_CONTENT_DELIVERY_PREFIX`, `STORAGE_BUCKET_NAME`, and `TMPDIR`.
All except `AWS_REGION` are required; neither `envFrom` nor `valueFrom` is accepted there.
The fixed module command takes exactly three validated arguments: source, exact version, and platform.
Import relocation must preserve this command, the pinned platform image, UID 10001, read-only root, and `/work` scratch volume.

The generic provisioner path instead uses `split_env` and Secret references for sensitive inputs.
Do not add credentials or Django settings to the acquisition environment to make a portal factory importable.
Reuse `tests/platform/test_feature_artifact_acquisition_manifests.py` to verify the launcher output against the chart's actual admission shape.
`config/_email.py` separately validates deployment email configuration and marks non-delivering backends unavailable; SES extraction must not bypass that gate.

## Enforcement and verification boundary

Use Import Linter's standard `protected` contract with external packages enabled in repository-root `.importlinter`.
The existing graph represents external libraries by top-level package: protect `boto3`, `botocore`, `google`, and `firebase_admin`.
Allow importers under `shared.cloud` and `shared.contracts.cloud` only.
This covers shared support modules and the composition root as well as all classified application roots, including `workspaces`.
It permits application-to-adapter-to-SDK paths; a transitive forbidden rule would reject those legitimate paths.

SDK exception and type imports also belong inside the adapter boundary.
Tests may import SDKs to exercise real transport boundaries; tests are not application roots in the existing configuration.

Do not use a package-wide `shared` allowance, a frozen list of 19 offenders, broad ignores, or another custom AST checker.
Dynamic loading through `import_google_module` remains an internal adapter technique, never an escape hatch for application code.
Static import contracts do not prove the absence of dynamically constructed imports or raw-client leakage; source review must check those boundaries.
Do not ban unrelated libraries merely because their names resemble a provider SDK.
Future use of a non-cloud Google namespace requires a deliberate review of the top-level graph boundary.

The existing `cloud-factory-seam` guard checks AWS/GCP filename parity in both shared roots and provisioner cloud adapters.
Do not add empty GCP implementations to satisfy parity for an inherently AWS-only operation.
Use the established narrow integration pattern outside the paired provider directories, or record a justified rule change through the ADR process.
Keep `.importlinter` changes documented in ADR-005 and `docs/technical/dev/adr-enforcement.md` when enforcement is implemented.

Existing behavioral suites cover storage adapters, CTF attachments, archive checksums/retention, acquisition, metrics, email deadlines, RDS IAM, and identity admission.
Their owners are `tests/shared/cloud`, `tests/ctf/test_s3_upload.py`, `tests/shared/test_audit_archive_command.py`, and `tests/shared/feature_artifacts/test_acquisition_job.py`.
Also reuse `tests/config/test_capacity_metrics*`, `tests/shared/test_warm_pool_metrics.py`, `tests/ctf/test_communication_metrics.py`, and `tests/shared/test_email*`.
Identity coverage lives in `tests/config/test_{identity_platform,session_credentials,service_identity,rds_iam_backend}.py`, `tests/shared/test_control_identity.py`, and the VPN/gateway control suites.
Follow ADR-019: patch real SDK/network boundaries, not newly moved first-party helpers; update lookup locations without increasing the internal-mock allowance.

Exercise denied access, conflict, unavailable provider, malformed proof, deadline expiry, and non-leaking errors, not only successful calls.
Use provider parameter validation where existing tests already use botocore `Stubber`.

The preflight exercised the installed standard protected contract against the current import graph: 19 modules were rejected as expected.
A synthetic graph allowed adapter imports and rejected three injected application SDK imports across domain, shared-support, and composition modules.
Implementation must also prove the rule catches a new violation through the normal CI invocation, without leaving that violation committed.
Run the required full ADR guard, Import Linter, relevant Ruff/startup checks, and affected behavioral suites for the eventual change.
This preflight does not assert application or live-cloud acceptance.

## Non-goals

No feature implementation, new cloud service, IAM expansion, deployment, dependency consolidation, or provider qualification is included here.
Standalone provisioner, packer, installation, deployer, client, and operator-script SDK use is outside this portal application confinement rule.
Their imports and packaging still matter when a shared helper moves; do not extend the rule to those separate deployables by accident.
Do not redesign range lifecycle, authentication policy, storage custody, email delivery, metrics domains, or requirement traceability in this refactor.
Do not copy private scenario content or operational evidence into these records or application code.
