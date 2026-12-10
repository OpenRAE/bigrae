# Workspace member invitations

This reference specifies the acceptance contract for
[issue #3041](../../architecture/account-administration-coverage-2317.md#workspace-invitation-acceptance-preflight-3041).
ADR-066 selects principal policy for workspace invitation acceptance.
Application startup binds one adapter to the shared invitation handoff.
The [original PLAT-235 design](https://github.com/OpenRAE/bigrae/blob/dev/docs/_deprecated/architecture/workspace-member-invitations-preflight-1942.md)
records the earlier role-based flow.

## Stored fields

`WorkspaceInvitation` is a grant made before workspace membership exists.
The `workspaces` domain owns it.

| Field or constraint | Contract |
| --- | --- |
| Recipient | Normalized email address |
| Inviter | The issuing principal UUID on policy invitations |
| Role | Empty on policy invitations. Historical rows can retain a workspace role. |
| Lifetime | Expiry, acceptance, and revocation fields |
| Generation | Rotating UUID that invalidates earlier credentials |
| Uniqueness | One unconsumed and unrevoked invitation per workspace and email, regardless of expiry. Email comparison is case-insensitive. |
| Membership creation | Canonical locked membership insertion service |

## Token and login boundary

The email carries a Django timestamp-signed payload in the URL fragment.
The public landing removes the fragment from browser history immediately.
It sends the token to the exact CSRF-protected staging endpoint on the same origin.
Staging requires a current invitation with an empty role and an inviter
principal UUID.
Successful staging stores only the invitation UUID and generation in the session.

The raw token stays in the invitation link and the staging exchange. It stays
out of logs, the application database, the session, and administration responses.

Acceptance runs during provider login. An existing Django session must pass
provider reauthentication. The `user_logged_in` receiver sends fresh
`VerifiedIdentity` evidence and the staged claim through the shared handoff.

The exact provider issuer and subject must resolve to the logged-in active
human principal. The verified email must match the invitation. Temporary CTF
accounts and ambiguous active email matches are refused. The recorded inviter
must still have `workspace.manage_invitations` on the exact workspace.

Acceptance consumes the matching, unexpired generation and creates one
principal membership fact in the same transaction. The membership has an empty
role and grants no ownership or policy. An existing membership for the
principal or its exact login user leaves the invitation unconsumed. A consumed
or revoked invitation cannot add a membership.

A user-keyed membership still counts toward the workspace seat limit. The policy
membership list displays principal-keyed rows only. Acceptance leaves the
user-keyed row intact.

The receiver records an accepted outcome with the workspace UUID, or a failure
with `invitation_invalid` or `membership_exists`. The latter applies to an
otherwise eligible invitation whose recipient already has the membership.
Policy, identity, quota, and audit failures leave the invitation unconsumed.
The receiver clears the staged claim. Login continues to the invitation landing
page even when acceptance fails.

## Administration boundary

The mounted invitation routes are under `/api/v1/account-workspaces/`.
The policy service authorizes `workspace.manage_invitations` against the
workspace's SQL ancestry and the caller's current credential.
Issue and resend use the shared credential-delivery limiter and email adapter.
Every lifecycle mutation writes strict invitation audit records.
These records omit recipient email and signed credentials.

A role-based invitation requires a fresh issue through the policy API.
An authorized issue retires any unconsumed and unrevoked legacy row for that
workspace and email, including expired rows. It records the revocation and
creates a fresh policy invitation in one transaction. Terminal rows stay
available as historical records.

## Delivery status

Delivery follows ADR-071.
Issue and resend commit the invitation and audit first.
An `on_commit` callback makes one bounded `shared.email.attempt_email()` call.
It sends only when the invitation is current and its generation has not changed.
The result updates only the matching generation.
A later resend or revoke prevents an earlier send from updating the current result.

| Field | Meaning |
| --- | --- |
| `delivery_status` | `pending`, `accepted`, `failed`, `unavailable`, or `unknown` |
| `delivery_reason` | Closed transport reason |
| `delivery_observed_at` | Observation time |

`accepted` describes transport acceptance, not delivery to a mailbox.
`unknown` covers rows created before issue #1525.
`unavailable` means no delivering backend is configured and nothing was sent.
Resend is the retry operation.
There is no outbox, retry loop, or thread pool.
See the [email delivery design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/email-delivery-design-1525.md).

## Source interfaces

- `workspaces/models/_invitation.py`: fields and database constraints.
- `workspaces/invitation_adapter.py`: the startup binding for the policy callback.
- `config/workspace_invitation_auth.py`: authentication composition and transaction handoff.
- `shared/workspace_invitation_handoff.py`: the shared acceptance command and dispatch port.
- `workspaces/api/policy_membership_views.py`: mounted invitation administration.
- `workspaces/services/_policy_invitations.py`: principal-policy invitation operations.
- `workspaces/services/_invitations.py`: signing, staging, and delivery helpers.
- `workspaces/services/_invitation_delivery.py`: bounded transport attempt and generation checks.
