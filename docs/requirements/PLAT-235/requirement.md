---
id: PLAT-235
title: "Member invitations and onboarding"
status: ACTIVE
type: FUNCTIONAL
priority: MUST
created_at: 2026-08-01T17:37:05.299523Z
updated_at: 2026-08-01T17:41:19.898031Z
---

# PLAT-235: Member invitations and onboarding

## Statement

The platform shall provide email invitations for recipients who may need to create an account. The server shall issue and verify signed, expiring tokens using the platform's shared email and token services. The SPA shall let authorized administrators issue, resend, and revoke invitations, and track pending, accepted, expired, and revoked invitations. Acceptance shall record workspace membership for the verified recipient. Administrators shall manage access grants separately through the authorization policy.

## Rationale

The current add-member path requires an already-existing user, which does not support onboarding new people into a shared deployment. A signed-token email invitation is the standard, proven pattern and should reuse existing email/token infrastructure rather than be hand-rolled.

## Traceability

- IMPLEMENTS → GITHUB_ISSUE `1942`
