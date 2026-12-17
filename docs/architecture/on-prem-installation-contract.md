# Dedicated installation contract

This explanation describes the P01 contract under [ADR-075](../adr/075-dedicated-on-premises-deployment.md).
The [accepted design](on-prem-deployment-design-3083.md) supplies the system architecture, security analysis, and deployment diagrams.
The [preflight](on-prem-installation-contract-preflight-3093.md) identifies the existing boundaries and their implementation owners.

## Components and authority

The installation registry recognizes `onprem` with the `dedicated` profile.
The bundle is experimental and declares no runtime capabilities, generated runtime outputs, health probes, or lifecycle commands.
Both existing cloud factories reject capability requests before constructing an adapter.
Runtime provider resolution must also reject this contract-only bundle before provider-specific startup defaults can run.
Schema recognition grants no installation, application, identity, or infrastructure authority.
Qualification and support remain closed until P18.

`OnpremSettings` owns installation intent through the existing root loader.
Its inventory contains three platform hosts, separate range hosts, and a separate backup host.
Host identity, management address, host-key fingerprint, disk serials, and capacity limits are explicit.

Capacity uses vCPUs, GiB, and counts; these are limits, not measurements or performance guarantees.
IPv4 network segments, address-pool bounds, and the platform virtual IP must be consistent.
The contract rejects shared physical identities, conflicting disk assignments, reserved addresses, and overlapping segments.
Later host readback must establish physical ownership and actual capacity before effects occur.

The release-owned `OnpremReleaseManifest` is separate from customer inventory.
It binds one source revision to exact component versions, origins, architectures, and SHA-256 identities.
Its closed stack record covers operating-system media, packages, cluster components, service charts, and application images.
Native Debian package versions retain their version syntax.

The installation settings retain the manifest digest and configured release-signing trust.
Neither parsing nor checksum syntax proves provenance, availability, compatibility, or support.
Release acquisition and verification remain P16 responsibilities.

## Data flows and security

```mermaid
flowchart LR
    subgraph Operator[Private operator boundary]
        I[Root installation intent]
        S[External secret custody]
    end
    subgraph Release[Release distribution boundary]
        M[Version manifest and artifact identities]
    end
    subgraph Local[Local validation boundary]
        L[Canonical root loader and closed models]
        V[Release manifest parser]
        D[Sanitized diagnostics]
    end
    I -->|Host inventory and secret references| L
    M -->|Versioned JSON| V
    L -->|Safe field paths and fixed messages| D
    V -->|Safe field paths and fixed messages| D
    S -.->|No resolution in P01| L
```

The diagram distinguishes operator intent, release data, and local parsing.
Parsing performs no network access, secret lookup, host mutation, or artifact download.
The root `secrets` mapping uses declared references; payload fields and credential-bearing URLs fail validation.
CA references and host-key fingerprints express required trust without disabling verification.
Secret values have no generated destination in this delivery.
Unknown keys and rejected values cannot enter diagnostics.

Existing identity, authorization, SQL authority, generation fences, and recovery boundaries receive no new bindings.
The accepted design's threats and controls remain applicable to later runtime deliveries.
Hardware separation and artifact provenance remain unverified residual risks at this stage.

## Validation and extension

The generated backend artifact publishes the same nested settings schemas used by Python.
JSON Schema validates shape, scalar grammars, counts, and address formats with format checking enabled.
Cross-record uniqueness, disk ownership, network membership, and overlap checks require the canonical loader.
The standalone release parser applies the same sanitized installation-error boundary.
Frozen backend-contract snapshots remain unchanged because adding a backend is compatible.

Another range host changes inventory data.
Another exact component version changes release data.
Later adapters add capabilities only after their implementations and qualification checks exist.
There is no second configuration registry, orchestration service, policy framework, or installation controller.
