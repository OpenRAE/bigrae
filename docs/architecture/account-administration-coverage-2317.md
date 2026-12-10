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

The old acceptor checked activity, temporary account status, and verified email.
It used the stored role to create a user-keyed membership.
It omitted the exact directory binding comparison and the inviter policy check.
The prepared S8 service already made both checks and wrote a role-free
principal membership. Use that service as the sole acceptor so a legacy role
cannot supply authority after the cutover.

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

Directory binding validates all incoming callbacks before assigning any of them.
Repeated registration of the same callbacks is safe. Omitting an optional
callback preserves its earlier binding.

The staged session claim selects the invitation and its generation. Reject
malformed claims and missing provider evidence with the same bounded failure.

The login receiver uses the shared handoff for workspace acceptance.
`WorkspacesConfig.ready()` binds
`policy_accept_workspace_invitation_command` in `workspaces/invitation_adapter.py`.
The callback uses `configured_authorization_provider` from `shared/authorization/port.py`.

The shared command carries the login user, `VerifiedIdentity`, the typed
invitation claim, and the `RequestAudit` from authentication composition.
Workspaces derives the audit actor from the verified recipient.
The handoff returns a workspace UUID or a bounded error.

| Owner | Contract and reuse |
| --- | --- |
| Authentication composition | `config/apps.py` registers one `user_logged_in` receiver with a stable dispatch UID. `config/oidc.py` and `config/identity_platform.py` attach `shared/verified_identity.py::VerifiedIdentity` after successful provider authentication and principal binding. Local and test logins can authenticate without evidence and cannot redeem an invitation through that path. |
| Shared handoff | `shared/workspace_invitation_handoff.py` owns the command, session keys, callback protocol, and boundary error. Binding the same callable again is safe. A different callable or dispatch before binding raises a composition error. The port has no domain import. |
| Workspace composition | `workspaces/invitation_adapter.py` passes the shared `WorkspaceInvitationClaim` and `RequestAudit` to the policy service. It supplies the configured provider and maps invitation and membership errors to the handoff error. The request audit fields supply request context. |
| Directory and policy | `management/apps.py` binds the SQL directory via `shared/principal_port.py`. `config/apps.py` binds the factory from `config/openfga_authorization.py` via `shared/authorization/port.py`. Reuse the registered action in `shared/authorization/catalog.py`; acceptance issues a read-only check. |
| Staging and delivery | `workspaces/public_views.py` uses `shared/rate_limit.py::consume_fixed_window` and calls `stage_workspace_invitation_token`. `_invitations.py` owns signing, claim validation, normalization, and strict invitation audit. `_invitation_delivery.py` owns generation-fenced email delivery. |

This uses the existing ADR-001 and ADR-046 dependency rules in
`.importlinter` and `scripts/check_layer_imports/layer_imports.yaml`.
Config calls the shared port. Workspaces calls the directory port and
receives the provider through the adapter. These connections need no rule or
policy-model change.

Remove the role-based callback, acceptance service, and acceptance-only helpers
and exports. Keep token, delivery, and membership helpers with live callers.
In `_memberships.py`, remove the insertion mode that only the old acceptor
used. Preserve the idempotent direct-add behavior.
Retire the role-based list, issue, resend, and revoke services and their
unmounted invitation routes. Policy administration creates links that the
single acceptance service can redeem.

The shared `WorkspaceInvitationClaim` reads and writes the staged session value.
Forced logout preserves only a valid claim. The login receiver pops the staged
value before parsing and dispatch. Record
`membership_exists` only for an eligible recipient of a valid invitation with
an existing membership.
Map other failures to `invitation_invalid` and keep the allowed continuation.

The landing page loads the fragment exchange script even when it renders
an earlier outcome. A new token takes precedence and starts a fresh exchange.
An explicitly empty token fails validation. HEAD requests leave continuations
and outcomes available for the browser's GET. Staging uses the shared
production admission cache for its limit by request source.

Use the existing logger and `request_audit` from `shared/audit` for unexpected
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

The shared email helper lowercases the local part and uses the existing
`idna` library for IDNA2008 domain encoding. Sign-in rules, stored invitations,
delivery, recipient comparisons, and removal lookups use this representation.
Lookups also recognize the Unicode form of a domain in historical rows.
The delivery test distinguishes Unicode domains that full-address case folding
would merge.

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
the policy check to the invitation's exact action and workspace target.
Issue authorizes the caller with its live credential and ceiling. Resend
authorizes the caller and checks the stored inviter's current permission.
Acceptance uses the same inviter check. If the original inviter is no longer
active or authorized, an administrator must revoke the invitation and issue
a new one.

The invitation has no issuing credential reference. Revoking the original
credential alone does not revoke the invitation while its inviter retains
permission. Deny when identity, ancestry, or policy is unavailable.
Use the configured OpenFGA provider before taking SQL locks.

If the provider returns `DecisionKind.EVALUATOR_ERROR`, log the fixed reason
`evaluator_unavailable` in the policy service. Use
`shared/audit/attribution.py::accepted_request_id` for the request ID.
On acceptance, return the same bounded error as a regular denial.
On resend, report that authorization is unavailable.

The directory
port reports missing and unavailable identities with the same exception type.
Preserve that bounded denial without logging the directory exception.
Ordinary denials and malformed claims produce no invitation warning.

