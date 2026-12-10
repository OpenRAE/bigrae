# Account administration operation inventory (#2317)

This inventory records S4 preparation under ADR-066. It compares the baseline
v1 contract with the service, API, browser, and other paths prepared in #2317.
The tables describe those paths at the end of S4. At that point,
`config.account_admin_urls` exercised the prepared paths outside production.

The production router and navigation excluded `AccountAdministrationEntry`
and `PlatformAdministrationPage`. Prepared paths used credentials derived from
admission. Facts, flags, and interface hints supplied no policy grants.
Public principal and hierarchy inputs used UUIDs. The existing v1 user ID and
request correlation contracts stayed in effect.

The [scope clarification](https://github.com/Brad-Edwards/bigrae/issues/2317#issuecomment-5825481291)
assigned production activation to #2321.

The [#3041 preflight](#workspace-invitation-acceptance-preflight-3041) records
the change to the live invitation acceptance binding.

| Baseline methods / behavior | Prepared operation and registered gate | Enforcement and behavioral evidence |
| --- | --- | --- |
| Workspace context; administrable organizations GET | `/accounts/context/`, `/accounts/`, `/accounts/current/`; account.read and exact subdivision reads | `_policy_context`, `_account_policy_admin`, `_account_policy_reads`; account-policy, profile and prepared-route tests. Individual presentation has no subdivision selector; service identities do not impersonate a contact. |
| Organization detail GET/PATCH | `/accounts/{account}/organizations/{organization}/`; organization.read/update | `_policy_profiles`, `policy_profile_views`; profile and prepared-route tests preserve exact parent, validation and PATCH mask. Browser account-page tests exercise selection and mask. |
| Workspace collection GET/POST, detail GET/PATCH | Account/org workspace list/search/create/detail plus `/workspaces/{uuid}/rename/`; workspace.read/update, organization.manage_workspaces | `_account_policy_reads`, `_account_policy_admin`, `_account_policy_lifecycle`; account-policy service/API, lifecycle and profile tests cover authorized counts, search, archived discovery, siblings, ceilings, defaults and strict audit. |
| Workspace archive/restore POST | Same paths; workspace.archive/restore | Incumbent locked lifecycle writers through policy commands. Defaults and personal compatibility protection remain; archival does not delete ranges. `test_account_policy_admin.py`, `test_lifecycle.py`. |
| Workspace owner transfer POST | Same path, principal source/destination UUIDs; workspace.transfer | `_policy_memberships`; multiowner facts, destination membership, last-owner and audit rollback tests. Owner add/remove are also prepared. No role/policy grant accompanies ownership. |
| Workspace self membership GET and leave POST | Same path families; workspace.read and separately registered workspace.leave | `_policy_memberships`, `policy_membership_views`; self query takes no subject, leave cannot abandon the last owner. Principal membership tests. |
| Workspace roster GET/POST, remove POST, role POST | Principal roster GET/POST/DELETE. Role authoring is replaced by scoped policy/group assignment, not stored membership roles | workspace.manage_members; `_policy_memberships` tests human/service, empty-role facts, ceiling denial, owner protection, quota and strict rollback. The integer-user compatibility transfer delegates to principal ownership facts without editing legacy roles. Old user-role mutation is not mounted in the prepared URLConf. |
| Workspace invitation GET/POST, resend/revoke POST | Same path families; workspace.manage_invitations | `_policy_invitations` reuses signature/generation/delivery/rate/quota/status writers. Invitation and browser panel tests cover rotation, revoke, sibling denial, exact verified binding/current inviter and replay. Principal provenance constraints forbid partial/mixed rows. |
| Workspace quota GET, egress PUT | Same path families plus quota-policy PUT; workspace.read/manage_quota/manage_egress | `_policy_profiles`, `_account_policy_quota`; incumbent projection and locked writers. Policy profile/quota/egress service/API tests and prepared browser limits. Egress remains a provisioning selection, not retrofit enforcement. |
| Authorization/predefined catalogs GET | Existing catalog paths, same central catalog | `authorization_views`; catalog/model/surface tests. No copied action list or evaluator. |
| Groups and policies GET/POST | Existing workspace paths, generalized installation/account/org paths; matching manage_authorization | Existing `_authorization_policy` and `_authorization_scoped_api`; account/scoped authorization API and browser tests preserve exact ancestry and authority-before-count. |
| Group membership, policy assignment/actions, direct/predefined assignment POST | Same journal adapters generalized to every concrete scope | Matching manage/delegate_authorization plus native action/descendant proof; existing delegation, policy journal, native conformance and released OpenFGA tests. Frozen idempotency, uncertainty and current-authority recovery remain. |
| Authorization operation GET/POST reconciliation | Same scope's journal read/reconcile | Existing operation services and browser operation status/retry controls. No new mutation workflow or implicit retry. |
| Users collection/detail GET and search/filter/page | Same paths; installation.manage_principals | `management.admin_services`, `PolicyAdminUser*View`; lifecycle/policy and composition tests authorize before search/count/lookup. No staff/superuser/model-permission veto. |
| User lifecycle/set-active/delete POST | Same paths; installation.manage_principals | Existing locked `management.lifecycle`; policy-lifecycle tests retain temporary-account, recovery and lifecycle invariants. Prepared hints are advisory and include the durable principal UUID. |
| User reset-password POST | Same path; installation.manage_principals | Existing password-reset delivery and throttling; policy lifecycle/reset tests. A service administrator never receives the human's password. |
| User grant-organizer POST | Same path with a concrete account/org/workspace and idempotency key | Root manage_principals plus scoped create_event delegation/journal. `api_account_administration`; journal API tests and scoped browser mutation reuse. No Django global-group mutation or creator impersonation. |
| User transfer-ownership POST | Same path and bounded summary; installation.manage_principals plus workspace.transfer / range.transfer_ownership | `_policy_offboarding` composes tenancy and Engine public services. Offboarding/composition tests verify inactive source, active/member destination, blocked outcomes, projection drift and no fabricated membership/grants. Effects are per-resource. |
| Global audit collection/detail GET, filter/search | Same paths; installation.read_audit | Existing authorized audit service and PolicyAuditLogViewSet plus AuditPage; audit policy/store/browser suites. Historical evidence stays installation-wide. No export/download operation exists in this baseline inventory. |
| Lease settings GET, tenant/group PUT and reset POST (five operations) | Same paths; installation.manage_lease_policy | Prepared policy subclasses invoke existing revision-aware locked lease writers. `test_policy_lease_admin.py` and runtime lease suite cover service authority, ceiling and validation. Customer quota never grants deployment lease authority. |
| Range-scoping collection GET and range workspace POST | Same paths; workspace.manage_range_scope in persisted source and requested destination | CMS `_policy_range_scope`, tenancy proofs and Engine CAS. Tests move all ancestry/reservations together, move back, reject destination policy/quota, preserve immutable aggregates, discover archived sources and roll back strict audit failures. Browser confirmation uses public correlation/destination UUIDs. |
| Personal/service credentials and privileged revoke | Existing credential API plus prepared administrator personal list/revoke | Incumbent #2316 services and ceremonies; exact installation actions, credential policy/native admission tests and `test_policy_token_admin.py`. Full administrator excludes own personal-token use; owner-session issuance/rotation still requires its separate action and ceremony. |

## Non-API paths

| Path | Prepared behavior and evidence |
| --- | --- |
| Django User/UserProfile admin add/change/delete/bulk | `PolicyUserAdmin`, `PolicyUserProfileAdmin`, `PolicyAdminSite` are dormant. Reads use policy. Direct writes are disabled; canonical profile/lifecycle/reset commands retain supported operations. Provider binding, recovery state, password, flags and authority cannot be edited as ordinary metadata. Policy admin tests cover each write hook and admission without staff flags. |
| Workspace quota/invitation admin | Dormant `PolicyWorkspaceQuotaAdmin` / `PolicyWorkspaceInvitationAdmin` filter the complete policy-visible queryset before Django counts/pages; all writes/bulk actions disabled in favor of canonical commands. Legacy registrations stay live only until S8. |
| Audit/activity admin | Dormant immutable policy reads; no add/change/delete or bulk mutation. Historical rows are installation-only. |
| Login invitation staging/callback | S4 retained signed-token staging and prepared a policy callback. The [#3041 acceptance preflight](#workspace-invitation-acceptance-preflight-3041) records how startup binds that callback. |
| Legacy browser paths | Existing shell serves the current SPA. Prepared account/platform components reuse apiFetch, same-origin session/CSRF and TanStack Query. No production route/nav swap or new browser-storage credential path. Account/scope panel, range confirmation and platform identity tests cover prepared interactions. |
| Management commands/utilities | No retained production administrative command grants policy, edits account ancestry or performs lifecycle deletion. `delete_user` now requires both the explicit test-run marker and test environment before any lookup, and is not wired to the prepared admin site/API. Identity onboarding remains with the existing admission/proof services. |
| Count, search, pagination, export/download | Authorized collections are filtered before count/page; queries are bounded. The baseline administer/audit/workspace inventory exposes no export/download. Credential one-time delivery and range access downloads remain under their incumbent dedicated services and ceremonies. |

## Acceptance mapping

- [x] Customer/sibling isolation in prepared direct services, routed test API,
  collection/search/detail/create/update and browser scope selection:
  `_account_policy_admin`, `_account_policy_reads`, `_policy_profiles` and their
  service/API/browser tests.
- [x] Human/service parity for prepared platform, identity, policy, quota, lease,
  audit and credential administration, preserving owner-session ceremonies:
  policy lifecycle, credential, lease, composition and released-provider suites.
- [x] Delegated credential ceiling, ancestor proof, sibling/higher scope and
  revocation denial: existing native policy/delegation journal suites plus
  released-server hierarchy discovery using the declared administrator ceiling.
- [x] Source/destination authority and consistent affected ownership/scope:
  `_policy_offboarding`, `_policy_range_scope`, tenancy membership/owner writers,
  Engine expected-owner/ancestry CAS and quota reservation tests. Offboarding carries the original departing user through enumeration and each locked writer; named active-range collisions remain bounded blocked outcomes. Terminal status convergence locks and rereads the persisted range binding before quota release.
- [x] Baseline operation and non-API mapping: the method inventory and tables
  above, derived prepared OpenAPI/client, dormant routes and admin registrations.

#2321 scheduled production activation with the final account mapping and
authority cutover. S4 had no mixed-authority rollout. The scope clarification
allowed #2317 to close once its preparation was reviewed and merged.

## Workspace invitation acceptance preflight (#3041)

Production mounts the policy invitation routes under `/api/v1/account-workspaces/`.
The login receiver dispatches through the shared invitation handoff.
Before #3041, `WorkspacesConfig.ready()` bound the role-based callback.
The [S8 cutover](integrated-identity-cutover-preflight-2321.md) and
[ADR-066](../adr/066-account-principal-resource-scope.md) select principal policy.
Issue #3041 completes that binding for workspace invitation acceptance.
The [workspace invitation reference](../technical/shifter_platform/workspace-member-invitations.md)
specifies the acceptance contract.

### Ownership and data flow

```text
Browser -- fragment token in same-origin POST --> Workspaces staging
Workspaces staging -- invitation UUID + generation --> session
Identity provider -- verified issuer, subject, email --> Config login
Session and fresh request evidence --> Config login receiver
Config receiver --> shared handoff --> Workspaces adapter and policy service
Workspaces policy service <--> principal directory and authorization ports
Workspaces policy service --> SQL invitation, membership, quota and audit
Workspace UUID or bounded failure --> Config receiver --> session outcome
```

The browser crosses the staging boundary with a signed, expiring credential.
CSRF, origin, and rate-limit controls protect the exchange.
The provider adapters bind the verified issuer and subject to the human principal.
Only fresh request evidence reaches the login receiver.
The staged session claim selects the invitation and its generation. Reject
malformed claims and missing provider evidence with the same bounded failure.

The login receiver uses the shared handoff for workspace acceptance.
`WorkspacesConfig.ready()` binds
`policy_accept_workspace_invitation_command` in `workspaces/invitation_adapter.py`.
The callback uses `configured_authorization_provider` from `shared/authorization/port.py`.

The shared command carries the login user, `VerifiedIdentity`, the two UUIDs,
and the existing request audit fields. Workspaces derives the audit actor.
The handoff returns a workspace UUID or a bounded error.

Remove the role-based callback, acceptance service, and acceptance-only helpers
and exports. Keep token, delivery, and membership helpers with live callers.
The retired role-based administration URL configuration stays outside the live
route tree. Its broader cleanup is outside this acceptance design.

In `config/workspace_invitation_auth.py`, check that both staged UUID values
are strings before parsing them. Pop the staged claim before dispatch. Record
`membership_exists` only for an eligible recipient of a valid invitation with
an existing membership.
Map other failures to `invitation_invalid` and keep the allowed continuation.

Use the existing logger and `get_request_id` from `shared/audit` for unexpected
failures in the login receiver. This covers provider construction and unexpected
SQL or audit failures that reach the receiver. Log a fixed message and the
request ID. Keep raw tokens, provider evidence, and exception text out of logs
and session outcomes.

### Acceptance and commit

Reuse `hierarchy_target_scope` in `workspaces/services/_account.py` to resolve
account and organization ancestry from SQL. Use `resolve_verified_principal`
and `principal_for_user` from `shared/principal_port.py` to compare the
principal from the exact provider issuer and subject with the login principal.
Use the existing email normalization in `workspaces/services/_invitations.py`.
The verified email must match the invitation.

Use `shared/auth.py::is_temporary_ctf_account` to reject a temporary recipient.
In the Django user query for conflicting accounts, use the same durable marker.
Reuse the `exclude(profile__is_ctf_account=True)` filter from `config/oidc.py`.
Also exclude the login user before the existence check. An active account
without a profile still counts as a conflict.

Use `resolve_principal_uuid` from the directory port to resolve the recorded
inviter as an active human or service principal.
Check its current `workspace.manage_invitations` permission on that exact
workspace and SQL scope. Limit the policy request to this action and target.

The stored inviter UUID is the durable reference. Use the existing
`AuthorizationRequest` with an exact-action `CredentialCeiling`, which limits
the policy check to the invitation's stored effect. Deny when identity,
ancestry, or policy is unavailable. Use the configured OpenFGA provider
before taking SQL locks.

If the provider returns `DecisionKind.EVALUATOR_ERROR`, log the fixed reason
`evaluator_unavailable` and the `RequestAudit` request ID in the policy service.
Return the same bounded invitation error as a regular denial. The directory
port reports missing and unavailable identities with the same exception type.
Preserve that bounded denial without logging the directory exception.

Catch the expected directory and domain errors at their boundaries. Let
unexpected failures reach the login receiver after rollback.

The inviter supplies authorization. The recipient supplies audit attribution.
Pass the acting principal UUID and `RequestAudit` to the locked membership
writer in `workspaces/services/_policy_memberships.py`. Its administration
caller supplies the administrator's principal UUID. Adapt the existing
`MembershipAuditContext` and strict invitation audit helper for invitation
and quota records. Use a principal UUID for audit attribution.

In one SQL transaction, use `_locked_scope` to lock the workspace before the
invitation. Recheck ancestry, workspace eligibility, and the invitation's email,
inviter UUID, generation, expiry, and current state. Recheck the exact provider
binding, the recipient's active principal and account eligibility, and the
inviter's active principal through local directory reads after taking the locks.
Read current account origin from SQL for this recheck.

Use the existing locked membership writer and seat quota. Commit one role-free
membership fact, invitation consumption, and strict audit records together.
Set `accepted_by_principal_uuid` to the recipient and `accepted_at` to the
acceptance time. A hard quota rejection uses `raise_member_seats_exhausted`
in `workspaces/services/_memberships.py` to record evidence after rollback.

Check for a membership by principal UUID or by the exact logged-in user ID.
The role-based acceptor could leave a user-keyed membership after S8. Treat
either row as `membership_exists` and leave the invitation unconsumed.

Policy membership commands exclude user-keyed rows. Seat quota still counts
them. The `identity_cutover` command exits early after activation. Workspaces
data reconciliation for any remaining rows needs a separate change. The
acceptor leaves each row and its seat count intact.

The SQL lock serializes workspace mutations. The OpenFGA check and the SQL commit
have separate consistency boundaries. A policy change after the check can race
the commit. Local admission rechecks narrow the window for identity changes.
They do not lock the directory for the duration of the write.

### Invitations issued before the cutover

The S8 membership conversion excludes invitation rows. Legacy invitations have
a role and no principal inviter. Staging and acceptance both require an empty
role and a non-null inviter principal UUID. The staging lookup rejects legacy
rows with the existing invalid outcome. The acceptor also rejects earlier
staged claims for these rows. Policy resend and revoke continue to exclude them.

An expired legacy row can still occupy the unique workspace and email slot
until revoked.

An authorized caller can issue a replacement for the same workspace and
normalized email. Under the workspace lock, retire the matching unaccepted and
unrevoked legacy row. Lock that row, rotate its generation, and mark it revoked.
Write a strict cancellation audit with the current principal and request.
Issue a new invitation under the same authorization and in the same SQL
transaction.

The new row has a fresh UUID and generation and uses the existing
post-commit delivery path. A failure before commit restores both rows to their
prior state. Preserve accepted and revoked history. Preserve the duplicate
response for an outstanding principal-policy invitation.

This reuses the supported issue operation and the existing state and audit
contracts. It avoids a data migration and makes retirement part of a deliberate
reissue. A recipient with a legacy token needs a new invitation from a currently
authorized administrator. No legacy role or inferred inviter enters acceptance.

### Verification

Verify startup and the dependency direction through
`workspaces/apps.py`, `workspaces/invitation_adapter.py`,
`shared/workspace_invitation_handoff.py`, and `config/workspace_invitation_auth.py`.
Check service references and exports for one remaining acceptance implementation.
Use the repository ADR guard and the existing `.importlinter` rules.
The change uses the existing composition port, action catalog, and policy model.

Use the current invitation, policy, login, and PostgreSQL test files in
`shifter/shifter_platform/tests` as the verification surfaces.
Move acceptance and replay coverage to the policy fixtures or startup-bound
handoff. Keep tests for signing, staging, delivery, and administration that
still exercise retained code.

Use the migrated SQLite schema for the focused login and invitation tests.
Run the PostgreSQL concurrency cases separately against PostgreSQL.
Login tests that create immutable provider bindings use transaction rollback
for isolation. The fixture executes the normal post-commit delivery callback.

Exercise generation and expiry changes after the provider decision begins.
Check the request ID in the formatted console warning for each failure path.

| Surface | Expected evidence |
| --- | --- |
| `config/test_workspace_invitation_auth.py` and `workspaces/test_invitation_public_flow.py` | Both provider adapters furnish fresh evidence after principal binding. The login receiver reaches the startup-bound policy service. Successful acceptance writes a principal membership. Malformed session UUID types, missing evidence, and ineligible recipients let login complete. The receiver clears the staged claim and records `invitation_invalid`. The browser flow retains CSRF, the two UUID session values, and the allowed continuation. |
| `workspaces/test_policy_invitations.py` and `workspaces/test_invitations.py` | Wrong issuer or subject, ambiguous email, temporary accounts, inactive principals, wrong scope, denied policy, and unavailable policy fail closed. Verify that temporary email matches cannot hide an eligible conflicting account. Check the existing-member outcome for both principal-keyed and user-keyed rows. Verify the hard seat limit. Check principal attribution and rollback on strict audit failure. Verify fixed, request-correlated logs for evaluator errors. |
| `workspaces/test_policy_invitations.py` | Staging and login reject legacy tokens and previously staged legacy claims. Replacement of a current or expired legacy row revokes its old generation. An unauthorized caller cannot retire it. A write or audit failure rolls back retirement and replacement. Accepted history and current policy rows retain their existing behavior. |
| `workspaces/test_invitation_concurrency_postgres.py` | Two concurrent acceptances through the policy path produce one principal membership and one consumption. Replay and an earlier generation cannot add a membership. Concurrent replacement requests produce one current invitation. |

During implementation, verify that the tests fail if the inviter policy check,
exact provider binding, or invitation generation check is removed.
The latest [issue acceptance proof](https://github.com/OpenRAE/bigrae/issues/3041#issuecomment-7571074578)
also requires successful Ground Control schema validation.
