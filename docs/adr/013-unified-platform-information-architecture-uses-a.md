# ADR-013: Unified platform information architecture uses a shared navigation contract

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Shifter treats CTF, Mission Control, Scenario Editor, and Documentation as one
platform information architecture. Future navigation implementation must use a
shared, role-aware navigation contract derived from the maintained IA and
taxonomy artifacts rather than duplicating app-local navigation schemas.

## Rules

### ADR-013-R1

Surface names, audience placement, and cross-surface taxonomy must stay aligned
with the maintained UX-003 IA and sitemap artifact.

### ADR-013-R2

Future navigation data must be centralized behind the shared platform boundary
instead of being duplicated independently by CTF, Mission Control, Scenario
Editor, and Documentation.

### ADR-013-R3

Navigation visibility may improve orientation, but authorization must continue
to come from existing role and permission policies rather than display-only
links.

### ADR-013-R4

Participant and organizer surfaces must remain structurally distinct even when a
user has access to both modes.

## Enforcement

- agent-policy
- pre-commit
- ci

## Evidence

- `docs/design/ux-003-information-architecture-sitemap.md`
- `docs/design/ux-003-oss-shifter-research-personas.md`
- `shifter/shifter_platform/shared/auth.py`
- `shifter/shifter_platform/templates/partials/icon_sidebar.html`
- `shifter/shifter_platform/templates/partials/ctf_participant_sidebar.html`
