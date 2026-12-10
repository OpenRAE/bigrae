# CMS import boundaries

This preflight records design constraints for issue #2867 at revision `e58824a3e`.
The issue covers all Python modules under `shifter/shifter_platform/cms`, including migrations.
It requires module-level imports, an acyclic dependency graph, and preserved behavior.

## Import direction and startup

`cms.services` remains the public service facade.
Its implementations use the modules that own their dependencies.
An implementation that imports the facade that exports it creates a cycle.
Keep public aliases and exception identity.

Keep supported dispatch hooks. Test-only patches can target the name the caller reads.
Keep the same behavior assertions when a test patch changes.
Keep command and worker entry points stable, including `cms.handlers.process_event`.

Django imports `cms` before loading models.
Keep that package import safe before app registration.
The maintainer approved removal of the root exports.
Use `cms.exceptions.CMSError` for the model-free exception.
Keep settings reads, provider construction, and model lookup at their current execution phase.

The largest cycle includes the service facade, inbox registration, RAES dispatch, and range lifecycle.
Other cycles join the scenario registries, editor metadata, NGFW creation, and trial archive export to their callers.
Extract a shared operation into its existing owning module where possible.
For example, both lifecycle paths can read the same operation facts and capability check.
Keep policy, persistence, and dispatch in their current owners.

ADR-001 permits CMS to use the `engine.services`, `management.services`, and `workspaces.services` facades and neutral `shared` contracts.
It keeps the `config` composition root out of CMS imports.

## Existing controls

Paths are relative to `shifter/shifter_platform` unless stated otherwise.

| Boundary | Existing control and invariant |
| --- | --- |
| HTTP and workload authentication | `config/_drf_settings.py`, `shared/api_tokens/authentication.py`, `cms/api/permissions.py`, and `shared/control_identity.py` preserve credential kinds, scopes, revocation, and VPN controller identity checks. |
| Request and content parsing | `shared/api/strict_json.py`, `shared/api/closed_serializer.py`, CMS serializers, and `shared/messages/envelope.py` keep existing request and event shapes. Keep upload signature, size, byte inspection, and custody checks in `cms/assets`, `shared/uploads`, and the owning services. |
| Business authority | `shared/credentials.py`, `shared/authorization/policy.py`, `cms/services/_unified_authorization.py`, and the existing range and content scope helpers preserve exact persisted ancestry and recheck before effects. |
| Typed and persisted inputs | `shared/schemas`, `shared/operation_envelope.py`, and `shared/raes` retain validation, digests, and the pinned RAES contract. Keep Shifter's own DTOs distinct from authored intent and realization data. |
| Settings and secrets | `config/_product_env.py`, `config/_runtime_env.py`, the checked-in env manifest, and Django settings retain key names, validation, defaults, and call-time overrides. `shared/field_encryption.py` and existing credential resolvers keep key access and secret retrieval at the authorized call site. |
| Worker proof and isolation | `shared/preparation_grant.py` and `shared/runtime_plugin_binding.py` retain signed input, attempt, and executable identity checks. Preserve the isolated adapter SDK worker and the chart's provisioner Job admission policy. |
| Worker environment and host | `shared/cloud/sensitive_env.py` and `shared/cloud/kubernetes/_job_manifest.py` preserve string values, Secret references, command arguments, and workload identities. Keep tokens and payloads out of process arguments. |
| Error responses and audit | `shared/exceptions.py`, `cms/exceptions.py`, `shared/api/errors.py`, `shared/log_sanitize.py`, and `shared.audit` retain error types, bounded responses, sanitized logs, audit source names, and strict audit placement. Keep private provider errors and secrets out of responses and logs. |
| Persistence and workflow | `cms.models` and the owning service modules retain transaction boundaries, lock order, generation checks, retries, and dispatch after commit. Keep ORM ownership and scalar cross-domain references. |

Migration `0065` has one local import of the shared encryption helper.
Keep the historical app registry lookup, database alias, and encryption call in the migration function.
Importing the helper can occur earlier because it reads the key only when called.
Migrations `0060` and `0073` share a module for the historical upload custody SQL guards.
Both use static imports so the cycle check sees the dependencies.

## Enforcement and verification

The locked Ruff version reports 502 violations at the baseline.
The default platform discovery reports 501 because it excludes migrations.
Use the existing blocking platform lint job in `.github/workflows/_quality.yml`.
The platform `pyproject.toml` and `uv.lock` still own the normal Ruff settings and tool version.
The platform configuration selects the rule for CMS.
CI checks the full CMS and CTF packages because general platform lint excludes migrations.

The command runs from the platform directory.

```shell
uv run ruff check --isolated --select PLC0415 --ignore-noqa ctf cms
```

Retain genuine module-level `TYPE_CHECKING` imports.
Runtime names used by Django, DRF, and Pydantic must still resolve.

Use the existing `acyclic_runtime_imports` contract to verify cycles on module edges, including package initializers.
The contract checks paths that leave CMS and return through another first-party package.
It excludes imports guarded by `TYPE_CHECKING`.
Cold startup must cover parent initializers that Python runs implicitly.

Keep `.importlinter`, the layer import checker, and `check_model_fks` in force.
ADR-002 applies to the workflow change.
Record the rule in [ADR enforcement](../technical/dev/adr-enforcement.md) when it takes effect.
Keep the lint check in the existing `shifter_platform` route in `.github/quality-path-filters.yaml`.
Keep it independent of test skipping.

Cold Django initialization must work for ASGI, WSGI, management commands, and workers in the portal image.
The provisioner and adapter worker retain their separate dependency sets.
The portal runs Python 3.14.
Shared modules must remain compatible with the provisioner's Python 3.12 runtime.

Use existing export, permission, range lifecycle, upload, and encryption tests for affected paths.
Retain PostgreSQL coverage for locks, rollback, and commit callbacks.
Check migration discovery and replay, generated OpenAPI, typing, and startup with the installed runtime dependencies.
A local import probe in a migration can confirm Ruff rejects the exact scope.
Check Sonar S104 on touched modules, especially content ingestion and scenario realizability.

## Non-goals

Keep public APIs, schemas, data migrations, authority, deployment inputs, and runtime behavior stable.
Limit changes beyond CMS to existing wiring, verification, and enforcement documentation.
Avoid runtime import substitutes, duplicate validators or DTOs, service registries, and broad package moves.
Keep backend work, secret access, queries, and writes out of import-time execution.
Other platform packages have their own import graphs and are outside the issue's lint scope.
