# Dedicated Ceph storage preflight (#3095)

This explanation constrains P03, [issue #3095](https://github.com/OpenRAE/bigrae/issues/3095), before implementation.
Source baseline: `48ef2bf08879954855ea631a6f7404f7a4b21a51`, inspected on 2026-12-17.
It applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md) and the [accepted design](on-prem-deployment-design-3083.md).
The [delivery boundaries](on-prem-deployment-delivery-3083.md) remain authoritative.
This record grants no workload privilege, runtime capability, deployment qualification, or implementation sequence.

## Ownership and existing contracts

P03 supplies installation-owned Rook/Ceph RBD and RGW services on the three platform hosts.
Rook owns Ceph reconciliation; CSI owns volume provisioning and attachment.
The existing release deployer owns installation authority and recovery custody.
Do not introduce a second installer, storage controller, backend registry, or application persistence layer.

| Concern | Canonical incumbent and required reuse |
| --- | --- |
| Operator intent | `installation.loader.load_root_config`, `RootConfig`, `OnpremSettings`, and `OnpremInventory`; extend their closed models for actual storage inputs. |
| Release identity | `OnpremReleaseManifest`, `ArtifactPin`, and `onprem_artifacts.verified_manifest` / `copy_verified`; extend complete consumed-artifact verification. |
| Host transport | `onprem_access.authenticated_access`, `HostAccess`, and `reference_value`; retain fingerprint checks and confined private references. |
| Execution | `deploy.py`, `cli.py`, `onprem_bootstrap.py`, `ProcessRunner`, and the existing Ansible roles and isolated environment. |
| Durable ownership | `onprem_state.foundation_state`, generation checks, durable private writes, and `ContractCustody`; preserve installation and cluster identity. |
| Admission | `onprem_policy.py`, `onprem_kube.py`, and `onprem_native.py`; reuse verified contract derivation, API defaulting, predecessor verification, and denial probes. |
| Future object consumers | `shared.contracts.cloud.types.ObjectStorage` and `SecretsStore`; platform and provisioner already re-export these protocols. P08 owns RGW adapters. |
| Failures and logs | `InstallationConfigError` / `ConfigIssue`, `DeploymentInputError`, and the CLI's sanitized reason categories; `shared.contracts.cloud.exceptions` and `log_sanitize` for later adapters. |

RBD volumes, RGW objects, domain records, and backup copies have different duties.
A PVC is not an object-storage implementation; a bucket is not a tenant authorization boundary by itself.
Ceph replication is not backup, and Ceph credentials cannot grant application permissions.
Principal, ResourceScope, credential ceilings, OpenFGA, upload leases, and finalization remain with their existing application owners.

## Foundation conflicts that need explicit treatment

The current foundation is deliberately closed to storage installation.
P03 must resolve these conflicts without weakening the P02 guarantees:

- `onprem_hosts._verify_data_disk` accepts only an unused whole disk without signatures, children, or mounts.
  A successful Ceph installation therefore fails the current foundation rerun.
  Distinguish initial raw admission from retained Ceph ownership through the existing host-verification boundary.
- `FoundationState` binds the journal to the complete root configuration, including its release digest.
  Adding storage settings or changing that digest cannot silently reuse the current binding.
  Define an explicit predecessor transition that preserves installation identity, retained contracts, and generation checks.
  Do not delete the journal, rewrite its binding blindly, or allocate a fresh installation identity.
- `ContractCustody` rejects new duties after completion; its schema and completion predicate use the closed P02 `DUTIES` set.
  Adding Rook entries would also make previously complete contract sets invalid.
  Extend the existing custody mechanism with an explicit compatible storage-stage transition; never relearn changed live specifications.
- `system_pod_policy` covers only `kube-system` and `bigrae-system`, with Kubernetes controller callers and complete PodSpec equality.
  A new privileged storage namespace receives no coverage automatically.
  A second Deny policy cannot override a denial from the existing policy where their scopes overlap.
