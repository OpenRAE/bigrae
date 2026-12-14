# ADR-009: AWS and GCP keep provider-specific identity stacks behind a shared auth seam

## Status

Accepted.

## Scope

`repository`

## Decision

AWS keeps the Cognito/OIDC flow. GCP uses Identity Platform with
FirebaseUI/browser-side Google auth flows, domain allowlisting, required email
verification, required TOTP MFA before app-session creation, and bootstrap-owned
first-operator seeding. The selected backend bundle chooses the
provider-specific identity implementation through validated configuration
without changing shared business workflows. Both providers enforce the same
application privilege invariant: bootstrap elevation requires strict
verified-email evidence and an immutable binding to the verified provider issuer
and subject; email is a bootstrap selector, never the durable account key.

## Rules

### ADR-009-R1

AWS backend deployments continue to use the existing OIDC redirect flow and must
not depend on GCP identity configuration.

### ADR-009-R2

GCP backend bootstrap must provision Identity Platform and seed the first
corporate operator instead of relying on a manually managed OIDC runtime secret.

### ADR-009-R3

Bootstrap operator privilege elevation is runtime-configured and must not
hardcode identities in committed source.

### ADR-009-R4

GCP portal auth must not move password handling into Django. The app may host a
thin browser auth shell around provider UI components such as FirebaseUI, but
credential collection stays in Identity Platform browser flows and Django only
performs verified-token session exchange plus app-specific gate checks.

### ADR-009-R5

Every production identity-provider path must reject a missing, false, or
non-boolean-true email_verified claim before user lookup, account creation or
binding, claim-derived role mutation, staff/superuser elevation, or app-session
creation. Provider-side verification/allowlist configuration is defense in depth
and is not the application privilege gate.

### ADR-009-R6

Provider-authenticated accounts that hold or may acquire platform privilege must
bind immutably to the validated provider issuer and subject. Returning login
resolves that tuple before email; a different issuer or subject for the same
email fails closed and must never overwrite the stored binding. Cognito/OIDC and
Identity Platform must consume one provider-neutral verified-identity and
persistence policy seam rather than duplicate binding or bootstrap workflows.

### ADR-009-R7

Temporary local CTF participant accounts are a distinct, durably marked account
origin, never a provider role variant: creation always uses a fresh Django user
and never links by email, provider subject, or another platform-user attribute;
CTF password login admits only the immutable marker plus a live event
participation; and every provider/platform login and non-participant HTTP,
API-token, admin, dev-auth, and WebSocket surface must treat the marker as a
deny-authoritative signal before binding, elevation, role synchronization, or
session/surface admission. Delivery email remains participant metadata, never an
identity key. Role/group state, username shape, missing provider fields, and
negative staff flags are not substitutes for the marker.

## Enforcement

- agent-policy
- pre-commit
- ci

## Evidence

- `shifter/shifter_platform/config/settings.py`
- `shifter/shifter_platform/config/urls.py`
- `shifter/shifter_platform/config/views.py`
- `shifter/shifter_platform/config/identity_platform.py`
- `shifter/shifter_platform/config/oidc.py`
- `shifter/shifter_platform/config/bootstrap_admin.py`
- `shifter/shifter_platform/management/models.py`
- `shifter/shifter_platform/management/services.py`
- `shifter/shifter_platform/static/js/identity_platform_auth.js`
- `shifter/shifter_platform/static/js/identity_platform_logout.js`
- `scripts/bootstrap/deploy.py`
- `scripts/gcp/render_runtime_env.py`
- `platform/terraform/gcp/modules/platform-core/main.tf`
- `platform/terraform/gcp/modules/platform-core/outputs.tf`
- `docs/architecture/root-configured-backend-bundles.md`
- [Verified OIDC Administrator Bootstrap Preflight (#1521)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/verified-oidc-admin-bootstrap-preflight-1521.md)
- [Isolated Temporary CTF Participant Accounts Preflight (#1206)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-isolated-participant-accounts-preflight-1206.md)
- [CTF Participant Lifecycle Preflight (#535 / CTF-006)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ctf-participant-lifecycle-preflight-535.md)
- `docs/technical/architecture.md`
- `docs/technical/dev/secrets.md`
