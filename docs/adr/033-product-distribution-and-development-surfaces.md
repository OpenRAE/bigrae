# ADR-033: Product, distribution, and development surfaces

## Status

Superseded by [ADR-053](053-bigrae-surfaces-tenant-product-and-development.md).

## Scope

`repository`

## Decision

Shifter separates product (tenant), distribution, and development surfaces. A
capability is product-plane when a bare operator tenant needs it to run or
extend Shifter; content ingestion and supported artifact-preparation
capabilities therefore cannot exist only in maintainer CI. Maintainers reuse a
product capability when the same contract and policy apply, while genuinely
distribution-only publication, promotion, replication, and credentialed
preparation remain distribution-plane. Published artifacts may be exact
requirements, allowed candidates, or optimizations and are not assumed to be
caches or reproducible outputs. The CI/build/deploy runner fleet is
development-plane and must not live in a product/operator deploy-target account
(see ADR-033-R2, amended by #1546 for maintainer-owned dev tenants). Operator
content acquisition and entitlement are resolved outside the platform.

## Rules

### ADR-033-R1

Capabilities a bare operator tenant needs to run or extend Shifter, including
content ingestion and each artifact-preparation mechanism Shifter promises
operators, are product-plane rather than maintainer-only CI. Maintainers reuse a
product capability when the same inputs, policy, timing, and output contract
apply; distribution-only publication, promotion, replication, or credentialed
preparation may use separate operated workflows. This rule does not imply that
every requirement is buildable or that every published artifact is reproducible.

### ADR-033-R2

The CI/build/deploy runner fleet is development-plane and must not reside in a
product/operator deploy-target account; environment deploy/bake uses ephemeral
compute in the target tenant or maintainer-isolated infrastructure, so
environment teardown never removes the deploy mechanism. Amended by #1546 for
maintainer-owned dev tenants (the only deployments that exist today; there is no
product deployment model yet): a self-contained per-tenant runner MAY live in
that tenant's own project when (a) it is a dedicated, re-creatable Terraform
execution root with a state prefix separate from the platform root, so a
platform destroy never removes it, and (b) the deploy mechanism itself remains
the repo's bootstrap CLI (scripts/bootstrap, deploy.py runners), not
tenant-resident state. Dev tenants must not depend on another tenant's runner
fleet (cross-tenant containment): a GCP dev tenant runs its own CI/deploy rather
than borrowing the AWS fleet. Superseded by ADR-053-R3. ADR-070 (#2571) replaces
the statement that no product deployment model exists, for GCP.

### ADR-033-R3

Operator content acquisition and entitlement are resolved outside the platform;
the platform contains no entitlement system (see ADR-034).

## Enforcement

- agent-policy

## Evidence

- `docs/architecture/product-development-surfaces.md`
- `docs/architecture/uniform-content-ingestion-contract.md`
- `docs/adr/index.yaml`