- `onprem_native.release_workloads` covers only Deployments and DaemonSets from native foundation Helm releases.
  Rook creates additional workloads from CRDs, including device preparation Jobs and changing daemon identities.
  Its output is not fully described by the operator chart's Pod templates.

## Storage ownership, durability, and operating limits

Select only the three declared platform nodes and their exact reserved data disks.
Never use `useAllNodes`, `useAllDevices`, broad device filters, or device enumeration order as installation authority.
Resolve a stable device path against observed serial, physical ancestry, boot backing, signatures, and installation ownership immediately before preparation.
Initial preparation requires explicit host/disk confirmation, bound to the retained installation and operation.
Record intent durably before effects; reconcile an interrupted preparation against actual Ceph identity before retrying.
Unknown, foreign, ambiguous, or partially owned devices require refusal or explicit recovery, never automatic wiping or adoption.

Retain cluster FSID, host/disk identity, OSD identity, and relevant resource ownership in existing operator custody.
Compare live resources to that record on rerun; Kubernetes labels alone cannot prove disk ownership.
Preserve encryption keys and recovery access when cleanup is uncertain.
Normal installation retries and failed Helm operations must not trigger disk cleanup or destructive uninstall.

Use the pinned Rook release's native encryption path for the reserved raw whole disks.
Do not preformat them or assume an existing LUKS mapper is a supported OSD input.
Bootstrap monitor state needs encrypted host backing independent of the Ceph volumes it enables.

Use three host-separated replicas for RBD and every RGW data and metadata pool.
Read back actual pool rules and placement, not only desired CRDs or a default pool size.
Place three monitors on separate hosts, and distribute gateways and required service replicas for one-host survival.
Reserve CPU, memory, and disk headroom alongside control-plane and application duties.
The pinned release must make its minimum-write-replica policy explicit; two surviving replicas must support the accepted one-host failure test.
Never lower safety to one replica to obtain readiness.

Three hosts cannot restore three host-separated copies while one host remains absent.
Report that degraded limit and require verified recovery before claiming normal redundancy.

Separate the shared physical capacity budget from pool, bucket/user, and Kubernetes namespace quotas.
Account for replicas, retained object versions, multipart uploads, recovery, logs, and metadata growth.
Native quotas and storage-full errors do not provide an atomic application admission reservation.
Expose bounded capacity/health observations for later admission owners; P08/P11 retain upload and provisioning admission responsibilities.
Set and read back native near-full, backfill-full, and full behavior without bypassing Ceph safeguards.
Test bounded failures, cleanup of incomplete writes, retained readable data, and recovery after space returns.

Keep object versioning enabled and preserve pools and customer volumes by default.
Choose reclaim and deletion behavior explicitly for StorageClasses, bucket resources, and Ceph CRs.
Do not enable Rook destructive cleanup confirmations or remove finalizers to make convergence succeed.
Data deletion, disk replacement, and foreign-cluster recovery require separate authority from routine installation.

## Cross-cutting security gates

