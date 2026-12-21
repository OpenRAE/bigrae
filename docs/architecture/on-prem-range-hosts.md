# Dedicated range-host bootstrap architecture

This explanation describes the P12 range-host bootstrap delivered for [issue #3104](https://github.com/OpenRAE/bigrae/issues/3104).
It implements standalone Proxmox VE host admission, encrypted mirrored ZFS storage, privilege-separated API identities, approved image custody, and preallocated Simple-zone network slots.
It does not deliver guest containment qualification (P13), runtime lifecycle operations (P14), participant access (P15), or qualified deployment support (P18).

[ADR-075](../adr/075-dedicated-on-premises-deployment.md), the [accepted design](on-prem-deployment-design-3083.md), the [delivery plan](on-prem-deployment-delivery-3083.md), and the [preflight](on-prem-range-host-preflight-3104.md) govern these boundaries.

## Components and responsibilities

| Component | Owner | Responsibility |
| --- | --- | --- |
| Closed installation contract | `shifter/installation/onprem_inventory.py`, `settings_onprem.py` | Validate range-host identities, mirror disk pairs, transit bindings, placement bounds, non-root runtime user, API TLS refs, and slot prefixes. |
| Release manifest | `shifter/installation/onprem_release.py` | Pin Proxmox packages, range OS media, host configuration, and approved KVM guest images (`import` or `iso` only; LXC `vztmpl` rejected). |
| Artifact staging | `scripts/bootstrap/onprem_artifacts.py` | Copy and SHA-256 verify range artifacts and approved images into a private staging directory before host effects. |
| Host transport | `scripts/bootstrap/onprem_access.py` | Reuse strict SSH fingerprint verification and fixed configuration for range hosts with alias-safe hostnames. |
| Read-only host probe | `scripts/bootstrap/onprem/observe_range_host.py` | Collect hardware, OS, Proxmox version, LUKS backing, disk, interface, capacity, ZFS pool, storage, and SDN observations. |
| Host admission validator | `scripts/bootstrap/onprem_range_hosts.py` | Refuse identity, version, encryption, disk-mirror, ownership, capacity-bound, or interface mismatches before effects. |
| Custody state | `scripts/bootstrap/onprem_range_custody.py` | Persist value-free range metadata (`range-hosts-state.json`) under the exclusive `foundation_state` lock. |
| Scoped API client | `scripts/bootstrap/onprem_range_client.py` | Enforce TLS 1.2+, CA and hostname checks, bounded responses, zero redirects, token-header auth, and positive/negative permission probes. |
| Ansible role | `scripts/bootstrap/onprem/range_host.yaml`, `roles/range_host/` | Apply host owner marker, ZFS mirror setup, storage ID, VM pool, privilege-separated token, Simple-zone VNets, and approved images. |
| Orchestrator and CLI | `scripts/bootstrap/onprem_range.py`, `cli.py`, `deploy.py` | Coordinate `onprem-range` modes (`bootstrap`, `verify`, `rotate-token`, `import-images`) behind the release gate. |

## Data flow and trust boundaries

```mermaid
flowchart LR
    subgraph Operator[Operator boundary]
        In[Private bigrae.yaml and key refs]
        Rel[Signed onprem-release bundle]
        Custody[(Private state root and lock)]
    end
    subgraph Runner[Bootstrap CLI boundary]
        Orch[onprem_range orchestrator]
        Stage[Digest-verified staging dir]
        SSH[Strict SSH HostAccess]
        API[Scoped HTTPS Proxmox API client]
    end
    subgraph RangeHost[Dedicated range hardware]
        Probe[observe_range_host.py]
        PVE[Proxmox VE API and SDN]
        ZFS[(Encrypted mirrored ZFS dataset)]
        Slots[Unlinked Simple-zone VNets]
        Imgs[Approved image inventory]
    end
    In -->|F1: validated closed settings| Orch
    Rel -->|F2: Sigstore + SHA-256 verification| Stage
    Orch <-->|F3: generation-checked lock and metadata| Custody
    Orch -->|F4: pinned fingerprint SSH| SSH
    SSH -->|F5: read-only probe| Probe
    Probe -->|F6: bounded JSON observation| Orch
    SSH -->|F7: isolated Ansible role| ZFS
    SSH -->|F8: owner marker and baseline| PVE
    PVE --> Slots
    PVE --> Imgs
    Stage -->|F9: verified image bytes| Imgs
    Orch -->|F10: TLS 1.2+ CA-verified token header| API
    API -->|F11: positive and negative ACL probes| PVE
```

Range hosts remain physically separate from platform and backup hosts.
No range host joins the RKE2 cluster.
No participant guest or gateway receives operator SSH keys or hypervisor credentials.

## Security controls

| Threat and boundary | Control | Verification |
| --- | --- | --- |
| Unverified or substituted host | Match declared `ssh_host_key_sha256` and `hardware_id` before any mutation. Reject duplicate `machine_id`. | Unit mismatch tests; live SSH fingerprint test. |
| Plaintext boot or credential storage | Verify LUKS backing for `/`, `/etc/pve`, `/var/lib`, `/var/log`, `/etc`, `/usr/local`, `/root`, `/home`, `/tmp`, `/var/tmp`, swap, and nested mounts. Record bootloader/EFI exposure. | Unit observation tests; live reboot and unlock check. |
| Destructive disk rerun or foreign pool adoption | Require exact two-disk mirror serials and `--confirm-disks <deployment>` for initial creation. Retain `pool_guid` and `encryption_root`. Refuse foreign pools and force flags. | Unit rerun/foreign-pool tests; live ZFS readback. |
| Over-privileged runtime API token | Enforce `privsep=1`, custom `BigraeRangeRuntime` role, non-root backing user, and scoped VM pool/storage/SDN ACLs. Deny host shell, user admin, and SDN allocation. | Positive/negative API probe tests; live Proxmox ACL test. |
| Secret exposure in argv, logs, or state | Pass tokens via HTTP header and private 0600 files. Keep `range-hosts-state.json` value-free. Suppress raw HTTP bodies and foreign exception chains. | Secret-sentinel tests across argv, env, stderr, and custody files. |
| Tampered or unapproved guest image | Pin image digest and provenance in release manifest. Reject LXC `vztmpl`, snippets, hooks, and host mounts. Verify copied bytes before import. | Manifest rejection and digest-mismatch tests. |
| Unbounded network allocation | Preallocate bounded Simple-zone VNets with no physical uplink and no management IP. Fail placement on slot exhaustion. | Pool-capacity and slot-baseline tests; P13 containment test later. |

## Failure behavior and recovery

- Every host effect is preceded by a durable `foundation_state` checkpoint.
- Interrupted runs retain intent and observed ownership; reruns reconcile from live state instead of resetting or recreating pools.
- Token rotation creates the new token, stores it in private custody, verifies API access, and only then revokes the previous token.
- Manual cold-start ZFS unlock uses operator custody (`zfs_unlock_key_ref`) independently of OpenBao availability.
- Adding `range_hosts` settings changes the configuration binding hash; an explicit authorized predecessor transition preserves `installation_id` and completed P02/P03/P04 custody.

## Operating limits

- Initial profile is IPv4-only with exact two-disk ZFS mirrors on standalone Debian/Proxmox x86_64 hosts.
- Live migration, automatic guest failover, LXC participant containers, cross-host ranges, and air-gapped deployment are excluded.
- Unit tests and Ansible syntax checks do not establish host encryption, live API confinement, or guest containment.
- Only P18 opens qualified deployment support after live-host qualification passes.
