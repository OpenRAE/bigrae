# Operator inspection in Django admin

Issue: #3040. Status: accepted design.

## Authority

`/admin/` is a read-only inspection surface for installation operators.
A request needs a live human browser session and the
`installation.inspect_operations` action on the installation target.

The catalog marks `installation.inspect_operations` as `requires_administrator`
and not delegable. The generated OpenFGA decision is therefore
`(administrator or operator) but not (deny or excluded)`. Only the Application
Administrator and Installation Operator policies hold it. A custom policy can not
grant it, so an audit-only grant can not open the site.

The action changes the generated OpenFGA model. A new installation publishes the
changed model during install. An activated installation needs the model
transition in #2927 before it deploys this release.

The SPA bootstrap returns `can_inspect_operations` from the same action. The
**Django Admin** entry in **Administer** uses that flag. The entry is a
full-page navigation to `/admin/`.

The site checks current authority on each request. The provider login with MFA
receives anonymous requests. `CTFAccountBoundaryMiddleware` keeps temporary CTF
accounts out. Signed-in users without the action receive a redirect to the
provider login and no admin page. Bearer credentials receive the same result.

## Model inventory

| Models | Read decision and purpose |
| --- | --- |
| Engine `Range`, `SubnetAllocation` | Site action. Show range IDs, lifecycle state, backend, placement, allocation IDs, CIDRs, and timestamps. |
| Engine `CapacityDeclaration`, `CapacityAssessment`, `CapacityReservation`, `CapacityDraw` | Site action. Show event and request IDs, capacity windows, outcomes, units, totals, and release state. |
| CTF `CTFEvent`, `CTFChallenge`, `CTFBracket`, `CTFTeam`, `CTFScheduledTask` | Site action. Show event timing, lifecycle and scoring setup, cohorts, and scheduled work status. |
| Django user and `UserProfile` | `installation.manage_principals`, after site admission. |
| `WorkspaceInvitation`, `WorkspaceQuotaPolicy` | The workspace actions, with scope filtering before counts, pagination, and object lookup. |
| `ApiToken` | `installation.revoke_personal_tokens`, the action of the SPA token administration. |

The CTF views use the default soft-delete manager.
The CTF organizer surface owns participants, submissions, awards, files,
registration requests, and messages. The CMS surfaces own content and assets.
**Administer > Audit** owns the audit ledger. Nothing writes `ActivityLog`, so
the site does not show it.

## Components

```mermaid
flowchart LR
    Browser[Operator browser] -->|HTTPS session cookie| Ingress[Portal ingress]
    Ingress --> MW[Session and CTF boundary middleware]
    MW --> Site[PolicyAdminSite admin_view]
    Site -->|has_permission| Gate[Site admission]
    Gate -->|installation.inspect_operations check| FGA[(OpenFGA)]
    Site --> MA[Read-only model admins]
    MA -->|per-model action check| FGA
    MA -->|allowlisted fields| DB[(PostgreSQL)]
    Compose[config.policy_admin_site] -.->|registers| MA
    Engine[engine.services] -.->|registrations| Compose
    CTF[ctf.services] -.->|registrations| Compose
```

`config.policy_admin_site` is the composition root. Each domain returns its
model and admin pairs through its public service facade. `config` does not
import domain models. `PolicyReadOnlyAdmin` in `shared.admin_policy` holds the
shared read-only controls. `INSTALLED_APPS` uses `SimpleAdminConfig`, so no
module registers on the default `admin.site`.

## Data flow

```mermaid
flowchart LR
    subgraph Internet[Untrusted network]
        Op[Operator]
        Other[Other user]
    end
    subgraph Portal[Portal process trust boundary]
        Auth[P1 Resolve session credential]
        Admit[P2 Site admission]
        View[P3 Render allowlisted record]
    end
    subgraph Data[Data trust boundary]
        Policy[(D1 OpenFGA relationships)]
        Records[(D2 Engine and CTF tables)]
    end
    Op -->|F1 GET /admin/... with session| Auth
    Other -->|F2 GET /admin/... with or without session| Auth
    Auth -->|F3 CredentialContext| Admit
    Admit -->|F4 check principal, action, installation| Policy
    Policy -->|F5 allowed or denied| Admit
    Admit -->|F6 denied: redirect to provider login| Other
    Admit -->|F7 admitted request| View
    View -->|F8 select allowlisted columns| Records
    View -->|F9 read-only HTML| Op
```

## Security controls

| Threat | Control | Verification |
| --- | --- | --- |
| A signed-in non-operator opens `/admin/` | Site admission checks `installation.inspect_operations`, an administrator-only action, once on each request | Mounted-route tests for a lease-only principal and for revoked policy |
| An unauthenticated or temporary account opens `/admin/` | Provider login redirect, `CTFAccountBoundaryMiddleware` | Mounted-route tests |
| A bearer token opens `/admin/` | Site admission requires a session credential | Unit test |
| An admin write changes a record outside the owning service | Add, change, delete, and bulk actions are off | Mounted-route POST tests |
| A view shows a secret | Explicit field and column allowlists. No flag, answer, solution, invite code, password override, claim token, credential field, raw configuration, or error body | Rendering tests on list and detail pages |
| A URL filter on a hidden field leaks its value through counts | `lookup_allowed` accepts only the `list_filter` fields | Unit test |
| Stock admin routes bypass the read-only boundary | Password change, object redirect, autocomplete, history, and the recent-actions panel are closed | Mounted-route tests |
| A policy evaluator outage opens access | Each check fails closed and logs a bounded message | Unit test |

Residual risk: an operator sees installation-wide operational metadata,
including event names, network allocations, and capacity records. Only the
installation administrator and operator relations hold that authority.

## Contract evidence

`tests/contracts/identity_authorization_surfaces.json` lists each registered
model. The OpenAPI contract adds the `can_inspect_operations` bootstrap flag and
the new action to the credential scope enumerations. The
[CTF reference](../technical/shifter_platform/ctf.md) and the
[account administration reference](../technical/shifter_platform/account-administration.md)
describe the mounted behavior.