| Layer in scope | Required treatment |
| --- | --- |
| YAML and input shapes | Reuse duplicate/merge rejection and frozen, extra-forbidden models. Use strict bounded counts, units, endpoint names, and secret references. Do not accept arbitrary chart values as operator configuration. |
| Model errors and publication | Use canonical sanitized Pydantic conversion, including unknown-key redaction. Regenerate applicable published schemas and test parser/schema parity; preserve frozen compatibility snapshots. |
| Release supply chain | Verify signed manifest, source revision, exact chart/CRD payloads, operator/Ceph images, CSI drivers, sidecars, and hooks before effects. Existing `stage_artifacts` stages only foundation files; `rook` and `ceph` pins alone are insufficient. |
| Physical hosts and disks | Preserve SSH fingerprints, hardware/boot identity, encrypted host paths and swap, and exact disk consent. Rook device preparation is privileged destructive authority. |
| Encryption and recovery | Enable and read back OSD encryption; retain keys outside their sole encrypted dependency. Host boot LUKS, OSD encryption, RGW HTTPS, and Ceph transport protection are separate checks. |
| Kubernetes authorization | Limit Rook, CSI, provisioning, and consumer identities to their duties. Review CRD, workload, Secret, RBAC, admission-policy, namespace mutation, and Pod creation authority. Never give workloads cluster-admin. |
| Privileged workload admission | Deliver a scoped ADR-006 amendment with effective controls before privileged storage workloads ship. Preserve restricted application/jobs/plugin/preparation namespaces and protected policy mutation. |
| Environment and Secret shapes | Keep credentials in Kubernetes Secrets or approved secret custody. References and public endpoints may be configuration; credential payloads must not enter Helm values, ConfigMaps, release data, or generated public outputs. |
| Process and OS exposure | Use private files or stdin, fixed argv, isolated child environments, and Ansible `no_log` for sensitive tasks. `ProcessRunner.run(sensitive=True)` hides failure streams but still logs argv; it cannot protect an argv credential. |
| Network enforcement | Reuse `onprem_config.firewall_configuration`, namespace default denial, and Cilium protection. Add only named required peers/ports for the selected network mode, including host-network CSI clients. Prove permitted and denied packets. |
| TLS and endpoint validation | Verify full CA chains and DNS SANs for operator and consumer endpoints. Disable plaintext RGW access; never use insecure verification flags. Trust must reach Rook's own RGW client as well as future application clients. |
| Credential scope | Separate storage administration, CSI, bucket consumers, and recovery duties. Deny anonymous/public access and cross-bucket operations; consumers receive no RGW administration or Ceph master key. |
| Error envelopes and observations | Preserve sanitized CLI reasons and retained stage reporting. Emit bounded health/failure categories without raw tool exceptions, credentials, certificates' private keys, signed URLs, or object contents. |

P03 precedes P04 OpenBao.
Initial storage keys and RGW certificates therefore need operator-held bootstrap custody and trust independent of OpenBao.
Kubernetes Secret encryption protects cluster persistence; it does not replace independent key recovery custody.
Keep a reference-based handoff for P04/P10 rotation and PKI without making storage availability depend on its own unavailable secret service.

Do not introduce a substitute secret manager or an unverified cloud credential fallback.

Rook-generated Pods need contracts derived from verified release behavior and admitted installation facts.
Enumerate actual operator, CSI, sidecar, monitor, manager, OSD, preparation, and RGW duties for the pinned release.
Include auxiliary containers, service-account projections, env `value` versus `valueFrom` shapes, host paths, mounts, capabilities, and real controller callers.
Constrain mutable CR inputs and their writers so an authorized operator cannot become a route to arbitrary host execution.

Do not trust service-account or image equality alone, namespace exemptions, live-template capture, or unbounded PodSpec substitutions.
Check contract-count, per-duty, serialized-size, CEL expression, and API evaluation limits against the complete storage inventory.
If exact P02 contract derivation cannot cover required Rook behavior, resolve that limitation in the scoped ADR amendment before shipping.

Prefer the existing protected Pod network for Ceph daemons where the pinned release supports it.
If host networking is required, document exact host-firewall allowances and transport encryption outside ordinary Pod NetworkPolicy enforcement.
Disable unused CephFS, discovery, dashboard exposure, toolbox workloads, and optional operators unless their required duty is explicitly reviewed.

## Extensibility and consumer boundary

Keep release-owned software pins and reviewed workload contracts separate from typed operator storage intent.
The extension points belong in `OnpremSettings`, `OnpremReleaseManifest`, and the existing generation-bound custody mechanism.
Use bounded named storage duties for pool/bucket quotas, consumer references, endpoint hostnames, CA references, and retention settings.
An additional bucket or credential rotation must not require copying an installer or editing a canonical manifest's embedded credentials.
Do not add a generic provider framework, arbitrary topology support, or a pluggable admission language.

