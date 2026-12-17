# ADR-053: BigRAE surfaces: tenant/product and development (supersedes ADR-033)

## Status

Accepted. Supersedes [ADR-033](033-product-distribution-and-development-surfaces.md).

## Scope

`repository`

## Decision

BigRAE (currently named Shifter in this repository) is the organizational and
SaaS backend that consumes RAES environment packs. It recognizes exactly two
surfaces and assigns every capability to one by the test 'does a bare operator
tenant need this to run or extend BigRAE?': a tenant/product surface (install
and bootstrap, run the platform, provision and destroy ranges, ingest content,
extend the tenant's local registered-pack registry, use supported
artifact-preparation capabilities, upgrade, and observe) and a development
surface (CI build and test, PR gating, maintainer environments, and the
self-hosted runner fleet). BigRAE has no distribution surface: it does not
curate, bless, publish, promote, or replicate environment packs, artifacts, or a
discovery catalog. The distinction is definitional: ecosystem pack discovery and
publication belong to the upstream Catalog and Environment Packs, while a
tenant's local registered-pack registry (the content an operator has registered
and can launch, optionally seeded by an in-box bootstrap seed consumed through
the same uniform ingestion path) is a tenant/product-surface concept and is not
a distribution or discovery catalog. The OpenRAE ownership split is binding
(OpenRAE/hub#3): RAES owns semantics, contracts, and conformance; Catalog owns
pack and reusable-asset discovery; Environment Packs owns the packs and their
publication profile; and Hub owns journey definition and cross-repository
sequencing. Consuming an upstream-published pack, recording its immutable
identity, checking backend realizability, or staging its content for one tenant
does not transfer publication, promotion, replication, channel, or
discovery-catalog ownership to BigRAE. Content ingestion is entitlement-blind
and source-agnostic (ADR-034); operator content acquisition and entitlement are
resolved outside the platform. The CI/build/deploy runner fleet is
development-surface and must not live in a product/operator deploy-target
account (ADR-053-R3, carrying the #1546 dev-tenant amendment). BigRAE still owns
releases and provenance for its own software under ADR-037 and ADR-042;
publishing BigRAE's own software is distinct from distributing RAES environment
packs. This ADR supersedes ADR-033, which framed a third distribution plane
owned by the platform.

## Rules

### ADR-053-R1

Every capability is assigned to the tenant/product surface or the development
surface by whether a bare operator tenant needs it to run or extend BigRAE.
Capabilities an operator needs, including content ingestion and each supported
artifact-preparation mechanism, are tenant/product-surface rather than
maintainer-only CI; maintainers reuse a product capability when the same inputs,
policy, timing, and output contract apply. This does not imply that every
requirement is buildable or that every consumed artifact is reproducible.

### ADR-053-R2

BigRAE has no distribution surface and does not curate, bless, publish, promote,
replicate, or operate distribution channels or a discovery catalog for
environment packs or artifacts. Pack semantics and conformance, discovery,
packaging and publication, and cross-repository journeys are owned upstream by
RAES, Catalog, Environment Packs, and Hub respectively (OpenRAE/hub#3). BigRAE
MAY maintain a tenant-local registered-pack registry and consume an in-box
bootstrap seed through the uniform ingestion path (ADR-034); that tenant-local
registry is not a distribution or discovery catalog and does not make BigRAE a
distributor. Consuming an upstream-published pack, recording its identity,
evaluating its realizability, or staging it for a tenant transfers no
publication, promotion, replication, channel, or discovery-catalog ownership to
BigRAE. Publishing BigRAE's own software, provenance attestations, backend
capability manifests, or cloud runtime state (ADR-037, ADR-042) is distinct from
distributing RAES environment packs and is not a pack distribution surface.

### ADR-053-R3

The CI/build/deploy runner fleet is development-surface and must not reside in a
product/operator deploy-target account; environment deploy/bake uses ephemeral
compute in the target tenant or maintainer-isolated infrastructure, so
environment teardown never removes the deploy mechanism. Amended by #1546 for
maintainer-owned dev tenants that deploy through CI: a self-contained per-tenant
runner MAY live in that tenant's own project when (a) it is a dedicated,
re-creatable Terraform execution root with a state prefix separate from the
platform root, so a platform destroy never removes it, and (b) the deploy
mechanism itself remains the repo's bootstrap CLI (scripts/bootstrap, deploy.py
runners), not tenant-resident state. Dev tenants must not depend on another
tenant's runner fleet (cross-tenant containment): a GCP dev tenant runs its own
CI/deploy rather than borrowing the AWS fleet. ADR-070 (#2571) adds the GCP
product deployment model. An operator deploys a published release with the
deployer image and the bootstrap CLI (deploy.py gcp-deploy) under
purpose-identity impersonation. Such a deployment needs no runner fleet and no
GitHub dependency.

### ADR-053-R4

Operator content acquisition and entitlement are resolved outside the platform;
the platform contains no entitlement system (see ADR-034).

## Enforcement

- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/2075`
- `docs/architecture/product-development-surfaces.md`
- [BigRAE Consume And Development Boundary Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/bigrae-consume-development-boundary-preflight-2075.md)
- `docs/adr/index.yaml`
- `docs/adr/070-github-less-gcp-deployment.md`
