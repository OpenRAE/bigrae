# Workspace member invitations

This reference describes workspace invitation administration and acceptance.
The [original PLAT-235 boundary](https://github.com/OpenRAE/bigrae/blob/dev/docs/_deprecated/architecture/workspace-member-invitations-preflight-1942.md) records the design for issue #1942.
Principal-policy services issue, resend, and revoke invitations.
The adapter registered at app startup sends each staged invitation to the policy acceptor.
The policy acceptor adds a principal membership.
It refuses a role-bearing invitation that a user created before the identity cutover.

## Stored fields

`WorkspaceInvitation` is a grant made before workspace membership exists.
The `workspaces` domain owns it.

| Field or constraint | Contract |
| --- | --- |
| Recipient | Normalized email address |
| Role | Empty on principal-policy rows; a closed workspace role on rows that a user created before the identity cutover |
| Lifetime | Expiry, acceptance, and revocation fields |
| Generation | Rotating UUID that invalidates earlier credentials |
| Uniqueness | One current invitation per workspace and email, with a conditional case-insensitive constraint |
| Membership creation | Locked principal membership writer with seat admission |

## Token and login boundary

The email carries a Django timestamp-signed payload in the URL fragment.
The public landing removes the fragment from browser history immediately.
It sends the token to the exact CSRF-protected staging endpoint on the same origin.
Successful staging stores only the invitation UUID and generation in the session.
Raw tokens are not logged, persisted, rendered, or returned by the administration API.

Acceptance occurs within the provider login transaction.
Authentication composition supplies fresh `VerifiedIdentity` evidence through the shared invitation handoff port.
The `user_logged_in` receiver sends the claim through this port to the registered workspace adapter.
An existing Django session must pass provider reauthentication.
The recipient email must match.
Temporary CTF accounts and ambiguous active account matches are refused.

An existing membership is never altered by invitation acceptance.

## Administration boundary

The mounted administration API accepts a browser session or a platform API token.
Each command requires the `workspace.manage_invitations` policy action on the exact workspace.
List, resend, and revoke operate on policy-issued invitations only.
Issue revokes a current role-bearing invitation for the same address in the same transaction and audits the revocation.
Issue and resend use the shared credential-delivery limiter and email adapter.
Every lifecycle mutation writes strict invitation audit records without recipient PII or signed credentials.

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
- `workspaces/invitation_adapter.py`: the registered adapter that calls the policy acceptor.
- `config/workspace_invitation_auth.py`: authentication composition and transaction handoff.
- `workspaces/api/policy_membership_views.py`: accepted administration credentials.
- `workspaces/services/_policy_invitations.py`: principal-policy issue, resend, revoke, and list operations.
- `workspaces/services/_invitations.py`: token signing, staging, delivery rendering, and shared recipient checks.
- `workspaces/services/_invitation_delivery.py`: bounded transport attempt and generation checks.
