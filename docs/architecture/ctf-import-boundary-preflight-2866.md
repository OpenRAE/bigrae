# CTF import boundary

Architecture preflight for issue #2866 at revision `e58824a3e`.
The issue defines the scope. This record describes the proposed design.

## Dependency direction

Keep `ctf.services` and the existing model and service exports for callers.
Within CTF, import the module that owns a definition. Keep models and
validation primitives below the services and adapters that use them.
For example, `CTFTeam` needs the existing participant eligibility predicate.
Place that predicate where both model and service code can use it.
Keep one definition of the predicate and preserve the difference between
viewing eligibility and eligibility to compete.

The current graph includes cycles through the model and service facades,
event lifecycle and scheduling, content-image authorization, and validators.
In the validator package, the HTTP caller resolves a connection helper through
the public facade so tests can patch it. Keep the connection at its owner and
use the existing boundary test policy. Preserve URL admission, address
checks, and address pinning.

Use [the existing layer policy](../../scripts/check_layer_imports/layer_imports.yaml).
CTF uses the public CMS, Management, and Workspaces services and neutral
contracts in `shared`. Keep RAES access behind its existing shared boundary.

## Startup and execution

`ctf.apps.CtfConfig` must load before Django imports models. Bind CTF
startup hooks after model loading through the existing Django composition
boundary in `config.apps.PortalConfig.ready()` and an explicit CTF service
export. Preserve the order and identity of the registrations. Verify that
behavior is equivalent when the composition hook runs before other apps.
The visibility hook is security-sensitive because the shared fallback without
a policy returns the unfiltered list.

Keep signal registration, notifications, range guards, and authorization and
pack inventories on their existing ports. Keep database queries, credential
resolution, provider calls, and listener binding in their current execution
phases. Keep `ctf.egress_proxy` usable without Django settings or credentials.
The migration `0067_backfill_content_images` can use the existing pure image
parser and must continue to use historical models from its migration registry.

Preserve the existing DRF serializers, the rows in
`tests/contracts/identity_authorization_surfaces.json`, exact event and workspace authority, and
error mapping. Keep audit attribution and log
sanitization on their current paths. Preserve transaction boundaries, lock
order, retries, and post-commit delivery. Use type-only imports for static
annotations. DRF schema generation resolves some serializer annotations
at runtime.

## Checks and scope

The platform Ruff job is the enforcement point. A single
`uv run ruff check --isolated --select PLC0415 --ignore-noqa ctf`
invocation covers CTF, including migrations. Keep the regular Ruff
configuration and migration exclusions for the other rules. The path is
the scope parameter if another package adopts this policy.

Use the existing Import Linter and layer checks for cross-layer policy.
Verify that each CTF import edge has no return path in the installed Grimp
module graph. Use the existing Import Linter roots so the check includes
paths through other platform packages. Import Linter's sibling contract
checks package groups and can miss a cycle between a package and its child.
Verify fresh Django startup, the credential-free egress import, migration and
OpenAPI drift, and affected PostgreSQL behavior through existing test lanes.

This scope excludes changes to API and schema contracts, deployment shape,
policy, and migration operations. Keep framework-owned dotted settings and
historical model lookups.
Avoid dynamic imports and new registries that conceal application dependencies.
