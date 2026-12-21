# Dedicated range-host preflight (#3104)

This explanation constrains P12, [issue #3104](https://github.com/OpenRAE/bigrae/issues/3104), before implementation.
Baseline: `23afcb96f6a1d0b8c04ac71c9d4c3865d3a9e7a0`, inspected on 2026-12-18.
[ADR-075](../adr/075-dedicated-on-premises-deployment.md), the [accepted design](on-prem-deployment-design-3083.md), and its [delivery boundaries](on-prem-deployment-delivery-3083.md) remain authoritative.
This record supplies constraints, not an implementation sequence or a qualification claim.

## Decision and ownership

P12 supplies standalone Proxmox/KVM hosts, encrypted boot storage, mirrored encrypted ZFS guest storage, scoped API identities, approved image inventory, and bounded network slots.
Keep participant hardware physically separate from platform and backup hosts.
Use release-owned Ansible through the existing deployment command boundary.
Initial installation requires verified media, exact hardware/disk identities, and explicit destructive confirmation.
Do not turn an ordinary rerun into an operating-system installer or disk repair operation.

P13 owns effective guest/gateway containment and firewall qualification.
P14 owns runtime realization, capacity admission, and the four lifecycle operations.
P15 owns authorized participant access; P16 owns complete release orchestration.
P17 owns coordinated recovery and monitoring; P18 alone opens qualified support.
P12 must supply usable host mechanisms without claiming those later outcomes.
Its declared dependencies are P01 and P04; do not silently require P03's Ceph or RGW services.

The trust flow is operator input and verified release → authenticated host transport → observed physical identity → bounded foundation effects → retained custody/readback.
OpenBao supplies scoped secret custody and certificate services through P04.
Future runtime callers receive only restricted API authority; neither guests nor gateways receive operator SSH keys or hypervisor credentials.

## Canonical owners to reuse

| Concern | Existing owner and boundary |
| --- | --- |
| Installation intent | `shifter/installation/loader.py`, `schema.py`, `settings_onprem.py`, and `onprem_inventory.py` own parsing, closed models, references, IPv4 networks, physical identities, and limits. |
| Publication | `installation/publication.py`, `contract/_specs.py`, `contract/_outputs.py`, and `published_contract/` own current schemas, secret classification, and output destinations. Preserve frozen contract snapshots. |
| Release trust | `installation/onprem_release.py`, `scripts/bootstrap/onprem_artifacts.py`, and `gcp_provenance.py` own exact pins, copied-byte verification, signer policy, and source revision. |
| Command execution | `scripts/bootstrap/deploy.py`, `cli.py`, `gcp_process.py`, `onprem_bootstrap.ansible_environment`, and `onprem/ansible.cfg` own command dispatch, process isolation, timeouts, and Ansible configuration. |
| Host access and private files | `onprem_access.py`, `gcp_inputs.private_workdir`/`write_private_file`, and `onprem_state.read_private_bytes`/`write_private_bytes` own confined references and private transport/custody. |
| Installation state | `onprem_state.FoundationState` and `foundation_state` own exclusive locking, installation binding, generation checks, and durable checkpoints. `onprem_storage_custody.py` illustrates component-specific custody under that lock. |
| Certificate and secret administration | `onprem_openbao.py`, `onprem_openbao_client.py`, and `onprem_openbao_pki.py` own P04 operator authentication, bounded HTTPS, scoped KV/PKI, and rotation. Do not copy their service-specific protocol into a generic controller. |
| Diagnostics | `InstallationConfigError`/`ConfigIssue`, `DeploymentInputError`, and `cli._onprem_failure_reasons`/`_report_onprem_failure` own safe bootstrap failures. Application HTTP errors remain with `shared.api.errors` and `shared.errors`. |
| Future runtime | `docs/design/range-backend-interface-2870.md`, provisioner `realization/backend_interface.py`, `shared/capacity/contract.py`, and Engine `services/_capacity` own runtime effects and capacity/reservation semantics. P12 does not import these application services. |
| Checks | `docs/dev/testing.md`, installation/bootstrap tests, `.github/quality-path-filters.yaml`, `.pre-commit-config.yaml`, and the ADR guard own test selection and enforcement. |

Keep inventory intent, observed host state, retained ownership, and runtime reservations distinct.
Do not create a second configuration loader, backend registry, SQL host model, exception hierarchy, secret port, or lifecycle state machine.
Keep installation code independent of Django, Engine, and private pack adapters.

## Concrete gaps and design constraints

### Host and storage admission

`RangeHost` already declares serials and vCPU, memory, range, and slot limits.
These are operator bounds, not measured allocatable capacity or ownership evidence.
The data-disk list permits more than two members but declares no topology.
Use one explicit supported mirror layout; reject ambiguous extra disks rather than guessing stripes or RAID layouts.

`authenticated_access` currently selects only `platform_hosts`.
Reuse its fingerprint checks with an explicit host-selection seam; preserve its platform default and separate selected credentials where required.
Do not duplicate the SSH implementation, disable strict checking, or trust `ssh-keyscan` without matching the admitted fingerprint.
Host names permit characters that need checking against SSH/Ansible alias syntax; do not interpolate unchecked identifiers into directives or templates.

`onprem_hosts.verify_host` and `onprem/observe_host.py` encode Ubuntu 24.04, RKE2, platform networking, and one Ceph-reserved data disk.
They are not Proxmox validators.
Reuse transport and applicable identity checks, with range-specific observations and native storage verification.
Never weaken platform validation to make a Proxmox observation pass.
Reject missing, malformed, duplicate, foreign-owned, or ambiguous observations before effects.

Verify actual installed Proxmox/OS/kernel versions, hardware and machine identities, boot/data serials, virtualization support, time synchronization, and capacity headroom.
Configured placement bounds cannot exceed observed usable resources after host, ZFS, gateway, and storage reserves.
Unknown capacity denies placement; a total across hosts cannot admit a range that fits on none.

Encrypted guest datasets do not prove encrypted boot storage.
Verify persistent credentials, `/etc/pve`, logs, temporary files, swap, crash dumps, and guest volumes against their actual backing.
Record unavoidable bootloader/EFI exposure and protect key material independently of those partitions.
Do not assume the stock ISO encrypts the selected boot layout.
Choose and document one supported installation route against the exact admitted Proxmox release before host effects.
If that route cannot satisfy boot encryption and recovery, stop rather than substituting a plaintext root or an unreviewed conversion script.

Retain pool GUID, dataset/encryption-root identity, mirror members, storage ID, and installation ownership.
Verify ZFS encryption, key status, mirror health, usable space, and Proxmox storage readback, not only creation output.
Deny unintended default unencrypted storage and storage paths outside the admitted dataset.
No automatic import, wipe, force-create, member replacement, key regeneration, or adoption of foreign state on rerun.
Manual cold-start key entry is acceptable; independent recovery must work while OpenBao is unavailable.
Never leave the only unlock key on the encrypted host or solely inside a dependent service.

### API authority, image custody, and network slots

Operator installation authority and runtime API authority are separate identities.
Privilege separation must be enabled, with effective rights checked for both token and backing user.
Use explicit deployment-owned VM pools, storage IDs, host identities, and network-slot permissions.
Avoid root-backed runtime tokens, inherited administrator grants, host shell, node administration, package installation, and host-network mutation.
Runtime authority must not edit host files, install hooks, attach arbitrary host devices, or select unapproved storage/networks.

Verify denied API calls as well as successful calls against the pinned release's method permission checks.
If the required runtime API cannot express these bounds, resolve the permission gap before broadening privileges.
An SSH relay remains an operator mechanism, never the runtime substitute for a restricted API.

API endpoint and server-name trust belong to typed host intent; certificates come from the admitted CA/PKI path.
Bind requests to admitted management endpoints, with verified CA and hostname, bounded responses/timeouts, and no redirects or arbitrary URL input.
Do not reuse the doctor's public-address restriction for deliberately private management hosts or weaken that restriction globally.
Token rotation must verify consumer adoption before old-token revocation; interrupted token creation requires reconciliation of one-time secret custody.
Do not recreate tokens on every retry or retain passwords as a runtime fallback.

The current release manifest has `components.proxmox` and `components.range_os`, but no complete range payload or guest-image inventory.
Extend that canonical release owner for consumed media, packages, templates, helper artifacts, and approved public images as necessary.
A version string or HTTPS origin alone does not prove acquisition integrity or approved provenance.
Verify staged bytes and immutable installed identities; bind source, architecture, digest, provenance, and local template/volume identity.

Do not import arbitrary URLs, use `latest`, or treat a catalog filename as approval.
Untrusted image metadata must not enable snippets, hooks, host mounts/devices, or executable host configuration.
Containers, when supported later, run inside guest VMs; Proxmox LXC is not the participant boundary.
Private pack images, recipes, names, credentials, and evidence stay in the owning repository.

`network_slot_limit` is a count, not a network definition, reservation, or containment proof.
Add only the typed range-host interface/transit and slot bindings needed by the supported profile.
Validate uniqueness, segment membership, usable addresses, disjoint assignments, interface existence/MTU, and aggregate transit-pool capacity.
Do not infer physical links from a CIDR or reuse `platform_interface` for range hardware.
Preallocate bounded host-local Simple-zone slots with no physical uplink or management address on guest bridges.
Retain exact host/zone/VNet/bridge identities and baseline ownership for P13/P14.

Reserve enough slots for all subnets in a complete range, not necessarily one slot per range.
Exhaustion fails placement; it never grants network creation rights to runtime callers.
P13 must verify effective external firewall denial, including IPv6 and gateway compromise, before any guest workload admission.
P14 must retain reservations after uncertain cleanup and release slots only after guest, gateway, and firewall baseline readback.

### Persistence and extension seams

Use the existing installation lock and safe component custody for pool, token-ID, certificate, image, and slot metadata.
Keep secret values in scoped OpenBao or independently protected recovery custody, outside the ordinary journal and reports.
`ContractCustody` is a closed platform contract, not a range inventory registry.
Do not add range components to its completed workload duties or rewrite its observed baseline.

Adding typed settings or changing the release changes the root-configuration hash.
Current predecessor transitions are specific to storage/OpenBao and completed platform contracts.
P12 needs an explicit authorized transition preserving installation identity, existing contracts, and exact predecessor intent.
Do not reset the journal, accept any old binding, or require Ceph solely to acquire a ready platform journal.
Handle the P01/P04 → P12 path and installations with existing P03 custody without losing that custody.

A checkpoint is progress evidence, not proof that a remote API effect completed.
Persist safe intent before effects and reconcile observed ownership after interruptions; unknown outcome cannot authorize deletion or capacity reuse.

Use typed installation and release data for selected hosts, approved pins/images, storage IDs, pools, slot mappings, CA identities, and bounded lifetimes.
Stable mappings must survive inventory reordering and credential/certificate rotation.
A second host, a new approved image, or normal certificate rollover must not require another installer or edits to canonical command templates.
Do not expose arbitrary Ansible variables, policy text, shell fragments, plugin paths, or Helm overrides as extension points.

## Cross-cutting gates

| Layer | Required treatment |
| --- | --- |
| Input and published shapes | Reuse duplicate-key/merge rejection, strict closed models, sanitized validation, reference grammar, IPv4 separation, and current JSON/Python schema parity. Regenerate current publication; preserve frozen snapshots. |
| Artifact and workflow gates | Reuse provenance, staged-byte verification, exact tooling revision, and isolated Ansible. Reconcile any new command with `deploy.py`'s pre-import release gate and `cli.py` dispatch; their current command spellings differ. Test executable entrypoints, not only direct handlers. |
| SSH and HTTPS authentication | Match admitted SSH fingerprints and TLS hostname/CA independently. Certificate rotation cannot silently replace the SSH trust anchor; neither is application authorization. |
| Secret references and destinations | Use confined `env:`/`file:` resolution; `prompt` is not implemented by `reference_value`. Keep references, public CA material, and secret values separate. `GeneratedOutput` forbids secret values in Helm values, ConfigMaps, plans, generated files, or dry runs. Private operator custody is a separate boundary. |
| OS/process visibility | Reuse `ProcessRunner`, fixed argv, private files/stdin, isolated environments, and timeouts. `sensitive=True` hides streams, not argv logging or process listings. No tokens, authorization headers, unlock keys, or secret-bearing remote commands in argv. Disable tracing, Ansible diffs, and secret callbacks. |
| File and interpretation safety | Use private directories/files, descriptor-based no-follow reads, bounded content, atomic durable writes, and temporary-copy cleanup. Serialize structured data; do not reinterpret operator/image content as shell, Jinja, SSH directives, or command options. |
| Native authorization and networking | Verify effective Proxmox ACLs, token separation, storage/pool/slot bounds, host firewall baseline, and management reachability restrictions. No guest API, console, host-shell, management interface, or installation authority. |
| Runtime env/config/admission | P12 introduces no application process projection. Keep experimental bundle capabilities empty and backend startup denial intact. P10/P11/P14 own future runtime wiring through `runtime_inventory`, `shared/cloud/sensitive_env.py`, `config/env-manifest.json`, chart schema, Job builders, launcher RBAC, and exact admission allowlists. Check sensitive classification explicitly; token-like names alone do not ensure it. |
| Error envelopes | Reuse installation/bootstrap errors with value-free messages and suppressed foreign exception chains. Bound and sanitize HTTP, JSON, TLS, subprocess, and Ansible failures. Never include API response bodies, headers, image credentials, keys, or secret reference values in stderr or retained reports. |
| Observability | Reuse bootstrap stage reporting and native Proxmox task/audit evidence. Record safe owner IDs, task outcomes, version/digest identities, expiry, capacity, and storage health. Bound retention; P17 owns complete collection/alerts. Health or a successful task status cannot grant runtime authority. |
| Repository enforcement | Preserve `.importlinter`, ADR-030 containment, ADR-066 authority, ADR-069 repository identity, ADR-075 scope, quality-path ownership, and existing security checks. Guardrail edits need matching ADR documentation. No Kubernetes privilege exception is needed for external range hosts. |

## Evidence and limits

Use existing recording-runner and installation/bootstrap test seams for mismatch, malicious input, secret-sentinel, interrupted-effect, locking, binding-transition, and repeat-run cases.
Check argv, child environments, logs, stderr, tracebacks, and durable files for secret exposure.
Exercise cross-token/pool/storage/slot denial, expired/wrong-CA/hostname rejection, foreign disk/pool refusal, over-capacity inputs, and provenance substitution.

Native tests must verify real ACL enforcement, installed versions, encrypted reboot/unlock, ZFS mirror/storage readback, key recovery, image import integrity, and persistent slot baselines.
Positive controls must establish that denial probes reached an otherwise reachable service.
Unit tests and rendered Ansible files do not establish host encryption, API confinement, or guest containment.
No live-host evidence was collected for this preflight.

Run targeted installation/bootstrap tests, current contract parity, explicit-path prose checks, and the full ADR guard for the implementation.
Use native Ansible syntax/configuration checks for delivered roles, with pinned tooling.
Run additional stack-native checks from `AGENTS.md` only for affected subsystems; mutation tests remain in CI.
Record missing hardware/service evidence explicitly before claiming acceptance, and keep support closed through P18.

## Non-goals

No runtime backend activation, guest lifecycle controller, capacity reservation database, gateway implementation, participant console, or application identity redesign belongs to P12.
No customer hypervisor integration, air-gap support, cross-host range, live migration, automatic guest failover, arbitrary BMC integration, or generic host manager is introduced.
No public telemetry, new artifact hosting service, copied private scenario assets, or cloud fallback is authorized.
The selected storage and boot route must satisfy ADR-075; this note grants no security exception.

## Native references

These upstream sources explain semantics, not qualification of the selected release.
Verify the exact admitted version before using its APIs, installer behavior, encryption layout, or firewall engine.

- [Proxmox user management](https://github.com/proxmox/pve-docs/blob/master/pveum.adoc): token separation and method-specific permissions.
- [Proxmox SDN](https://github.com/proxmox/pve-docs/blob/master/pvesdn.adoc): zones and VNets.
- [Proxmox ZFS](https://github.com/proxmox/pve-docs/blob/master/local-zfs.adoc): native encryption constraints.
- [Proxmox installation](https://pve.proxmox.com/pve-docs/chapter-pve-installation.html): verify supported installation and boot behavior against the admitted release.
