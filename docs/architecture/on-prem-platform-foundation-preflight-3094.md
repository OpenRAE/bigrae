# Dedicated platform foundation preflight (#3094)

This explanation constrains P02, [issue #3094](https://github.com/OpenRAE/bigrae/issues/3094), before implementation.
Source baseline: `061e97c561379b909a9e14f46b0dd8be95fdd68a`, inspected on 2026-12-12.
It applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md) and the [accepted design](on-prem-deployment-design-3083.md).
The [delivery boundaries](on-prem-deployment-delivery-3083.md) remain authoritative.
This document adds no executable support, admission exception, or implementation sequence.

## Ownership and reuse

P02 owns the three Ubuntu 24.04 platform servers, their RKE2 foundation, Cilium, kube-vip, and effective foundation security controls.
Use release-owned Ansible roles invoked through `scripts/bootstrap/deploy.py` and its focused command modules.
Do not introduce a second installer, controller, backend registry, or independently editable Ansible inventory.
No dedicated foundation role currently exists; references to guest Ansible activity do not supply a host installer.

| Concern | Canonical incumbent and boundary |
| --- | --- |
| Installation intent | `shifter/installation/loader.py`, `schema.py`, `settings_onprem.py`, and `onprem_inventory.py`; derive automation inputs from their validated objects. |
| Artifact identity | `installation.onprem_release` owns exact release pins, separate from customer inventory. `gcp_provenance.py`, `gcp_oci.py`, and `gdc_tool_integrity.py` provide existing verification mechanisms. |
| Process execution | `scripts/bootstrap/gcp_process.py` already supplies `ProcessRunner`, timeouts, explicit environments, sensitive failures, and recording-test seams. AWS also reuses it. |
| Private input handling | `scripts/bootstrap/gcp_inputs.py` supplies `private_workdir` and exclusive-create `write_private_file`; AWS also uses them. |
| Deployment ownership | `gcp_lock.py`, `aws_deploy.py`, and `gcp_helm.py` demonstrate generation-owned locks, conditional acquisition, and refusal to adopt another owner's resources. Their cloud transports are not on-prem dependencies. |
| Application Kubernetes package | `platform/charts/shifter` owns application objects, restricted security contexts, network policies, launcher RBAC, and semantic admission. Do not copy these into Ansible templates. |
| Restricted namespaces and live probes | `gcp_control_plane.ensure_gcp_control_plane_namespaces`, `aws_rollout._apply_platform_namespaces`, and AWS network-policy readiness probes provide existing behavior to reuse where applicable. |
| Errors and diagnostics | `InstallationConfigError`, `ConfigIssue`, contract sanitizers, bootstrap error reporting, and `ProcessRunner(sensitive=True)` retain their separate configuration and execution responsibilities. |
| Test and quality ownership | Installation/bootstrap behavior tests, real API-server tests, `.github/quality-path-filters.yaml`, and the ADR guard own the existing checks. Extend these owners rather than creating a parallel quality lane. |

Keep provider-independent helpers where their current consumers can share them.
Their GCP-prefixed filenames do not justify copying implementations or importing application internals into installation code.
A small extraction is appropriate only when required by actual reuse.
Do not redesign the deployment framework or replace the existing exception families.

## Contract gaps and extension points

P01 validates intent but performs no SSH, secret resolution, disk inspection, or release verification.
Its host record has a management address and SSH fingerprint, not a platform address or interface binding.
`platform_vip` belongs to a different segment from management addresses.
Choosing the management interface or a conventional interface name would therefore invent missing authority.

Add only necessary typed platform-network and operator-access inputs to the existing closed on-prem models.
Bind each platform address/interface to its declared segment and actual host readback.
Include any required DNS, time-source, and operator-source inputs there; do not hide them in editable Ansible variables.
Retain IPv4-only validation, segment separation, uniqueness, reserved-address checks, and exact three-host topology.
Do not derive node identity from list order, assume inventory names satisfy Kubernetes name rules, or silently normalize colliding names.

The extension parameters are per-host platform bindings, declared source/destination flows, and release component pins.
A NIC change or approved version change must change validated data rather than commands, policy templates, or copied constants.
An additional foundation component needs a reviewed privilege entry, not an arbitrary privileges or extra-arguments escape hatch.
Keep observations, installation ownership, and journal generations separate from operator intent.
Regenerate current published schemas after model changes; preserve frozen contract snapshots and schema/Python parity checks.

