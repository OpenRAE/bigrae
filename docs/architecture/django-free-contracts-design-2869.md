# Django-free provisioner contracts: design (#2869)

Status: implementation design. Date: 2026-12-12.
Diataxis purpose: explanation for contributors.

This design defines the package, container, and dependency boundaries for [issue #2869](https://github.com/OpenRAE/bigrae/issues/2869).
It builds on the [architecture preflight](django-free-contracts-preflight-2869.md).
ADR-001, ADR-031, ADR-032, ADR-037, and GEN-002 supply the governing architecture.
The change adds rule ADR-001-R7 to the ADR registry.

Paths are relative to `shifter/shifter_platform/` unless marked as repository-root paths.

## Decisions

1. `shared.contracts` owns the Django-free modules that the provisioner and external workers share with the portal.
   Keeping contracts inside `shared` preserves the `support_contracts` layer in ADR-001 without a second distribution.
2. `shared/__init__.py` and `shared/contracts/__init__.py` are inert.
   Importing a contract submodule runs no sibling import and loads no Django application code.
3. Each schema, enum, exception, and registry has one canonical definition inside `shared.contracts`.
   Compatibility modules in `shared` re-export those objects for portal callers and historical migrations.
   `shared.contracts` never imports a module outside `shared.contracts`, `installation`, `shifter_adapter_sdk`, or provisioner runtime libraries.
4. `shared/contracts/runtime_file_inputs.py` defines `RuntimeFileBinding` only.
   `shared/runtime_file_inputs.py` keeps the portal file-material provider binding and re-exports `RuntimeFileBinding`.
5. Repository-root `shifter/engine/provisioner/Dockerfile` copies `shared/__init__.py` and `shared/contracts` instead of `shared`.
   Repository-root `shifter/engine/provisioner/pyproject.toml` moves `debugpy` from runtime dependencies to the `dev` dependency group.
   The regenerated `requirements.lock` omits `debugpy` and its vendored Django adapter modules from the runtime image.
6. Repository-root `.importlinter` forbids direct and indirect imports from `shared.contracts` to `django` and `rest_framework`.
7. Runtime behavior, wire formats, database operations, and cloud provider calls do not change.

## Architecture

### Components and interfaces

| Component | Location | Responsibility |
| --- | --- | --- |
| Contract package | `shared/contracts/` | Canonical Pydantic schemas, envelopes, enums, exceptions, policies, and cloud runtime helpers without Django |
| Portal shared package | `shared/` | Django models, DRF serializers, middleware, channels, audit persistence, and compatibility re-exports |
| Provisioner image | Repository-root `shifter/engine/provisioner/` | Kubernetes Job worker that executes range and NGFW operations from `shared.contracts` |
| Configuration CLI | Repository-root `shifter/installation/` | Deployment configuration package that bundles `gcp_range_telemetry`, `gcp_native_identity`, and `mission_control_lease` |
| GCP deployer image | Repository-root `platform/deployer/gcp/` | Release execution image that copies the three configuration policy packages into `/opt/bigrae/lib/shared/` |
| Artifact preparation image | Repository-root `shifter/packer/preparation/` | Isolated worker image that copies explicit contract and preparation modules into `/app/shared/` |

```mermaid
flowchart BT
  sdk[shifter_adapter_sdk]
  contracts[shared.contracts]
  portal_shared[Portal-only shared modules and re-exports]
  portal_apps[Portal domains: cms, engine, ctf, workspaces, mission_control, management, config]
  prov[Provisioner worker and image]
  inst[installation CLI and GCP deployer]
  prep[Artifact preparation worker]

  contracts --> sdk
  portal_shared --> contracts
  portal_apps --> portal_shared
  portal_apps --> contracts
  prov --> contracts
  prov --> inst
  inst --> contracts
  prep --> contracts
  prep --> sdk
```

The arrows show the import direction.
`shared.contracts.schemas.__init__` rebuilds Pydantic forward references on import.
`shared.contracts.warm_pool.__init__` exports warm-pool activation, compatibility, and policy symbols.
Compatibility modules in `shared` bind the exact class and function objects from `shared.contracts`, preserving `isinstance` and `except` identity.

### Packaging boundaries and failure behavior

- The provisioner Dockerfile copies `shifter_platform/shared/__init__.py` to `/opt/shifter-libs/shared/__init__.py`.
- The provisioner Dockerfile copies `shifter_platform/shared/contracts` to `/opt/shifter-libs/shared/contracts`.
- An accidental import of a portal-only `shared` module in the provisioner fails closed with `ModuleNotFoundError` at startup or test time.
- Repository-root `shifter/installation` maps `shared.contracts.mission_control_lease`, `shared.contracts.gcp_range_telemetry`, and `shared.contracts.gcp_native_identity` through its `canonical_*` symlinks.
- Repository-root `platform/deployer/gcp/Dockerfile` and `Dockerfile.dockerignore` copy those three packages from `shared/contracts/` into `/opt/bigrae/lib/shared/contracts/`.
- Repository-root `shifter/packer/preparation/Dockerfile` and `Dockerfile.dockerignore` include `shared/contracts/__init__.py`, `enums.py`, `exceptions.py`, `operation_envelope.py`, and `shared/raes/json_ingress.py`.
- `pip install --require-hashes --only-binary :all:` fails closed if `requirements.lock` or `requirements-gcp.lock` drifts from `uv.lock`.

## Systems security engineering

The change narrows the code and third-party packages shipped in the provisioner image.
It changes no authentication protocol, authorization rule, cryptographic control, or network boundary.

| Asset | Protection need | Trust boundary | Threat | Control | Verification |
| --- | --- | --- | --- | --- | --- |
| Provisioner container filesystem | Integrity and attack-surface minimization | Build context to runtime container (`/app` and `/opt/shifter-libs`, UID 10001) | Unused portal ORM modules or `debugpy` debugger code enlarge the attack surface in the worker image | Copy only `shared/__init__.py` and `shared/contracts`; remove `debugpy` from runtime dependencies; keep root-owned read-only image files | Image and filesystem scans assert zero Django or DRF imports across copied source and installed packages |
| Operation inputs and result envelopes | Integrity and authenticity | Portal database and task dispatch to provisioner worker | Schema split alters canonical digest, field validation, or error handling | Keep one definition of each schema, digest helper, and exception class in `shared.contracts` | Wire-contract, operation-input, and schema parity tests pass |
| CMS runtime file material | Confidentiality and authorization | Portal composition root (`config.apps`) to CMS storage | Provider binding splits across two module namespaces and bypasses or breaks authorization | Keep `_provider`, `bind_file_input_provider`, and `load_file_input_material` in portal `shared/runtime_file_inputs.py` only | `test_runtime_file_inputs.py` and `test_runtime_file_material.py` pass |
| Secret material and task environment | Confidentiality | Portal launcher to Kubernetes Job environment and Secret mounts | Module relocation triggers import-time client creation or leaks parser inputs in errors | Keep module top levels declarative; preserve `ClosedModel`, `repr=False`, `split_env`, and sanitized error messages | Isolated fresh-process import tests run without Django settings or cloud credentials |
| Package boundary | Integrity against regression | Developer commit and CI quality gate | A future edit adds a direct or transitive Django import to `shared.contracts` or skips provisioner CI | Import Linter forbidden contract blocks `django` and `rest_framework`; quality path filters route `shared/contracts/**` to provisioner and consumer checks | `lint-imports` and `adr_guard.py --all --level ci` pass |

Residual risk: optional third-party packages could add dormant framework helpers in future upgrades.
An automated AST import scan over the built provisioner environment detects dormant `django` and `rest_framework` imports.

## Data flows

The package boundary changes build-time file selection only.
Runtime processes, data stores, external entities, and trust boundaries stay unchanged.

```mermaid
flowchart LR
  subgraph Portal["Portal trust zone"]
    Client([Authenticated client])
    Domain[Portal domain service]
    PortalDB[(Platform PostgreSQL)]
  end

  subgraph Build["CI and image build trust zone"]
    Repo[(Git checkout)]
    Builder[Container build and lock check]
    Registry[(Container registry)]
  end

  subgraph Worker["Provisioner Job trust zone (UID 10001)"]
    Prov[Provisioner process with shared.contracts]
    Cloud([Cloud provider and guest APIs])
  end

  Client -->|HTTPS API request| Domain
  Domain -->|Authorized operation input and outbox row| PortalDB
  Repo -->|shared.contracts and hash-pinned locks| Builder
  Builder -->|Immutable provisioner image| Registry
  Registry -->|Pinned worker image| Prov
  PortalDB -->|Exact generation operation input| Prov
  Prov -->|Scoped provider API and SSH calls| Cloud
  Prov -->|Append-only operation result envelope| PortalDB
```

Every named runtime flow carries the same JSON schema, canonical SHA-256 digest, and generation check as before.

## Policy and architecture as code

| File | Change |
| --- | --- |
| Repository-root `.importlinter` | Add `shared-contracts-django-free` forbidden contract from `shared.contracts` to `django` and `rest_framework` with indirect imports forbidden |
| Repository-root `docs/adr/index.yaml` | Add rule ADR-001-R7 and update moved evidence paths |
| Repository-root `docs/adr/documentation-coverage.yaml` | Update moved contract source paths |
| Repository-root `docs/technical/dev/adr-enforcement.md` | Document ADR-001-R7 and the `shared-contracts-django-free` Import Linter check |
| Repository-root `.github/quality-path-filters.yaml` | Route `shifter/shifter_platform/shared/contracts/**` to the `provisioner` unit and shared subpaths to `installation`, `gcp_deployer`, and `packer` |
| Repository-root `.github/workflows/deploy.yml` | Add `shifter/shifter_platform/shared/contracts/**` to the `shifter_engine` and `gcp` change filters |

## References

- [Import Linter forbidden contracts (v2.11)](https://import-linter.readthedocs.io/en/v2.11/contract_types.html#forbidden)
- [Python 3.12 import system](https://docs.python.org/3.12/reference/import.html)
- [Pydantic forward annotations](https://docs.pydantic.dev/latest/concepts/forward_annotations/)
- [uv export reference](https://docs.astral.sh/uv/concepts/projects/export/)