Catch the expected directory and domain errors at their boundaries. Let
unexpected failures reach the login receiver after rollback.

The inviter supplies authorization. The recipient supplies audit attribution.
Pass the acting principal UUID and `RequestAudit` to the locked membership
writer in `workspaces/services/_policy_memberships.py`. Its administration
caller supplies the administrator's principal UUID. Adapt the existing
`MembershipAuditContext` and strict invitation audit helper for invitation
and quota records. Use a principal UUID for audit attribution.

In one SQL transaction, use `_locked_scope` to lock the workspace before the
invitation. Reject archived or protected personal workspaces.
Recheck ancestry and the invitation's email,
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
either row as `membership_exists`. Consume the eligible invitation and
commit the strict invitation audit before returning this outcome.

Membership removal and leave lock the same workspace. The transaction revokes
open invitations addressed to the member's current email and records the
revocation in the audit log. It also stores the latest open invitation ID for
the removed principal in that workspace. Acceptance rejects earlier issue IDs
for that principal even if the principal's email changes.

The regression test changes the same principal's email to match an older,
still-open invitation. It checks rejection and then accepts a fresh invitation.
It covers administrator removal and self-leave.

Policy membership commands exclude user-keyed rows. Seat quota still counts
them. The `identity_cutover` command exits early after activation. Workspaces
data reconciliation for any remaining rows needs a separate change. The
acceptor leaves each row and its seat count intact.

The SQL lock serializes workspace mutations. The OpenFGA check and the SQL commit
have separate consistency boundaries. A denial observed by the check blocks
the write. An allow already returned by the provider permits the transaction
to proceed if its SQL checks pass. Later policy revocation can race the commit.

Local admission rechecks narrow the window for identity changes.
The directory can still change after the last read.

| Failure or race | Required result |
| --- | --- |
| Consumed, revoked, replaced, expired, wrong workspace or scope, or changed inviter or email | Reject as `invitation_invalid`. The current row and membership stay intact. |
| Accept races with resend, revoke, replacement, or direct membership add | The first committed workspace-locked change determines the state the next writer checks. If acceptance commits first, resend or revoke cannot update that accepted row. An authorized new issue can create a new invitation. |
| Two logins for the same current generation | One can consume it. The next sees a consumed invitation and gets `invitation_invalid`, even if the first created its membership. |
| Valid invitation and existing membership | Consume the invitation and leave the membership intact. Return `membership_exists`. |
| Hard seat limit, failed strict audit, or unexpected SQL error | Roll back membership and consumption. Record a hard quota rejection through the existing post-rollback audit path. Login returns `invitation_invalid`. |
| SQL commits but session persistence or the response fails | The membership and consumption remain committed. Login outcome delivery is best effort. A later redemption of that generation fails. |

The staged claim selects a row and generation. Acceptance also requires
provider evidence and inviter permission. The login outcome and audit log
omit the bearer token and raw provider evidence. Staging and authorization
are separate trust boundaries.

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
Set `TEST_DB_BACKEND=sqlite` and use pytest with `-n0` and `--create-db`.
Keep migrations on to exercise the directory constraints.
Login tests that create immutable provider bindings use transaction rollback
for isolation. The fixture executes the normal post-commit delivery callback.

Run `test_invitation_concurrency_postgres.py` against PostgreSQL for row locking.
Run `frontend/src/test/workspace-invitation-accept.test.ts` for the browser
fragment, staging, and redirect contract.

Exercise generation and expiry changes after the provider decision begins.
Check request correlation for evaluator errors and unexpected receiver failures.

| Surface | Expected evidence |
| --- | --- |
| `config/test_workspace_invitation_auth.py` and `workspaces/test_invitation_public_flow.py` | Both provider adapters furnish fresh evidence after principal binding. The login receiver reaches the startup-bound policy service. Successful acceptance writes a principal membership and persists the audited recipient and HTTP metadata. Malformed session UUID types, missing evidence, and ineligible recipients let login complete. The receiver clears the staged claim and records `invitation_invalid`. The browser flow retains CSRF, the two UUID session values, and the allowed continuation. |
| `workspaces/test_policy_invitations.py` | Wrong issuer or subject, ambiguous email, temporary accounts, inactive principals, wrong scope, denied policy, and unavailable policy fail closed. Verify that temporary email matches cannot hide an eligible conflicting account. Check the outcome and terminal invitation for both principal-keyed and user-keyed members. Verify the hard seat limit. Check principal attribution and rollback on strict audit failure. Verify fixed, request-correlated logs for evaluator errors. |
| `workspaces/test_policy_invitations.py` | Staging and login reject legacy tokens and previously staged legacy claims. Replacement of a current or expired legacy row revokes its old generation. An unauthorized caller cannot retire it. A write or audit failure rolls back retirement and replacement. Accepted history and current policy rows retain their existing behavior. |
| `workspaces/test_invitation_concurrency_postgres.py` | Two concurrent acceptances through the policy path produce one principal membership and one consumption. Replay and an earlier generation cannot add a membership. Concurrent replacement requests produce one current invitation. |

During implementation, verify that the tests fail if the inviter policy check,
exact provider binding, or invitation generation check is removed.
The latest [issue acceptance proof](https://github.com/OpenRAE/bigrae/issues/3041#issuecomment-7571074578)
also requires successful Ground Control schema validation.