The version manifest currently has one `ArtifactPin` per component.
That does not enumerate every RKE2 packaged image, chart dependency, installation script, or package dependency.
Bind the complete consumed artifact set to the verified release, with upstream signatures/checksums appropriate to each artifact type.
Reuse configured repository/owner signing trust and ADR-069 identity rules; do not hardcode a repository or registry namespace.
The synthetic manifest contains invented pins and cannot select a real installation.

Never execute a floating installer script, select a release channel, or install unpinned roles/collections from the network.
P16 owns full distribution and lifecycle orchestration; P02 must still refuse unverified executable inputs before any host effect.

## Host effects, storage, and recovery

Authenticate SSH against `ssh_host_key_sha256` before privileged readback or changes.
A collected public key must match that fingerprint before entering the private known-hosts file.
Key scanning alone is not trust; neither trust-on-first-use nor disabled host-key checking is acceptable.
Resolve only declared operator references, relative to the admitted input bundle, with containment and symlink checks.
`prompt` requires explicit operator input; a noninteractive invocation without material fails before mutation.
Keep bootstrap secrets independent of OpenBao, Keycloak, and other services that are not installed yet.

Before mutation, compare hardware identity, OS/architecture, boot-device ancestry, disk serials, mounts, holders, and existing ownership across all three hosts.
Resolve the exact physical disk from its serial; a device path, list position, or matching deployment name is insufficient.
Reject missing/ambiguous serials, foreign signatures, incompatible RAID/LVM layouts, and disks serving another duty.
Readback establishes facts; it does not authorize erasure.
Destructive authorization must bind deployment, physical host, exact disk, and intended operation.
Generic `--yes`, a copied input bundle, or an Ansible changed flag cannot supply it.

Use the accepted pre-cluster operator lock and private ownership journal before effects, even though P16 completes lifecycle orchestration.
Bind retained state to host fingerprints, deployment identity, admitted release, and journal generation.
Write durable private state atomically; retain enough identity to reconcile an interrupted step.
Lock contention, stale generations, foreign cluster membership, or lost ownership stop changes.
On rerun, inspect actual state before continuing; never recreate a cluster, format an existing volume, or rotate keys merely to converge.

Serialize restarts and membership changes so one automation run cannot remove etcd quorum.
Keep the journal and recovery references outside the cluster they recover.

Ubuntu boot installation establishes LUKS protection before foundation secrets are written.
P02 verifies encrypted backing for root, RKE2/etcd state, container state, logs, swap, and other persistent sensitive paths.
It must not attempt an unattended destructive conversion of an installed unencrypted boot disk.
Initial media or its explicit prerequisite must make this boundary clear; unencrypted hosts fail readiness.
Firmware/boot partitions and any other unencrypted paths must contain no recovery keys or secret material.
Cold-start operator unlock remains an operating limit; do not promise unattended recovery or depend on cluster-hosted unlock keys.

