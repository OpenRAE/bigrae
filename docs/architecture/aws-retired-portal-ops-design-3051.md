# Retired AWS portal operations boundary (#3051)

Status: architecture preflight, 2026-12-11. Source baseline: `57e0cf6c9`.
Scope: [issue #3051](https://github.com/OpenRAE/bigrae/issues/3051).
This explanation records constraints, not implementation or deployment evidence.

## Decisions and capability boundaries

Remove operator capabilities that require the retired ECS/EC2 portal runtime.
Do not replace them with Kubernetes transports in this issue.
The AWS portal uses EKS and the shared Helm chart, under ADR-044 and ADR-073.
Range infrastructure, platform workloads, operator access, and user authentication have separate owners.

| Capability | Decision and replacement need |
| --- | --- |
| ECS tasks/services and portal ASG | Remove the three ECS descriptors and `describe_asg`, including generated plan/execute names. Existing EKS operations cover manual inspection and release recovery. No new MCP replacement here. |
| Named management commands | Remove `run_manage_command` and its unused parser/renderer. Future named EKS diagnostics need separate authorization and output review. The current allowlist includes writes and secret-bearing diagnostics; it is not a read-only contract. |
| Portal test tunnels and admin script | Remove both MCP descriptors, process state, dependencies, and `scripts/shifter-django-admin-tunnel.sh`. No authentication-bypass replacement is needed. Normal identity-provider authentication remains authoritative. |
| Database inspection and SQL execution | Withdraw `list_tables`, `describe_table`, `query`, and `execute`, including plan/execute names. Their built-in transport requires the retired instance. A supported diagnostic transport is a separate capability gap. |
| Database-backed range tools | Withdraw `list_ranges`, `get_range`, `list_subnet_allocations`, and `reconcile_ranges`, including its plan/execute names. All call the retired `withClient` transport. This is the issue's exception for range tools that also depend on removed infrastructure. |
| Independent operator tools | Keep generic EC2 lifecycle/listing, target health, arbitrary SSM, S3/state inspection, secret handles, cost, image descriptors, and approval. Preserve existing policy classes and gates. This preflight does not qualify every dispatch target. |
| CloudWatch tools | Keep generic tools and explicit log-group paths. Remove unsupported portal, provisioner, guacamole-client, and guacd aliases and their descriptions. Keep RDS and range-firewall mappings backed by current Terraform resources. Do not invent EKS pod-log aliases. |

Database withdrawal is a dependency closure, not retirement of RDS or ranges.
Remove unused database transport, direct-SQL reconciliation helpers, imports, cleanup handlers, and package dependencies after checking callers across this repository.
Do not leave advertised tools that always fail, success-shaped empty results, or dormant legacy transport code.

The EKS operator node is not a substitute database bastion.
`platform/terraform/modules/portal/eks/operator_access.tf` permits HTTPS only to EKS and Session Manager endpoints.
Its `operator_access_instance_id` output identifies a private API relay, not a portal host or database route.
Changing a tag search to that output would fail at the network boundary.
Do not widen security groups, IAM roles, or session permissions here.

`reconcile_ranges` terminates EC2 instances before non-transactional SQL updates.
[RB003](../runbooks/rb003-orphaned-range-resources.md) already disqualifies that mutation for recovery.
A replacement must use lifecycle owners and verified cleanup, not revive these SQL writes over another transport.
Correct its observation instructions when the descriptor is withdrawn.

## Cross-cutting layers and canonical owners

| Layer | Incumbent and required property |
| --- | --- |
| MCP composition and schema dialect | `mcp/ops/index.js::registerAllOpsTools` and `mcp/shared/tool-schema-dialect.js`. Remove registrations and dependencies at the existing seam. Preserve side-effect-free imports and the live SDK schema normalizer. |
| Input shapes | `mcp/ops/schemas.js` owns `EnvSchema`, EC2/SSM identifiers, names, paths, and ARNs. Keep surviving tools on these Zod schemas. Delete only unused constants. Syntax validation does not authorize an operation. |
| Policy configuration | `policy-config.js::loadPolicy/parsePolicy` owns strict nested shapes and ADR-014 semantic invariants. Runtime prefers `.bigrae.yaml`, with `.shifter.yaml` compatibility and equality checks; this baseline has only `.shifter.yaml`. Preserve profile-alias conflict checks and failure on invalid configuration. |
| Capability authorization | `policy.js::registerTool`, `policy-tool-policy.js`, `policy-gates.js`, and `policy-untrusted.js` own profile selection, explicit production confirmation, plan replay, rate caps, idempotency, approval, secret handles, and fencing. No direct SDK registration or parallel gates. |
| Startup policy references | Remove the concrete `restart_ecs_service` apex rule with its descriptor. `validateApexCoverage` checks descriptors even when a profile hides them; a stale rule breaks every profile. Keep termination and AMI-promotion rules. Unused capability vocabulary may remain; weakening generic invariants is unnecessary. |
| Credentials and authentication | `aws.js` selects administrator-configured AWS profiles through shared `getProfile`; policy selects the operator capability profile separately. Keep both startup-owned. Cloud IAM remains effective authority. Portal identity-provider/MFA authentication is independent of local operator gates. |
| Host and remote execution | `mcp/shared/aws-helpers.js` owns AWS argv construction and bounded subprocess execution. `aws.js` and `lib.js::ghExec` are existing wrappers. Preserve argument arrays and structured SSM payloads. No shell strings, `shell: true`, or another command builder. Local argv safety does not validate remote shell content. |
| Secret exposure | `secret_handle`, `policy-gates.js`, descriptor `sensitive_args`, and `policy-audit.js` retain their existing roles. No credentials in process arguments, URLs, debug output, or audit. Keep GitHub tokens in the existing subprocess environment. Remove the unused DB credential cache; never move credentials into tool parameters. |
| Errors and observability | `respond.js::ok/err`, `PolicyError`, `policy-audit.js`, and `audit.js` remain canonical. Preserve MCP `content`/`isError`, sanitized argument records, error classification, duration, and plan correlation. `err` exposes dependency messages; audit redaction and secret handles do not sanitize them. No raw provider/config/parser output or new exception hierarchy. |
| Persistence and transport | RDS remains application state. No SQL migration or state edit is needed. ADR-014-R7 remains conditional policy for future DB transport: verify the real endpoint and certificate, including SNI through tunnels. Keep the generic TLS guard even if the pool builder becomes unused. |
| Installation configuration | `bundle_aws.py`, `contract/`, and `publication.py::validate_published_bundle` own metadata, closed Pydantic shapes, path validation, and publication parity. Remove obsolete documentation ownership in the source bundle. No new backend, root setting, secret destination, or runtime environment binding is needed. |
| Infrastructure and runtime | `platform/terraform/environments/aws/{portal,eks}`, `modules/portal/eks`, `platform/charts/shifter`, and `scripts/bootstrap/aws_rollout.py` remain owners. No resource, network policy, service account, RBAC, admission, image, or Helm-value change is needed. Preserve runtime secret references and entrypoint hydration. |
| Quality and workflow | `.github/quality-path-filters.yaml`, `_quality.yml`, `.pre-commit-config.yaml`, and ADR guards own coverage. Retain the `mcp_ops` lint/security/test lane. Remove only the deleted admin script's explicit path entry; retain shared script coverage and other ownership entries. |

There is no new HTTP controller, DTO, database repository, or application service.
Importing Django internals into MCP crosses the boundary without solving transport authorization.
Operator policy and deployment `bigrae.yaml` are different configuration contracts despite similar naming.

## Publication and documentation

Update `bundle_aws.py` and regenerate the active `published_contract/backend-bundle-contract.json` through `shifter-config contract export`.
Use `shifter-config contract check` for drift, compatibility, and registry conformance.
Removing documentation inventory does not itself change validation schemas or require a contract-version bump.
Actual incompatible schema changes follow ADR-011-R8 and require a version and migration note.

Published `backend-bundle-contract.v1.json` and `.v2.json` are immutable snapshots.
Their historical text and paths are not active capability declarations.
Do not edit snapshots to satisfy a text search; preserve `published-contract-snapshots-immutable`.

Remove the migration how-to and Cloud Map operating rule, their live links, and the obsolete coverage-manifest link.
Keep `ops/portal-eks-operations.md` as the existing AWS operator guide in the coverage entry.
The ASG rollback section is already absent; preserve current EKS rollback guidance.
Live backlinks include `docs/how-to/index.md` and `docs/technical/dev/setup.md`.

Other affected references include `mcp/ops/SECURITY.md`, `docs/technical/dev/terraform.md`, and `docs/technical/dev/adr-enforcement.md`.
Retain the TLS requirement while correcting claims that an active DB tunnel exists.
Requirement links must still target existing files after removal.

[Issue #2405](https://github.com/OpenRAE/bigrae/issues/2405) remains open and owns deletion of `scripts/handle_sd_replacement/` and its governance entries.
The helper still exists here, despite prospective wording about removal.
Deleting its operating rule here does not authorize deleting the separate quality unit or weakening security coverage.
ADR-044's compatibility statement is amended with this preflight; chart, workload, identity, and range boundaries remain in force.

Removal is semantic, not a ban on ECS, EC2, ASG, or portal text.
Range VMs, EKS node groups, unrelated target groups, Elastic Common Schema logging, historical records, and frozen contracts have independent meanings.
Retained AWS image tools reference absent `packer.yml` and `packer-promote.yml` workflows at this baseline.
Record that existing limitation without claiming dispatch works or recreating workflows here.

## Extensibility and non-goals

Keep the existing registrar dependency bundle as the test and future transport seam.
Future EKS diagnostics need deployment-owned cluster/context, namespace, workload/container, and command arguments through the owning configuration boundary.
Use Terraform outputs and existing `aws_rollout.py` cluster-access mechanics, not guessed names or ambient Kubernetes context.
`scripts/smoke-test.sh` provides command-transport precedent; its broad smoke authority is not a diagnostic authorization policy.
Do not assume fixed environment names identify a cluster or add a hard-coded tenant.

Keep EKS authentication on the existing kubeconfig exec-credential path, with verified CA and endpoint hostname.
Never render a bearer token into process arguments or disable TLS verification to reach a private endpoint.
Future management commands must enter through `/app/entrypoint.sh`; a fresh exec does not inherit secrets hydrated inside the portal process.
The operator workstation also needs its documented private API route; runner peering is not an operator access path.

Future diagnostics need explicit command/output contracts, least-privilege Kubernetes permission, bounded execution, and the same operator policy and audit wrapper.
Database diagnostics additionally need an approved network path, database identity, read-only enforcement, verified TLS, and secret-safe errors.
Changing instance filters or passing credentials in `kubectl exec` arguments does not provide those controls.
No new transport interface, generic plugin, capability registry, or configuration schema is justified for this removal.

Non-goals include cloud mutation, live session cleanup, IAM broadening, database repair, authentication changes, range-provider retirement, and the `engine.ecs` package rename.
Do not revive compatibility, substitute raw SQL for lifecycle services, or silently repair unrelated image workflows.
This preflight produces no implementation plan, public workflow record, or live support claim.

## Verification boundaries for implementation

`mcp/ops/tool-surface.test.js` drives real registration and policy through a fake server.
Update exact surfaces for all three profiles, descriptor metadata, and affected behavioral cases.
Assert removed direct and plan/execute names are absent while retained secrets, SSM, approval, and production gates still work.
Keep temporary audit paths and reset gate caches; tests must not invoke AWS, open tunnels, or write operator audit history.
Retire tests whose only subject was deleted behavior; retain generic gate, argv, fence, and error-envelope coverage.
Reuse `lib.test.js`, `policy.test.js`, `audit.test.js`, and `spawn-roundtrip.test.js` rather than a second surface inventory.

Implementation needs `npm test` and `npm run lint` in `mcp/ops`, installation publication/bundle tests, contract checks, explicit-path prose checks, and the full CI-level ADR guard.
Guardrail edits need matching ADR documentation; workflow edits also need `actionlint`.
Terraform and chart changes are unnecessary; introducing them also incurs native checks and a separate design justification.
Static checks do not establish cloud permissions, live EKS diagnostics, or replacement database access.
