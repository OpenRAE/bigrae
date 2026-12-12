# Image dependencies from uv.lock (#3060)

Status: architecture preflight, 2026-12-12.
Source baseline: `061e97c561379b909a9e14f46b0dd8be95fdd68a`.
Scope: [issue #3060](https://github.com/OpenRAE/bigrae/issues/3060), its comments, and this repository.

This explanation records design boundaries before implementation. It does not record completed migration, image qualification, or an implementation plan.
ADR-037 already owns dependency integrity and image provenance. No new ADR, shared package, configuration schema, or exception hierarchy is needed.

## Dependency ownership

Each application retains its own `pyproject.toml` and `uv.lock`.
Declare GCP runtime dependencies as the `gcp` extra under `[project.optional-dependencies]`.
This follows the existing extra convention in `uat/event-load-harness/pyproject.toml`.
Keep development dependencies in the existing `dev` group.
An extra describes installed capability; it neither selects the runtime cloud backend nor grants cloud authority.
Both images continue to include their GCP extra, including images used on AWS.

The current dependency sources establish these boundaries:

| Consumer | GCP declarations and retained dependencies |
| --- | --- |
| `shifter/shifter_platform` | Preserve the declarations in `requirements-gcp.txt`: Google authentication, Pub/Sub, Secret Manager, Storage, and Kubernetes. Keep existing base declarations, including `google-auth`, Firebase, Monitoring, and AWS libraries. Do not duplicate an existing base declaration in the extra. |
| `shifter/engine/provisioner` | The GCP lock's `-r /tmp/gcp-src.txt` annotations identify seven direct inputs: `google-auth`, `google-cloud-compute`, `google-cloud-iam`, `google-cloud-pubsub`, `google-cloud-secret-manager`, `google-cloud-storage`, and `pycdlib`. The temporary source is absent. Kubernetes remains a base dependency. |

Do not promote every generated transitive pin into a direct dependency.
Carry the `oauthlib>=4.0.1` security floor into the existing uv constraint mechanism.
Keep that floor effective for both consumers; the provisioner currently resolves that version without declaring its security floor.
Preserve all other security constraints, the platform's exact RAES contract pins, and the provisioner's development-only editable OpenVPN source.
Constraints restrict resolution; they do not install a missing dependency.

Resolve each application's base dependencies, GCP extra, and development dependencies together through uv.
Keep compatible existing versions where possible; avoid a general `--upgrade` refresh.
The applications have different Python and dependency contracts: portal Python 3.14, provisioner runtime Python 3.12 with package metadata allowing Python 3.12 onwards.
Do not merge their locks, copy the portal environment into the provisioner, or narrow Python support to make resolution pass.

Compare the old effective image dependency set with the new selected export before deleting the old locks.
The old set includes the cloud overlay, rather than only the base uv export.
Evaluate markers for the actual Linux image interpreter and architecture, and account for later installs replacing earlier versions.
Explain each version or package change, including transitive changes required by a newer allowed SDK.
Package disappearance must not silently remove supported capability.

At this baseline, overlapping cloud and uv pins agree in both applications.
That agreement does not prove complete dependency compatibility.
For example, the provisioner overlay pins `grpcio-status==1.62.3` alongside base `protobuf==7.34.1`.
Let joint resolution expose incompatible metadata; do not retain conflicting pins through sequential installs or `--no-deps`.

## Build boundary and existing incumbents

```mermaid
flowchart LR
  declarations[Application pyproject.toml] --> resolution[Reviewed uv resolution]
  resolution --> lock[Application uv.lock]
  lock --> export[Frozen export with GCP extra]
  export --> install[Hash-enforced installation]
  install --> image[Existing runtime image]
  image --> gates[Image scans and smoke checks]
  image --> release[Existing SBOM and signed provenance]
```

The portal Dockerfile already exports a frozen lock and uses hash-enforced installation.
The GCP deployer's `python-deps` stage and Packer preparation Dockerfile provide the existing isolated build-stage pattern.
Reuse these patterns without extracting a new common build framework.

The provisioner can use a digest-pinned Python 3.12 uv export stage and retain pip installation in its existing runtime stage.
Only the generated requirements file crosses that stage boundary; uv need not enter the runtime image.
Use the established Python 3.12 uv image input from `platform/deployer/gcp/Dockerfile`, rather than a floating tag or downloaded installer.
Preserve the current runtime base, Terraform build, provider mirror, and optional KubeVirt tooling.
An export-only stage avoids relocating installed native extensions between interpreter or operating-system environments.
The portal's existing dependency-copy boundary must retain compatible interpreter ABI and runtime libraries.

The export contract is base dependencies plus the explicit `gcp` extra, excluding development groups and the first-party project.
Use `uv export --frozen`, `--extra gcp`, `--no-emit-project`, and explicit exclusion of default development groups.
`--no-default-groups` avoids admitting future default groups; `--no-dev` also documents the current production boundary.
Hashes remain enabled by default. There is no `uv export --generate-hashes` flag in the inspected uv version.
Do not use `--all-extras`, `--only-group`, or another generated lock committed to source control.

Install the single export in one hash-enforced invocation.
Retain `--require-hashes`, cache hygiene, and wheels-only installation.
The portal's existing `py-ubjson` source exception remains the sole exception; do not broaden source builds to accommodate a failed resolution.
Preserve `--no-config` on `uv pip install`: the platform's unpinned uv constraints otherwise interfere with hash-required installation.
Do not disable configuration discovery on the export that reads the project.
Keep first-party installation, adapter SDK, and shared contracts on their existing source-copy/PYTHONPATH boundaries.

Frozen export does not check whether project metadata matches the lock.
Use native `uv lock --check` or an existing command's `--locked` mode in the consuming quality path before any command can rewrite the lock.
Do not replace the retired synchronization script with another custom lock checker.
Existing CI `uv sync --group dev` commands can rewrite locks; a later successful export cannot prove the committed lock was current.
See uv's [locking reference](https://docs.astral.sh/uv/concepts/projects/sync/) and [dependency reference](https://docs.astral.sh/uv/concepts/projects/dependencies/).

## Cross-cutting layers

| Layer and canonical owner | Required boundary |
| --- | --- |
| Dependency parsing and resolution: each application's TOML and uv lock | Preserve valid TOML tables, Python ranges, package markers, constraints, and source declarations. uv owns parsing and joint resolution. Do not add a dependency parser or duplicate schema. |
| Artifact integrity: Dockerfiles and ADR-037-R2/R4 | Export only reviewed locked dependencies; enforce artifact hashes during installation. Keep digest-pinned builder inputs and fail on missing wheels or hashes. Hash checks do not replace provenance or vulnerability checks. |
| Authentication and authorization: `installation.registry`, portal `config/_runtime_env.py`, provisioner `cloud/provider.py` | Installed Google libraries must not select GCP or authorize it. Preserve validated `CLOUD_PROVIDER`, backend capabilities, existing service identity checks, and cloud credential acquisition. No new endpoint, authentication bypass, or cloud IAM grant. |
| Secret handling and host exposure: image build contexts, portal entrypoint, provider secret stores | Dependency builds require no tenant credentials. Keep tokens out of argv, Docker ARG/ENV, index URLs, generated requirements, logs, layers, and provenance. Do not add private indexes, credential files, or runtime downloads. |
| Environment and configuration shapes: `installation/{loader,schema}.py`, backend bundles, chart `values.schema.json`, platform environment manifest | Retain duplicate-key rejection, closed settings, reference-only secrets, and backend validation. Chart `runtimeEnv` names remain uppercase identifiers with scalar values. No dependency selector belongs in runtime environment bindings or root installation settings. |
| Runtime isolation: both Dockerfiles, `.importlinter`, and shared contracts | Keep non-root users, immutable provisioner code, writable workspace/cache mounts, and existing entrypoints. Portal package-manager removal stays. The provisioner receives only Django-free `shared.contracts`, not portal internals or its dependency set. |
| Errors and observations: native tool exit codes, `cloud/exceptions.py`, `log_redact.py`, platform cloud exceptions/log sanitizers, existing ECS formatters | A failed export/install fails the build. Retain sanitized cloud error messages and secret fingerprints. SDK changes must not expose raw credential-bearing exceptions. No new error envelope, exception family, telemetry pipeline, or success fallback. |
| Persistence and wire contracts: native repositories and `shared.contracts` | Locks are build inputs, not application records. Keep database schemas, encryption formats, DTOs, operation envelopes, event formats, and repository boundaries unchanged. No migration or dependency-selection table. |
| Quality routing: `.github/quality-path-filters.yaml`, `_quality.yml`, `.pre-commit-config.yaml`, `deploy.yml` | Remove only the obsolete synchronization hook, step, tests, and exclusion entry. Preserve package lint/security/test ownership and route replacement metadata through existing image consumers. No second workflow or weakened gate. |
| Supply chain: Dependabot, OSV, release workflow, and ADR-037 | Existing uv Dependabot entries own both packages. OSV already discovers every owned uv lock; GCP packages enter that coverage. Preserve exact-image vulnerability scans, SBOMs, provenance, repository identity, and release verification. |

The build context for both application images is `shifter/`, as declared in `release-gcp.yml`.
Its root `.dockerignore` applies; the provisioner's nested `.dockerignore` does not independently protect that context.
Keep dependency metadata copies narrow and preserve exclusions for local environments and credentials.
The install is a build operation, not a cloud-authenticated or runtime provisioning operation.
Do not repurpose the existing package metadata as an installation configuration file.

No new HTTP controller, serializer, service, repository, audit store, or runtime validator is required.
Existing application input checks and API error envelopes remain authoritative because this change introduces no application input.
Dependency upgrades still require their existing behavior and error-redaction tests.
Reuse `tests/test_cloud_secret_failure_redaction.py` in the provisioner and existing provider tests for affected SDK behavior.
Preserve lazy Google imports through each owner's `cloud/gcp/base.py` and its `import_google_module` helper.
Do not introduce a new SDK loader or cross-import portal helpers into the provisioner.

## Whole-repository removal and verification constraints

`deploy.yml` currently lists all four retired cloud/base requirements sources in its GCP path filter.
That filter lacks the two replacement `pyproject.toml` and `uv.lock` pairs.
Deleting old paths alone loses metadata-only GCP routing; retain that relationship using the canonical package metadata.
Quality ownership and deployment routing are separate contracts.

Retain these existing test owners while changing their dependency source:

- `shifter/shifter_platform/tests/platform/test_portal_dockerfile.py` checks overlay parity using Python 3.12 despite the actual Python 3.14 image.
  Its replacement must inspect the selected production graph for the correct interpreter.
- `shifter/engine/provisioner/tests/test_django_free_contracts.py` currently reads the two removed locks.
  Preserve the exclusion of Django, DRF, and `debugpy` from the production export, plus its isolated-layout import test.
  Development packages may remain in `uv.lock`; their presence there does not mean they ship.
- `shifter/engine/provisioner/tests/test_dockerfile.py` owns user, ownership, workspace, tool, and opt-in real-image behavior.
  Preserve these assertions through stage changes.
- Platform `tests/test_dependency_security.py` owns declared and resolved security-floor assertions.
  Use this pattern for the relocated floor, without rebuilding a parallel synchronization checker.

Existing GCP/provider tests must explicitly select the extra when they need installed SDKs.
Default development sync does not install an optional extra; mocked tests alone cannot establish image dependency completeness.
Use native installer consistency checks in the build environment and import probes in actual images.
Probe imports without constructing credentialed clients or contacting cloud APIs.

Preserve portal compilemessages/collectstatic, native stack smoke, and provisioner runtime smoke boundaries.
Negative assertions should catch omitted GCP selection, admitted dev dependencies, stale metadata, and lost hash enforcement.
Use the existing test suites and mutation practice rather than another test runner or workflow.

The runtime `pycdlib` error in `provisioner/gdc/vmseries/assets.py` still directs operators to the removed GCP lock.
Update its installation guidance without changing its exception contract or introducing automatic installation.
The provenance reference and `docs/technical/dev/adr-enforcement.md` also describe the retired synchronization procedure.
Keep their guidance aligned, including ADR-037-R4's obsolete export flag example.

Prior design records for #2741, #2722, and #2869 describe the old overlay boundary.
Give maintained guidance the replacement source; preserve dated evidence rather than rewriting history as completed migration.
Leave unrelated `docs/requirements.txt` and dependency systems outside this issue.

Implementation verification includes both real image builds, package inventory comparison, installer consistency, and the existing image vulnerability gates.
OSV source scanning and Dockerfile configuration scanning do not establish that the built image passes its vulnerability scan.
`scripts/bootstrap/gcp_release_scan.py` owns exact-digest scanning; AWS deployment reuses its Trivy arguments.
Retain its HIGH/CRITICAL, fixable-finding policy and existing evidence handling rather than creating another scanner configuration.
Run the full ADR guard, changed workflow `actionlint`, and applicable package/import and documentation checks.
Do not weaken security policy, add a vulnerability suppression, or publish/deploy an image merely to satisfy this cleanup.

## Extension seam and non-goals

The extension seam is the named optional extra in each owning package and its explicit build-time selector.
A future provider capability adds dependencies to its owner; it does not require another lock format, runtime flag, or installer service.
Keep unrelated extras opt-in, so adding one cannot silently expand every production image.
Provider choice and deployment identity remain validated runtime/deployment concerns.

Non-goals are cloud-specific image variants, a repository-wide uv workspace, dependency consolidation, Python/base-image upgrades, and unrelated dependency pruning.
Runtime package installation, private registry adoption, cloud credential changes, authorization redesign, database changes, and release publication remain outside scope.
This preflight changes guidance only and uses no private pack material or operational credentials.

At the source baseline, both existing locks exported offline from isolated directories containing only their `pyproject.toml` and `uv.lock`.
The check used local uv 0.11.8 with frozen export, excluding the project and development dependencies.
It confirms that the current development-only OpenVPN source need not enter the provisioner export stage.
It does not qualify the future GCP resolution, the digest-pinned builder's uv version, or either changed image.
