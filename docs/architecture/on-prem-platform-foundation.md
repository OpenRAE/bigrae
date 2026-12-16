# Dedicated platform foundation

This explanation defines the P02 foundation for [issue #3094](https://github.com/OpenRAE/bigrae/issues/3094).
It applies the [accepted design](on-prem-deployment-design-3083.md) and its [preflight constraints](on-prem-platform-foundation-preflight-3094.md).
P18 remains the qualification boundary.
The maintainer approved the [native contract derivation decision](on-prem-platform-system-contract-proposal-3094.md) on 2026-12-12.

## Components and authority

The installation loader owns operator intent.
The release manifest owns executable artifact identities.
The existing deployer invokes release-owned Ansible roles for exactly three platform hosts.
Generated Ansible inventory is private execution data, not another configuration interface.

Each platform host has separate management and platform bindings.
The declared platform interface carries its static address and the shared ARP virtual IP.
The operator supplies private management sources, DNS resolvers, and time servers.
Observed interfaces, routes, hardware, and disks must match those declarations before changes start.

RKE2 owns the control plane, embedded etcd, containerd, packaged DNS, and packaged Cilium chart.
Cilium is selected before first start.
Kube-proxy remains enabled; Cilium does not replace it in this profile.

Conflicting ingress controllers and service load balancers remain disabled.
RKE2 packaged charts outside the reviewed system duties remain disabled.
Kube-vip owns only the declared ARP virtual IP.
P11 owns the application edge configuration.

Ubuntu installation establishes LUKS protection before foundation bootstrap.
Bootstrap refuses unencrypted backing for persistent sensitive paths and active unencrypted swap.
It does not convert an installed boot disk.
The dedicated data disk remains raw and reserved for P03.
P03 owns Ceph device preparation and encryption.

## Trust and data flows

```mermaid
flowchart LR
    Operator[Authorized operator]
    Release[Approved release artifacts]
    subgraph Local[Operator custody]
        Loader[Installation loader and deployer]
        Journal[(Private lock and ownership journal)]
        Inputs[(Private execution inputs)]
    end
    subgraph Hosts[Three trusted platform hosts]
        Role[Ansible host roles]
        Disk[(LUKS protected host state)]
        RKE2[RKE2 API and controllers]
        Policy[Admission and network enforcement]
    end
    Operator -->|Declared inventory and authority| Loader
    Release -->|Digest and provenance bound bytes| Loader
    Loader -->|Exclusive ownership and generation| Journal
    Loader -->|Private derived inventory and credentials| Inputs
    Inputs -->|Authenticated SSH with verified host keys| Role
    Role -->|Verified hardware and encrypted backing| Disk
    Role -->|Pinned binaries and private configuration| RKE2
    RKE2 -->|Exact system workload identities| Policy
    Policy -->|Readback and positive and negative probes| Loader
```

The diagram distinguishes operator custody, remote host authority, persistent state, and Kubernetes admission.
No application or participant identity receives installation credentials.
No cloud runtime dependency or external telemetry destination is introduced.

## Security controls and failure behavior

| Threat or boundary | Control | Required evidence |
| --- | --- | --- |
| Wrong host or disk | Fingerprint, hardware, serial, ancestry, mount, and ownership checks before effects | Mismatch refusals without changes |
| Concurrent or interrupted installation | Exclusive operator lock and durable generation-bound journal | Contention and interruption tests |
| Credential disclosure | Private files, bounded execution environment, suppressed sensitive output, and independent recovery custody | File modes and process-boundary tests |
| Executable substitution | Complete artifact checksums and configured release signing trust | Tampered artifact and provenance refusals |
| Persistent host disclosure | LUKS backing checks before secret writes | Encrypted-path and reboot/unlock readback |
| System privilege abuse | Exact system workload contracts, protected policy mutation, and fail-closed admission | Actual caller and tampered workload tests |
| Application privilege escalation | Restricted application, jobs, preparation, and plugin namespaces | Actual Pod admission refusals |
| Undeclared network access | Host firewall and default-deny application policies with specific allowances | Reachable positive controls and denied same-node and cross-node traffic |
| Plaintext overlay injection | VXLAN accepted only inside WireGuard, Cilium strict ingress, and RKE2 dependent on the firewall | Injected plaintext VXLAN is dropped |
| Cluster identity replacement | Retained membership and secure join-token readback | Repeat installation preserves cluster identity |

Readiness remains closed until host checks, three-server membership, encryption, admission, and packet tests pass.
A rendered policy or Ready Cilium Pod does not establish packet enforcement.
Static Pods require host-file and executable verification because API admission cannot stop their execution.

The system Pod policy does not match the mirror records that a node submits for its static Pods.
NodeRestriction limits a node to mirror Pods bound to itself, and readiness requires NodeRestriction.
The ADR-006 amendment applies only to documented foundation duties.
Rook and CSI receive no prospective privilege grant from P02.

## Operating limits

Operators remain responsible for approved media, physical host access, switch configuration, and offline recovery material.
A cold start can require manual LUKS unlock.
The initial profile uses IPv4 and ARP without BGP.
An incompatible existing cluster requires a separate recovery decision.
Bootstrap never reformats a disk or adopts a foreign cluster to obtain convergence.

Temporary virtual machines can establish functional behavior for specific tests.
They cannot establish dedicated physical hardware qualification, switch compatibility, production capacity, or availability targets.
The backend retains empty runtime capabilities until its later implementation and qualification boundaries are satisfied.
