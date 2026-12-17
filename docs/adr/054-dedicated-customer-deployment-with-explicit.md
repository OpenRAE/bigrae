# ADR-054: Dedicated-customer deployment with explicit internal authority

## Status

Superseded.

## Scope

`repository`

## Decision

The first BigRAE SaaS release on GCP is operated as one customer security and
administration boundary per deployment. Unrelated customers do not share its
product control plane, PostgreSQL authority, runtime secret authority, or
product workload identities. Organizations and workspaces remain internal
authorization scopes rather than customer-isolation boundaries, and dedicated
deployment never flattens organization, workspace, event, participant,
application-operator, cloud-operator, or external-client authority.
Deployment-local services own admission, policy, validation, persistence,
lifecycle effects, secrets, audit, and effect results; external clients act only
through the versioned public API and never become a second effect owner.
ADR-051's event workspace binding is a staged migration: the current pre-#2048
model remains deployment-global with event-native authorization; the
post-migration model becomes operative only after every event is
deterministically backfilled, unresolved mappings fail closed, the schema
requires one immutable workspace_id, and supported creation persists the binding
through workspaces.services. The binding proves tenant confinement only and
never grants event participation or authority. Effective configuration, IAM,
datastore, secret, network, and evidence controls prove the deployment boundary;
names and labels do not. Dependency loss never invents authority or an
unobserved successful effect.

## Rules

### ADR-054-R1

One BigRAE deployment is one customer boundary. Unrelated customers do not share
its product control plane, PostgreSQL authority, runtime secret authority, or
product workload identities. A provider project, organization row, workspace,
hostname, tag, or label alone is not proof of that boundary.

### ADR-054-R2

Organization, workspace, event, participant, application-operator,
cloud-operator, and external-client authority remain distinct and compose only
at their owning service boundaries. No role, identity claim, token scope,
selected client context, source label, or external capability implies another
authority.

### ADR-054-R3

Before #2048's activation migration, CTF events, teams, and participants use the
deployment-global model governed by event-native authority. The migration point
is the first deployed schema and application release that backfills every event
to its creator's personal workspace, rejects an unresolved backfill, makes the
binding required, and routes supported new-event creation through
workspaces.services. After activation each event carries one immutable internal
workspace_id; the binding proves tenant confinement only and never grants event
participation, ownership, delegation, range access, organization authority, or
secret access.

### ADR-054-R4

Deployment-local services remain authoritative for authentication admission,
authorization, validation, persistence, lifecycle effects, secrets, audit, and
result application. External clients use the versioned public API and obtain
only the intersection of live actor authority, exact token scope when
applicable, object policy, and current lifecycle. They cannot submit an
authority source, bypass local admission, write domain tables, receive product
workload credentials, or become the owner of a cloud effect.

### ADR-054-R5

GCP IAM, datastore, secret, network, and evidence ownership is explicit and
least-privilege. Effective identities and denied paths, rather than names or
labels, prove isolation. Product workloads, development runners, participant
guests, external clients, application operators, and cloud operators remain
separate trust domains.

### ADR-054-R6

Dependency loss never creates permission or asserts an unobserved effect. Each
dependency has fail-closed or explicitly degraded behavior; durable operation
state and reconciliation distinguish accepted, running, failed, indeterminate,
and completed work. IdP, datastore, cache, registry, secret, audit, model, and
provider outages never authorize a broader fallback.

### ADR-054-R7

Release evidence includes session/token parity, revoked authority, cross-event
denial, event-binding migration, remote-access revocation, audited platform
override, effective IAM and network denied paths, and dependency-failure tests
against the real owning boundaries. Documentary assertions and labels do not
substitute for runtime or migration proof.

## Interface contract

```json
{
  "kind": "dedicated-customer-authority/v1",
  "deployment": {
    "customer_count": 1,
    "unrelated_customer_shared_control_plane": false,
    "isolation_proof": "effective-config-identity-network-data-secret-evidence"
  },
  "authorities": {
    "composition": "owning-service-boundaries",
    "workspace_membership_grants_event_authority": false,
    "external_client_effect_ownership": false,
    "scopes": [
      "deployment-customer",
      "organization",
      "workspace",
      "event",
      "participant",
      "application-operator",
      "cloud-operator",
      "external-client"
    ]
  },
  "event_transition": {
    "pre_migration": "deployment-global-event-records",
    "activation": "issue-2048-required-backfill-and-schema",
    "post_migration": "required-immutable-workspace-binding",
    "unresolved_backfill": "fail-closed",
    "event_authority": "event-native-before-and-after"
  },
  "ownership": {
    "api_services": "versioned-api-to-domain-service-facades",
    "iam": "deployment-operator-provider-policy",
    "datastore": "domain-owned-postgresql",
    "secrets": "deployment-local-secret-authority",
    "network": "platform-and-range-infrastructure",
    "evidence": "shared-audit-and-provider-observations"
  },
  "outages": {
    "identity_provider": "deny-new-idp-session",
    "datastore": "deny-state-dependent-admission",
    "registry": "deny-new-acquisition-without-validated-local-state",
    "secret_store": "deny-secret-dependent-effect",
    "model_provider": "fail-dependent-capability-without-authority-change",
    "provider_api": "retain-failed-or-indeterminate-truth",
    "audit": "strict-mutation-fails-or-degraded-state-visible"
  },
  "verification": [
    "session-token-parity",
    "revoked-authority",
    "cross-event-denial",
    "event-binding-migration",
    "remote-access-revocation",
    "audited-platform-override",
    "effective-iam-network-denial",
    "dependency-outage-behavior"
  ]
}
```

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/2081`
- `https://github.com/Brad-Edwards/bigrae/issues/2080`
- `docs/architecture/dedicated-customer-deployment-authority.md`
- [BigRAE Dedicated-Customer Authority Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/bigrae-dedicated-customer-authority-preflight-2081.md)
- `docs/adr/index.yaml`
- `shifter/installation/schema.py`
- `shifter/installation/loader.py`
- `shifter/shifter_platform/workspaces/services`
- `shifter/shifter_platform/ctf/services/authorization.py`
- `shifter/shifter_platform/shared/api_tokens/authentication.py`
- `shifter/shifter_platform/shared/audit`
- `platform/terraform/gcp/modules/portal/iam`
- `platform/terraform/gcp/modules/portal/secrets`
- `platform/terraform/gcp/modules/portal/vpc`
- `platform/terraform/gcp/modules/range/vpc`
- `scripts/adr_guard/_guard/checks/adr_registry.py`
- `scripts/adr_guard/tests/test_adr_guard.py`
