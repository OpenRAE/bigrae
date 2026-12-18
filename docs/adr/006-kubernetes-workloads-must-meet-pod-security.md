# ADR-006: Kubernetes workloads must meet Pod Security Standards

## Status

Accepted.

## Scope

`platform/charts`

## Decision

All Kubernetes namespaces enforce the restricted Pod Security Standard.
Workloads must define security contexts, and each namespace must have
NetworkPolicies.
The dedicated on-premises foundation and storage amendments (ADR-006-R5, #3094; ADR-006-R6, #3095) are the only exceptions.
They admit only exact reviewed system workloads in kube-system, bigrae-system, and rook-ceph.

## Rules

### ADR-006-R1

Every Shifter namespace carries the pod-security.kubernetes.io/enforce label.
The deploy commands create the platform and jobs namespaces outside the Helm
release with the restricted labels (scripts/bootstrap/gcp_control_plane.py on
GCP, scripts/bootstrap/aws_rollout.py on AWS). Each Namespace template in the
chart carries the labels (the k8s-pss-labels pre-commit hook).

### ADR-006-R2

The chart is the only Kubernetes renderer (ADR-007). Pod, container, and
init-container securityContext on every Deployment in the helm-template-rendered
output of platform/charts/shifter for each supported profile values file must
enforce the restricted PSS profile: pod-level seccompProfile RuntimeDefault; per
container/initContainer allowPrivilegeEscalation false, capabilities drop ALL
with no capabilities.add, readOnlyRootFilesystem true, runAsNonRoot true,
privileged not true, container-level seccompProfile (when set) equal to
RuntimeDefault, and positive runAsUser/runAsGroup integers (booleans rejected).
Pod-level inheritance for runAsNonRoot/runAsUser/runAsGroup is honored.
Conftest enforces this rule with platform/charts/policy/pod_security.rego in the
chart-lint-security CI job and the chart-policy pre-commit hook.

### ADR-006-R3

Each Shifter Kubernetes namespace must have a default-deny NetworkPolicy
covering both ingress and egress, and Shifter NetworkPolicies must use explicit
service CIDRs instead of broad internet egress ranges. Egress proxy amendment
(#2090): the one exception is a designated credential-less CONNECT egress proxy
(content-egress, model-provider-egress). Its own boundary policy selects exactly
its component label, admits ingress only from named pods, allows only TCP 443,
and excludes 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16,
172.16.0.0/12, 192.168.0.0/16, 224.0.0.0/4 and 240.0.0.0/4. The proxy process
also refuses IP literals, rejects nonglobal DNS answers and pins the admitted
address. Every other pod reaches public hosts only through such a proxy.
Conftest enforces this rule with platform/charts/policy/network_policy.rego on
each rendered profile separately.

### ADR-006-R4

Creation of Jobs running as the privileged provisioner service account in the
jobs namespace and mutation of their per-intent sensitive-env Secrets must be
owned by one dedicated provisioner-launcher workload identity. Portal, CTF
scheduler, general workers, and the provisioner runtime identity have no
provisioner Job-launch or Secret mutation grant and mount no Kubernetes API
token; the provisioner Job also disables token automount while retaining the
selected provider's exact workload identity. RBAC, default-deny egress, runtime
configuration, and the fail-closed ValidatingAdmissionPolicy (equivalent across
every Helm render that enables the Kubernetes Job launcher, with
identity/namespace fields derived from canonical values) name one launcher
principal. Admission denies non-provisioner Jobs from that launcher and denies
provisioner Jobs unless they mirror the provider-selected KubernetesTaskRunner
profile: pinned image/pull policy and literal values, exact operation/identifier
grammar with an optional validated operation-generation UUID suffix,
deterministic task/Secret identity, required Secret-backed database bindings,
one non-indexed execution, exact bounded volumes/mounts, no auxiliary execution
fields, and canonical pod/container security. Structured non-secret runtime
values remain literal ConfigMap data and admission requires their exact value to
match platform-runtime; they never move to argv or the sensitive Secret. Dynamic
creates cannot be constrained with RBAC resourceNames known at deployment time;
use the dedicated principal, semantic admission, deterministic create-or-observe
identity, ownerReferences, and resourceNames only for fixed targets. Enforced by
effective-authorization, Helm override/parity, and rendered-CEL semantic denial
tests. Recorded by the architecture preflights for #1518, #1761, and #1826.

### ADR-006-R5

Dedicated on-premises foundation amendment (#3094). Only kube-system and
bigrae-system may use the privileged Pod Security level, and only for these
duties: the Cilium DaemonSet and operator, CoreDNS and its autoscaler, the two
RKE2 chart installation Jobs, and kube-vip. scripts/bootstrap/onprem_policy.py
DUTIES is the closed list of namespace, service account, and controller for each
duty. A fail-closed ValidatingAdmissionPolicy with a Deny binding admits a Pod
create or update, or an ephemeral container, in those namespaces only when the
caller is the expected controller identity and the complete Pod specification
equals a retained contract. The deployer derives each contract from verified
release inputs during the closed first bootstrap, keeps it in private
generation-bound operator custody, and never learns a contract from a changed
live workload. A temporary canonicalization namespace exists only during the
first bootstrap for server-side dry runs, and readiness requires its deletion.
Static control-plane Pods are outside API admission; host-file ownership, the
manifest set, and the running image digest are checked on each host. A Pod that
a node identity submits with the kubelet mirror annotation is outside the
policy, because it only records a static Pod. The bootstrap requires the API
server to enforce NodeRestriction, which limits a node to mirror Pods bound to
itself. RKE2 packaged charts outside these duties stay disabled. Application,
jobs, plugin, and preparation namespaces keep restricted enforcement and
default-deny NetworkPolicies. The cluster Pod Security configuration has no
username, namespace, or RuntimeClass exemptions. Rook and CSI receive no
privilege from this rule. Enforced by the real API-server admission tests and
the bootstrap behavior tests.

### ADR-006-R6

Dedicated on-premises storage amendment (#3095). Only rook-ceph may use the
privileged Pod Security level for storage services, and only for the closed
STORAGE_DUTIES inventory in scripts/bootstrap/onprem_storage_policy.py: the Rook
operator, the RBD CSI node plugin and provisioner, version detection Jobs, Ceph
monitors, managers, OSD preparation Jobs, OSD daemons, and RADOS Gateways. Host
namespace access in rook-ceph is bounded per duty: only csi-rbdplugin may use
hostNetwork and hostPID (for kernel RBD mount propagation), only
rook-ceph-osd-prepare and rook-ceph-osd may use hostIPC (for dm-crypt udev
semaphore synchronization), and rook-ceph-osd-prepare may mount host `/` only
read-only alongside each duty's reviewed hostPath prefixes. Two fail-closed
ValidatingAdmissionPolicies with Deny bindings govern this boundary from before
Rook starts: dedicated-storage-operator-inputs enforces Deny on CephCluster,
CephBlockPool, CephObjectStore, CephObjectStoreUser, and Rook StorageClass
objects (requiring digest-pinned Ceph image, explicit disks without useAllNodes
or useAllDevices or filters, encryptedDevice, msgr2 encryption, disabled
destructive cleanup and dashboard, three host-separated replicas with min_size 2,
pool retention, HTTPS-only RGW, bounded single-bucket consumer users with
maxBuckets 1 and no admin capabilities, and Retain StorageClasses with
ms_mode=secure); dedicated-storage-system-pods enforces Deny before
rook-ceph-operator is installed, admitting a Pod create or update, or an
ephemeral container, in rook-ceph only when the caller is the expected
Kubernetes controller identity and the complete Pod specification equals a
contract derived from the verified Rook chart and signed release
workload_templates in storage-configuration.json (instantiated only with
validated cluster scalar identifiers and API-server dry-run defaulting, never
promoted from live cluster Pod specifications, and dropping transient monitor
canary profiles at completion), while permitting metadata-only
garbage-collector finalizer updates without PodSpec changes. Storage contracts
live in separate content-addressed custody without modifying completed
ADR-006-R5 foundation contracts and never relearn changed live specifications.
rook-ceph carries a default-deny NetworkPolicy plus explicit DNS, daemon,
labeled RGW consumer, and CiliumNetworkPolicy reserved-entity rules for
kube-apiserver and host kernel-RBD traffic. Application, jobs, plugin, and
acquisition namespaces remain restricted. Enforced by release-schema API-server
admission tests, storage bootstrap behavior tests, and opt-in service-backed
acceptance tests.

## Enforcement

- pre-commit
- ci

## Evidence

- `scripts/bootstrap/gcp_control_plane.py`
- `platform/charts/shifter/templates/networkpolicies.yaml`
- `platform/charts/shifter/templates/validatingadmissionpolicy-provisioner-jobs.yaml`
- `shifter/shifter_platform/tests/platform/test_gcp_job_launcher_manifests.py`
- `.kube-linter.yaml`
- `.pre-commit-config.yaml`
- `platform/charts/policy/pod_security.rego`
- `platform/charts/policy/network_policy.rego`
- `shifter/shifter_platform/shared/cloud/gcp/task_runner.py`
- `shifter/engine/provisioner/Dockerfile`
- `shifter/engine/provisioner/terraform_base.py`
- [GCP Provisioner Launch Boundary Preflight (#1518)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-provisioner-launch-boundary-preflight-1518.md)
- `scripts/bootstrap/onprem_policy.py`
- `scripts/bootstrap/onprem_config.py`
- `scripts/bootstrap/onprem_kube.py`
- `scripts/bootstrap/onprem_static.py`
- `scripts/bootstrap/tests/test_onprem_policy_apiserver.py`
- `docs/architecture/on-prem-platform-foundation.md`
- `scripts/bootstrap/onprem_storage_policy.py`
- `scripts/bootstrap/onprem_storage_kube.py`
- `scripts/bootstrap/onprem_storage_custody.py`
- `scripts/bootstrap/tests/test_onprem_storage_policy.py`
- `scripts/bootstrap/tests/test_onprem_storage_cluster.py`
- `docs/architecture/on-prem-storage.md`