P08 must consume the existing `ObjectStorage` contract and canonical cloud exceptions.
The current AWS implementation already accepts an endpoint, but also assumes virtual-host addressing, AWS owner semantics, and ambient SDK credentials.
It is not proof of an admitted RGW adapter.
Preserve version-bound bounded reads, finalization checks, atomic destination creation, and race refusals from the accepted design.
Infrastructure tests must not imply those application semantics are complete.

Future browser uploads need an explicit RGW hostname, matching TLS, exact-origin CORS, and compatible signed addressing.
Keep internal service endpoints distinct from browser-reachable names.
Do not expose an RGW administrative endpoint or widen application CSP to make an upload test pass.
Future runtime bindings must pass `GeneratedOutput` sensitivity/destination rules and `shared.cloud.sensitive_env.split_env` classification.
Names such as an access-key identifier do not automatically classify as secret material; verify each actual binding before publication.
P03 leaves the existing `onprem` runtime, factory, and shell secret-hydration denials intact.

## Verification and delivery boundaries

Reuse installation parser/publication tests, bootstrap recording fakes, journal/custody interruption tests, and the isolated real API-server admission harness.
That harness lives in `test_onprem_policy_apiserver.py`; default bootstrap pytest excludes integration tests.
Run explicit positive and negative admission tests with actual controller identities and all required storage workload variants.
Exercise changed image, caller, Secret binding, mount, privilege, CR input, and ephemeral-container refusals.
Use targeted mutation testing for the new ownership, admission, and secret-routing predicates; happy-path snapshots cannot establish their safety.

Use native checks for Ceph quorum, FSID, device/encryption mapping, CRUSH placement, pool replication, gateway TLS, credential scope, and bucket versioning/quotas.
Require real RBD write/read/remount and RGW object readback across a host loss, return, and recovery.
Document full-storage and wrong-CA failures with positive controls.
Retain synthetic tests locally and approved live evidence in its owning installation; never publish private topology, credentials, or scenario evidence.
Absent hosts or service evidence leave acceptance unproved; unit tests and rendered files cannot close that gap.

Run the full ADR guard and applicable package, import, chart, policy, and configuration-security checks from `AGENTS.md`.
Preserve `.github/quality-path-filters.yaml` ownership and existing local/CI routing for new artifact paths.
Chart changes retain Helm rendering, kube-linter, Conftest, and pinned schema validation.
Rook CRDs need their release-matched schemas; do not skip unknown kinds globally to get a green result.
Update operator/reference documentation and its ADR-022 coverage mapping when implementation adds the service.

P03 does not implement P04 OpenBao, P08 application/provisioner adapters, P11 application admission, P16 full lifecycle orchestration, or P17 coordinated backups/monitoring.
It must provide safe installation reruns and native storage health observations needed by those owners.
P18 alone opens qualified dedicated support.
Customer storage integration, air-gap deployment, arbitrary host counts, CephFS, multisite replication, guest shared storage, and automatic disk destruction remain outside scope.

## Native references

Verify options against the selected release, not floating examples:

- [Rook CephCluster reference](https://rook.io/docs/rook/latest-release/CRDs/Cluster/ceph-cluster-crd/): device selection, OSD encryption, transport protection, and destructive cleanup settings.
- [Rook block-pool reference](https://rook.io/docs/rook/latest-release/CRDs/Block-Storage/ceph-block-pool-crd/): replication, failure domains, and pool quotas.
- [Rook object-store reference](https://rook.io/docs/rook/latest-release/CRDs/Object-Storage/ceph-object-store-crd/): TLS trust, gateway placement, and pool retention.
- [Rook object-user reference](https://rook.io/docs/rook/latest-release/CRDs/Object-Storage/ceph-object-store-user-crd/): native user settings and quota controls.
