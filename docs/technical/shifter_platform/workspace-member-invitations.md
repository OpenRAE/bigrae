# Workspace member invitations

This reference specifies the acceptance contract for
[issue #3041](../../architecture/account-administration-coverage-2317.md#workspace-invitation-acceptance-preflight-3041).
ADR-066 selects principal policy for workspace invitation acceptance.
Application startup binds one adapter to the shared invitation handoff.
The [original PLAT-235 design](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/workspace-member-invitations-preflight-1942.md)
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

Staging limits requests per source through the shared production admission
cache. The dashboard and landing page preserve session results on HEAD requests.

| Interface | Contract |
| --- | --- |
| `GET /workspace-invitations/accept/` | Renders the fragment exchange or consumes the one-time session outcome. |
| `POST /workspace-invitations/stage/` | Accepts JSON with a `token` string. Success returns `redirect_url` for platform login. Invalid input returns `400 invitation_invalid`. The staging limit returns `429 invitation_throttled`. An unexpected staging failure returns `503 invitation_unavailable`. |
| Signed payload | Django signing with salt `shifter.workspaces.invitation.v1`. The version-1 payload carries exactly `v`, `invitation`, and `generation`. The token limit is 4,096 characters and the signature age limit is seven days. The invitation must also be unexpired in the database. |
| Staged session claim | Exactly `invitation_uuid` and `generation` as UUID strings. The receiver parses both and removes the claim before dispatch. |
| Shared acceptance port | `WorkspaceInvitationAcceptance` carries the login user, fresh `VerifiedIdentity`, a typed `WorkspaceInvitationClaim`, and `RequestAudit`. Staging and login use the same claim format. The callback returns a workspace UUID or raises `WorkspaceInvitationAcceptanceError` for a domain failure. |

The raw token stays in the invitation link and the staging exchange. It stays
out of logs, the application database, the session, and administration responses.

Acceptance runs during provider login. An existing Django session must pass
through the provider login flow again. The portal clears the old login session
and carries over only the staged claim. The `user_logged_in` receiver sends
`VerifiedIdentity` evidence from that request through the shared handoff.
Evidence from the old session cannot authorize acceptance.

The configured provider can use its existing single sign-on session.
The invitation flow adds no provider prompt or authentication-age check.

The exact, case-sensitive provider issuer and subject must resolve to the
logged-in active human principal. Email comparison trims whitespace, lowercases
the local part, and encodes the domain with IDNA2008.
A temporary CTF recipient fails
the check. Another active non-temporary user with the invitation email also
blocks acceptance, including a user without a profile.
The recorded active human or service inviter must still have
`workspace.manage_invitations` on the exact workspace.
Archived workspaces and protected personal workspaces reject acceptance.

Acceptance consumes the matching, unexpired generation and creates one
principal membership fact in the same transaction. The membership has an empty
role and grants no ownership or policy. If the principal or its exact login
user already holds membership, acceptance consumes the invitation and leaves
that membership intact. A consumed or revoked invitation cannot add a
membership.

A user-keyed membership still counts toward the workspace seat limit. The policy
membership list displays principal-keyed rows only. Acceptance leaves the
user-keyed row intact.

Membership removal revokes any open invitation for the member's current
account email in the same workspace. Removal also records which invitations
already existed. The removed principal needs a newly issued invitation, even
if the account email changes. Resend keeps the original issue record.

| Session result | Meaning |
| --- | --- |
| `{"status": "accepted", "workspace_uuid": "<uuid>"}` | Acceptance completed and the membership and invitation consumption commit together. |
| `{"status": "failed", "code": "membership_exists"}` | The eligible recipient already has membership. The invitation is consumed. |
| `{"status": "failed", "code": "invitation_invalid"}` | Includes invalid evidence, replay, policy denial or failure, quota rejection, and unexpected acceptance errors. |

If the receiver finds no staged claim, it leaves ordinary login flow alone.
With a staged claim, login can continue after an acceptance error. The
dashboard router consumes only the invitation landing continuation.
Ineligible attempts do not consume the invitation. Session writes and the HTTP
response are outside the acceptance transaction.

## Administration boundary

The mounted invitation routes are under `/api/v1/account-workspaces/`.
These routes replace role-based invitation administration.
The policy service authorizes `workspace.manage_invitations` against the
workspace's SQL ancestry and the caller's current credential.
Issue and resend use the shared credential-delivery limiter and email adapter.
Every lifecycle mutation writes strict invitation audit records.
These records omit recipient email and signed credentials.

When Identity Platform is configured, issue and resend apply its sign-in
email rules. Login and invitation delivery use the same domain-aware
normalization. Unicode domains use their ASCII-compatible IDNA2008 form for
delivery. Distinct domains remain distinct.
They return HTTP 400 for ineligible addresses.

A role-based invitation requires a fresh issue through the policy API.
Current policy tokens and staged claims keep their existing formats and
remain eligible if they pass the acceptance checks.
An authorized issue retires any unconsumed and unrevoked legacy row for that
workspace and email, including expired rows. It records the revocation and
creates a fresh policy invitation in one transaction.
Legacy rows stay in storage and are absent from the policy list.
Policy resend and revoke also exclude them.

A current policy invitation occupies its workspace and email slot even after
expiry. Use resend to rotate its generation, or revoke it before a new issue.
Resend keeps the original inviter and checks that this principal is active and
still authorized for the workspace. If either check fails, revoke the existing
invitation and issue a new one.

The API returns HTTP 409 for a duplicate issue or a resend that requires
reissue. When the delivery limit is reached, it returns HTTP 429 with
`Retry-After`. It returns HTTP 503 when authorization or delivery
infrastructure is unavailable.
List and revoke also return HTTP 503 when authorization is unavailable.

## Delivery status

Delivery follows ADR-071.
Issue and resend commit the invitation and audit first.
An `on_commit` callback makes one bounded `shared.email.attempt_email()` call.
Before sending, it checks that the invitation is unconsumed, unrevoked, and
still on the same generation. Staging and acceptance enforce expiry.

An in-flight send can finish after a resend or revocation.
The result updates only the matching generation.
The superseded token fails redemption. A failed send leaves the replacement
and legacy revocation committed.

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