Reserve each platform data disk for P03; do not create a filesystem or a pre-opened LUKS mapper for Ceph.
The [Rook device contract](https://rook.io/docs/rook/latest-release/CRDs/Cluster/ceph-cluster-crd/#storage-selection-settings) does not support host-based encrypted mapper devices.
P03 owns raw-device OSD preparation and its dm-crypt encryption before data writes.
P02 records and verifies the reserved physical identity without wiping foreign content.
LUKS host protection, Kubernetes Secret encryption, Ceph encryption, and encrypted backups are separate controls.
One cannot establish another's readiness.

Keep kubeconfig, join tokens, certificate keys, and encryption recovery material private with independent operator custody.
Use the authenticated first server to obtain the secure join token for subsequent servers.
The [RKE2 token contract](https://docs.rke2.io/security/token) binds cluster trust and requires retention with datastore recovery material.
Reruns must not mint a different cluster identity or disclose token output.
Verify Kubernetes Secret encryption and consistent server encryption state through the installed RKE2 tools.

## System privileges and network enforcement

ADR-006 requires a scoped amendment in the implementation PR, together with the actual controls and their evidence.
This preflight does not relax its current rules.
The amendment must distinguish API-managed system workloads, host-managed static Pods, and restricted application workloads.
Record exact namespaces, service accounts, controller duties, release-derived image digests, capabilities, host paths, host networking, and required API permissions.
Include RKE2's bundled controllers and chart-installation Jobs, DNS, Cilium, kube-vip, and application Deployments.
Rook/CSI privilege entries become active with P03 and its verification, not through a prospective wildcard exemption.

Use restricted admission by default and retain enforced restricted application, jobs, plugin, and preparation namespaces.
Use the existing built-in `ValidatingAdmissionPolicy`/CEL pattern for precise system-workload admission.
Any less restrictive system namespace posture needs complementary fail-closed constraints on the exact permitted workload shapes.
RKE2's default [Pod Security configuration](https://docs.rke2.io/security/pod_security_standards) does not itself meet this design's system-component restriction.
Do not copy its blanket namespace exemptions or exempt controller usernames or RuntimeClasses.

An end-user request identity and a Pod's service account are different facts; controller-created Pods need both duties considered.
Names, labels, service accounts, and owner references alone are forgeable by a caller with corresponding create rights.
Combine exact specification checks with effective RBAC and protected namespace, policy, binding, and controller mutation rights.
Cover init containers, auxiliary execution, Pod updates, and ephemeral-container access; do not constrain only the primary image.
Policy evaluation failure must deny, and bindings must enforce `Deny` before readiness succeeds.

Static Pods start through kubelet and are outside the ordinary API admission path.
Protect their host files, installation identity, executable pins, credential mounts, and observed manifests at the host boundary.
A rejected mirror Pod does not prove that its host process stopped.
Do not copy kubeadm's administrator-kubeconfig mounts into a kube-vip deployment without RKE2-specific least-privilege review.
Bootstrap privileges must have an explicit retained or removed purpose; application identities receive none of them.

Select Cilium and its configuration before first cluster start.
Use RKE2's packaged chart and `HelmChartConfig` integration with release-verified pins; do not install a competing CNI controller.
Reject a Cilium manifest pin that disagrees with the packaged chart or its consumed image identities.

Choose one owner for ingress and virtual-IP announcements, disabling conflicting packaged defaults for the selected release.
Do not add another service VIP allocator or enable BGP.
The [RKE2 networking contract](https://docs.rke2.io/networking/basic_network_options) makes CNI/backend and cluster/service CIDR choices installation-time decisions.
Reject an incompatible existing cluster instead of changing these values in place.

Use the existing `pod_cidr` and `service_cidr`, and derive cluster DNS consistently.
Check host kernel prerequisites, forwarding, MTU, routes, time, DNS, and the active firewall behavior.
Document the selected kube-proxy posture rather than accidentally enabling both dataplanes.

All three platform servers also host trusted services.
Control-plane taints must leave the selected topology with schedulable service/storage capacity and reserved resources for quorum components.

ARP announcements use the declared platform interface and VIP, with duplicate-address and permitted-switch behavior checked.
Distinguish the HTTPS edge from Kubernetes API/registration listeners, even if they share the supplied VIP.
Allow API/registration, etcd, kubelet, and Cilium transport only between their required operator/node peers.
Pin TLS SANs to the admitted endpoints; never expose administrative listeners merely because application HTTPS must be reachable.
Application NetworkPolicies do not constrain every host-network process or host-forwarded packet.

Use host enforcement for those flows, preserving SSH recovery access and denying undeclared participant/range-transit access.
Retain both ingress and egress default denial, with exact DNS and service allowances.
Do not copy AWS/GCP metadata endpoints or broad public egress into dedicated policies.
Policy presence or a Ready CNI Pod is not evidence that packets are denied.

## Cross-cutting gates and evidence

| Layer | Required treatment |
| --- | --- |
| YAML, models, and publication | Use `load_root_config`, backend validation, duplicate/merge rejection, closed nested shapes, canonical semantic checks, and generated schema publication. No separate Ansible parser for root intent. |
| Secret references and destinations | Preserve `RequiredSecret`, `secret_reference_issues`, `GeneratedOutput`, and sensitivity/destination validation. Secret values cannot become Helm values, ConfigMaps, or a `GENERATED_FILE` output merely because a file is private. |
| Private execution files | Deployment custody files are separate from published runtime outputs. Use existing 0700/0600 helpers for necessary SSH keys, kubeconfig, and sensitive Ansible input; retain recovery material deliberately and clean temporary copies. |
| OS/process exposure | Fixed argv only; secrets travel through private files or stdin. No token, key, password, reference value, or root-config blob in process argv, remote shell commands, or `--extra-vars` literals. Use an isolated child environment and release-owned Ansible configuration/plugins. |
| Ansible interpretation | Generate structured inventory from typed values. Do not interpret operator strings as Jinja, shell, inventory syntax, arbitrary connection options, or plugin paths. Use `no_log` and disable sensitive diffs/callback output; never debug registered secret results. |
| Authentication and authority | Operator SSH/sudo and Kubernetes bootstrap identity grant infrastructure duties only. Preserve existing Principal, ResourceScope, credential ceilings, OpenFGA, immutable OIDC identity, and application admission boundaries without new bindings. |
| Runtime/environment shapes | Keep `bundle_onprem.capabilities` empty and current startup/factory denial intact. Chart `provider.name` and `engine.taskRunner` still do not support on-prem; `neutral` is no substitute. No application root-config mount or invented runtime environment projection. |
| Future runtime projection | P10/P11 own OpenBao/TLS bindings, process-role inventories, `config/env-manifest.json`, task construction, sensitive-env validation, and exact chart admission parity. P02 must not borrow cloud defaults to make a smoke deployment start. |
| Error envelopes | Keep configuration errors in sanitized `ConfigIssue` records and execution failures at the bootstrap boundary. Suppress sensitive child streams and exception chains; no raw Ansible/Pydantic/provider output, rejected values, or secret references in text/JSON diagnostics. Existing `shared.api.errors` and `shared.errors` retain HTTP ownership; add no parallel envelope or exception hierarchy. |
| Observability | Reuse bootstrap reporting and private bounded diagnostics. Record safe stage/result and ownership facts; retain restricted host/admission audit evidence without request/response secret bodies. Redaction alone does not hide argv from the OS. No external log or telemetry destination. |
| Management probes | `installation._doctor_seams` deliberately rejects private-address HTTP targets and redirects. Use explicit inventory-authorized, verified SSH/Kubernetes probes for foundation evidence; do not weaken that public-health SSRF protection. |
| Persistence/workflows | Use the installation lock/journal and native RKE2 ownership/readback. No application SQL model, broker workflow, operation DTO, or new domain lifecycle controller. Later Engine inbox/outbox, generations, reservations, and recovery reconciliation retain their owners. |

The current ADR Kubernetes guard renders only four AWS/GCP application profiles.
Its security-context check inspects Deployments, and network coverage discovers `shifter-` namespaces.
It does not establish coverage for system DaemonSets, static Pods, upstream chart outputs, or new foundation paths.
Validate consumed upstream chart output too; a shape-valid `HelmChartConfig` does not validate its embedded values or resulting Pods.

Extend the existing enforcement and quality ownership for the actual foundation artifacts without weakening current application checks.
Update ADR-006, its registry evidence, and enforcement documentation together when those controls ship.
Use exact, owned, expiring exceptions only where the repository exception mechanism is necessary.

Reuse `scripts/admission_apiserver/start.sh` and `tests/platform/test_admission_policy_apiserver.py` for real CEL compilation and denial tests.
The current harness is API-only, uses a privileged test administrator, and has no kubelet or Cilium dataplane.
It cannot establish controller-created Pod admission, effective least privilege, encrypted-host recovery, or network isolation by itself.
Test admission as the actual allowed/denied callers, including tampered system specs and ordinary workloads in system namespaces.
Test resulting Pods as well as workload templates; PSA enforcement happens at Pod admission.
Include policy/namespace tampering and interrupted bootstrap before policy activation.

Repeat installation against observed host state; inject interruption, conflicting ownership, changed fingerprints/disks, and lock contention.
Exercise meaningful mutation checks around refusal and authorization boundaries, not only rendered constants.
On a running RKE2/Cilium cluster, verify allowed and denied same-node/cross-node traffic with reachable positive controls.
DNS failure or an unavailable destination must not masquerade as policy enforcement.
Verify reboot/unlock behavior, retained cluster identity, three-server membership, effective host firewall, and encryption readback.
Record real-host evidence separately from unit, rendered-manifest, and API-only evidence.

Run the relevant checks from `docs/dev/testing.md`, installation publication checks, and the full repository ADR guard.
Changes to charts, Python imports, workflows, or Terraform also require their existing native checks in `AGENTS.md`.
Pin schemas and API-server tests to the selected RKE2 Kubernetes minor; existing v1.31 checks alone cannot qualify another version.
Document unexecuted live checks explicitly; absent evidence leaves acceptance unproved.

## Non-goals

P02 does not install stateful services, activate the application, implement Proxmox, or qualify participant containment.
P03 owns Ceph; P04 owns OpenBao; P10/P11 own native secrets and application admission; P16 owns full release lifecycle orchestration.
P17 owns coordinated backups and monitoring; P18 alone opens qualified dedicated support.
Do not advertise deploy/update/destroy or health capabilities until their actual implementation exists.
Customer infrastructure integration, air-gap support, BMC/switch automation, arbitrary topology, and unattended cold-start recovery remain outside scope.
Keep private scenario assets, identities, locations, and operational evidence in their owning repositories; use synthetic fixtures here.
