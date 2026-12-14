# ADR-048: Organization administrator authority is a persisted org-scoped role, distinct from workspace roles, with a platform-superuser override

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

ADR-046-R8 deliberately left the organization/workspace tenancy layer with no
organization-wide role, and ADR-046-R12 requires a separately accepted,
service-owned authority rule before any organization mutation. This is that
separately accepted rule. Organization authority is a persisted
OrganizationMembership row with a closed org-scoped role (initially admin),
owned by the workspaces domain and reachable only through workspaces.services.
It is never derived at authorization time from a workspace role, Django
staff/groups, Django model permissions, identity-provider claims, API-token
scopes, or cloud roles; those derivations remain forbidden by ADR-046-R8/R12.
ADR-066 supersedes the former personal-organization bootstrap rule: individual
accounts have no organization or workspace, and creating a team or enterprise
default hierarchy grants no membership or role. Legacy personal-organization
seeding and backfill remain compatibility history until the S8 hard cut, not a
rule for new accounts. The single deliberate exception is a Django superuser
(is_superuser), the platform-root operator that may read and update any
organization as a platform-operator action recorded distinctly in audit;
is_staff and model permissions alone still grant nothing. Organization profile
reads and updates address the organization by its immutable public uuid, expose
a closed scalar projection, and never emit the integer primary key. Updates are
atomic: they lock the organization row, re-check live authority under the lock,
write only changed fields, and emit one strict shared.audit event carrying
changed field names and the internal organization id (never the field values) in
the same transaction, so an audit-write failure rolls the update back. A missing
organization, an organization outside the actor's authority, and insufficient
authority share one opaque outcome. Mutable profile fields are explicit typed
domain fields (name, description, support_email, support_url) with one
validation path; there is no generic settings/branding/defaults JSON, and
organization branding assets are out of scope until they have their own storage,
content-type, and CSP contract. There is no organization create/delete/transfer,
org-admin grant/revoke, or organization-wide role beyond admin in this
iteration. A business organization may have zero administrators until a
separately authorized grant operation creates an explicit membership.

## Rules

### ADR-048-R1

Organization authority is a persisted OrganizationMembership row owned by the
workspaces domain and exposed only through workspaces.services. Before the S8
hard cut its compatibility target is the Django user; at activation ADR-066
replaces that target with the stable scalar principal UUID, with uniqueness per
organization+principal and no dual runtime authority. The role remains a
database-checked closed vocabulary. No other layer imports the model or holds a
cross-layer ForeignKey to management identity persistence (ADR-001, ADR-046-R1,
ADR-066-R3).

### ADR-048-R2

Organization read and update authority is resolved only from a persisted
OrganizationMembership admin row for that organization, or from the
platform-superuser override. It is never derived from a WorkspaceRole, Django
is_staff/groups, Django model permissions, identity-provider claims, API-token
scopes, cloud roles, or cached client capabilities (ADR-046-R8/R12). The
WorkspaceOperation vocabulary and ROLE_OPERATIONS policy are not extended for
organization authority.

### ADR-048-R3

A Django superuser (is_superuser) is the sole platform-operator override: it may
read and update any organization and every such action is recorded distinctly in
audit (superuser_override). is_staff without superuser or an admin membership is
denied. The override is enforced inside workspaces.services, never as an
incidental Django-permission shortcut at the HTTP layer.

### ADR-048-R4

ADR-066 supersedes the personal-organization default and bootstrap-admin rule.
Individual accounts have no organization or workspace. Creating a team or
enterprise default organization/workspace grants no membership or role, and an
organization may have zero administrators until a separately authorized grant
operation creates an explicit OrganizationMembership. Legacy
personal-organization seeding/backfill remains compatibility behavior only until
the S8 hard cut; it is not copied into the account hierarchy. This iteration
adds no organization create/delete/transfer, no org-admin grant/revoke API, and
no organization role beyond admin.

### ADR-048-R5

The organization profile API addresses organizations by immutable public uuid
only and never emits the integer primary key. It uses the shared bearer-first
authentication chain and is session-only (a platform token principal is refused;
token access would require new exact scopes). Reads and updates use explicit DRF
serializers (no writable ModelSerializer, unknown fields rejected), the shared
error envelope, and the generated OpenAPI/TypeScript client. A missing
organization, an organization outside authority, and insufficient authority
return one opaque denial.

### ADR-048-R6

An organization profile update is atomic: it locks the organization row,
re-checks live authority under the lock, applies only supplied fields whose
value actually changed (PATCH mask; absent is unchanged, empty string clears),
and emits one strict shared.audit event in the same transaction so an
audit-write failure rolls the update back. A no-op change writes nothing and
records no audit event. Audit state carries changed field names, the internal
organization id, and the superuser_override flag only, never the field values.
Mutable fields are explicit typed domain fields; generic
settings/branding/defaults JSON and tenant-scoping the ADR-046-R7
deployment-global concerns are prohibited.

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1939`
- [Organization profile and settings preflight (#1939)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/organization-profile-settings-preflight-1939.md)
- `shifter/shifter_platform/workspaces/roles.py`
- `shifter/shifter_platform/workspaces/models/_organization.py`
- `shifter/shifter_platform/workspaces/models/_organization_membership.py`
- `shifter/shifter_platform/workspaces/services/_organization.py`
- `shifter/shifter_platform/workspaces/services/_personal.py`
- `shifter/shifter_platform/workspaces/migrations/0005_backfill_organization_admins.py`
- `shifter/shifter_platform/workspaces/api/policy_profile_views.py`
- `shifter/shifter_platform/workspaces/api/serializers.py`
- `shifter/shifter_platform/shared/api/permissions.py`
- `shifter/shifter_platform/shared/audit/vocabulary.py`
- `shifter/shifter_platform/tests/workspaces/test_policy_profiles.py`
- `shifter/shifter_platform/tests/workspaces/test_organization_admin_backfill.py`
