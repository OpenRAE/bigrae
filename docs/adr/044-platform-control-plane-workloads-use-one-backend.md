# ADR-044: Platform control-plane workloads use one backend-neutral Helm package

## Status

Accepted.

## Scope

`platform_packaging`

## Decision

The Shifter Helm chart is the canonical control-plane workload package for
supported Kubernetes backends. Root-selected backend bundles provision provider
prerequisites and render validated identity, edge, network, image, runtime, and
secret-reference values into the one chart. AWS platform deployments use EKS
plus Helm; the legacy ECS/EC2/ASG portal runtime and its compatibility path are
retired. Platform packaging, task delivery, range-substrate lifecycle, cloud
backend selection, and user identity remain distinct concerns. Issue #3051
records removal boundaries for the remaining legacy operator surface.

## Rules

### ADR-044-R1

platform/charts/shifter is the single canonical control-plane workload package
for GKE and EKS. Backend-specific Terraform and bootstrap code may supply
layered values and provider prerequisites, but must not fork the chart or create
an ad hoc kubectl workload deployment path; raw GCP manifests remain
supporting/parity evidence during migration.

### ADR-044-R2

The chart's neutral defaults must not emit provider-specific CRDs, annotations,
ingress classes, load-balancer/API CIDRs, image roots, or credentials. Backend
renderers project validated Terraform outputs and verified image digests into
schema-validated values. Secret payloads are prohibited from Helm values/history
and ConfigMaps and must flow through provider secret stores or Kubernetes
Secrets using the existing hydration boundary.

### ADR-044-R3

For root-configured backend=aws deployments, EKS is the canonical platform
compute without introducing an aws-eks backend. AWS range-substrate ownership
remains ADR-039 and Cognito/OIDC remains the user-identity boundary. When EKS
enables the Kubernetes provisioner Job launcher, it must use the existing
provider-neutral KubernetesTaskRunner mechanics with an AWS-specific
adapter/profile, exact-subject IRSA for the launcher and provisioner service
accounts, and the same dedicated-launcher RBAC, fail-closed admission,
restricted-PSS, and default-deny-network contracts required by ADR-006-R4; it
must not reuse GCP literal environment, Workload Identity, or range-cell
assumptions. That capability requires rendered parity and effective-permission
tests before it is enabled for an AWS profile.

### ADR-044-R4

Every supported provider values render must preserve ADR-006 restricted Pod
Security and default-deny network policy, least-privilege workload identity,
private placement, HTTPS edge policy, exact attested OCI digests, atomic/waiting
Helm rollout, and provider-appropriate health evidence. Branch names do not
select deployments; CI validates bundle examples and owned artifacts through an
explicit backend matrix while credentialed mutation remains explicitly invoked
and protected.

### ADR-044-R5

\[Retired with the legacy ECS/EC2 AWS portal runtime; clarified by #3051.] This
rule governed separate-state compatibility migration between ECS/ASG and EKS. It
does not authorize a legacy portal deployment or rollback path. EKS does not
adopt or destroy legacy state, and retirement does not authorize concurrent
control-plane writers or changes to range-substrate ownership.

### ADR-044-R6

For root-configured backend=aws deployments the EKS control plane composes over
the existing portal and range data plane and must not introduce a standalone EKS
data plane. The AWS EKS Terraform roots (platform/terraform/environments/\*/eks)
source cross-stack values (control-plane database endpoint and IAM-auth resource
id, portal Redis channel-layer posture, secrets KMS key, agent bucket, range
VPC/subnets/route table/availability zone, prebaked AMIs, and range/NGFW
instance roles) through native AWS data sources and SSM Parameter Store, never
terraform_remote_state, keeping the consumer loosely coupled to producer state.
The provisioner Job environment is one provider-neutral contract that AWS and
GCP emit identically into the backend-neutral chart's runtimeEnv ConfigMap
(ADR-044-R2), with secret payloads flowing only as references through the
existing in-process hydration boundary.

### ADR-044-R7

The EKS module owns the AWS Load Balancer Controller permission document. It
attaches the document only to the exact kube-system/aws-load-balancer-controller
IRSA role. Protected deployment inputs must not supply an arbitrary controller
policy ARN. Controller mutations stay constrained to the EKS VPC, the deployment
account and region, and exact cluster ownership tags. Where WAFv2 does not
support the ELB ownership-tag condition, they stay in the deterministic
\<cluster>-platform ALB ARN namespace. IAM actions and elasticloadbalancing:\*
are forbidden.

The Checkov policies CKV_SHIFTER_106 to CKV_SHIFTER_111 in
scripts/checkov_policies/shifter_iam_elb_scope.py enforce the same policy file.
The blocking `security-iac` job runs them and their focused negative tests.

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1324`
- [AWS EKS And Backend-Neutral Helm Packaging Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/aws-eks-helm-packaging-preflight-1324.md)
- `docs/architecture/aws-retired-portal-ops-design-3051.md`
- `docs/architecture/root-configured-backend-bundles.md`
- `docs/architecture/branch-routing-provider-coupling-inventory.md`
- `platform/charts/shifter/Chart.yaml`
- `platform/charts/shifter/values.yaml`
- `platform/charts/shifter/values.schema.json`
- `platform/charts/shifter/values-aws-dev.yaml`
- `platform/charts/shifter/values-aws-proof.yaml`
- `platform/charts/shifter/values-aws-prod.yaml`
- `platform/charts/shifter/tests/test_chart_contract.py`
- `shifter/installation/contract`
- `shifter/installation/registry.py`
- `shifter/installation/runtime_inventory.py`
- `scripts/bootstrap/deploy.py`
- `.github/workflows/deploy.yml`
- `scripts/adr_guard/adr_guard.py`
- `scripts/adr_guard/_guard/checks/eks_cross_stack_sourcing.py`
- `scripts/checkov_policies/shifter_iam_elb_scope.py`
- `platform/terraform/modules/portal/eks/load_balancer_controller_iam.tf`
- `platform/terraform/environments/dev/eks/main.tf`
- `platform/terraform/environments/prod/eks/main.tf`
- `platform/terraform/environments/proof/eks/main.tf`
