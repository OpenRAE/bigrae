# Management and control-plane egress: design (#2563)

Status: implementation design. Updated 2026-12-10.

This design records the decisions for issue #2563. The
[preflight note](./management-egress-preflight-2563.md) holds the boundary
analysis. ADR-004, ADR-006, and ADR-008 supply the architecture.

Issue #2566 did part of this work. It removed `global/dev-box` and the
repository-wide `CKV_AWS_382` skip. It also narrowed the EKS and Redis helper
groups. See the [#2566 design](./blocking-trivy-config-design-2566.md).

## Decisions

The maintainer made these decisions on #2563:

| Subject | Decision |
| --- | --- |
| AWS runner | Narrow the security group to the ports that its jobs use. #2573 later removed the runner, so this decision has no remaining target. |
| GCP networks | Add a deny-all egress rule plus port allows. |
| Trivy GCP-0035 | Proceed with an inline waiver on each internet allow. |
| Trivy GCP-0072 | Waive the internal all-ports rule. Narrow the private-service ports. |
| Expired exceptions | Fix #3032, #3033, and #3034 in this pull request. |

The maintainer approved four GCP waivers for these rules. The
[issue plan](https://github.com/OpenRAE/bigrae/issues/2563#issuecomment-7249310366)
records the approval. Public web access is restricted by port. It has no
destination filter. The original issue requires both scanners to pass
without exceptions. The recorded approval covers the four GCP waivers only.

## Architecture

### AWS runner

The branch includes #2573, which removes the AWS runner root and network
module. AWS deployments use `deploy.py aws-deploy` under ADR-073. Deleted
Terraform roots do not prove that old runner or dev-box resources are gone.
Use existing operator retirement evidence for installations that had them.

### AWS EKS primary security group

The active AWS root is `platform/terraform/environments/aws/eks/main.tf`. It
calls `platform/terraform/modules/portal/eks`. The helpers already use private
interface endpoints from `aws_endpoints.tf`.

EKS attaches the primary group to control-plane ENIs and managed nodes.
AWS gives the group world outbound access by default. An extra group cannot
restrict the combined grants. The private API endpoint and current helper
tests cover a different contract.
[Amazon EKS security group requirements](https://docs.aws.amazon.com/eks/latest/userguide/sec-group-reqs.html)

Terraform owns TCP 443 rules to the interface endpoint group and the regional
S3 prefix list. Both private subnets use the ECR endpoints. All private route
tables use the S3 gateway endpoint for image layers and object storage. The
primary group also permits the portal database and Redis ports, the peered
range CIDR, and TCP 443 to the deployment's scoped public CIDRs. Kubernetes
NetworkPolicy continues to control pod access within those bounds.

Before the first full EKS apply, the deployer applies a saved plan that
targets the primary group rules and their dependencies. The plan does not
create managed node groups. The deployer uses the same step to repair missing
scoped rules. It also checks the saved full plan for cluster replacement and
applies the network policy before it applies the replacement node groups. It compares the EKS primary group and VPC
with Terraform.

It requires the Terraform rule IDs and AWS's self rule
before revoking unrestricted IPv4 and IPv6 egress rule IDs on that group.
It reads the group back after removal and after each full apply. A world
destination blocks the rollout. The new rules do not change ingress or the
intra-cluster self rule.

The deployment bundle must provide the approved public HTTPS destinations
for controller registries, gVisor downloads, and permitted content. ECR image
layers take the private route.

Read all attached groups after create, node replacement, and upgrade.
Include both address families.

The AWS range root can reserve NGFW infrastructure even when it has no
appliance AMI. Tenant bundles that use appliances supply approved IPv4
destinations and TCP ports in `ngfw_management_egress`. With an empty list,
the management interface has no outbound rule. A bundle with an appliance
AMI needs a management allowlist before apply. The group ID and SSM handoff
are the same. The separate dataplane group retains the policy in ADR-017 and
ADR-020.

Verify the default rules and the effect of removing them in a disposable
private EKS control plane. Then verify managed-node registration and cold
image pulls before application connectivity checks. Read the rules again
after a node replacement and a cluster update.

A disposable EKS control plane had one unrestricted outbound rule. After the
test replaced it with scoped rules, AWS reported that the cluster was active.
Readback confirmed self-referenced outbound rules and preserved self-ingress.

Live NGFW validation requires a supported appliance and an authorized licensing
and registration environment. The EKS test does not exercise NGFW behavior.

### GCP networks

Each network gets a deny-all egress rule at priority 65534. The allow rules use
priority 1000, so each allow takes precedence. Traffic to the metadata server
bypasses VPC firewall rules. The metadata server provides DNS, NTP, and
credentials for attached identities.

The deny rule enables TCP and UDP connection logs. Terraform orders initial
deny creation after the corresponding allow resources. Check live connectivity
after apply because rule creation and updates can fail partway.
[Google Cloud VPC firewall logging](https://docs.cloud.google.com/firewall/docs/vpc-firewall-rules-logging-overview)

| Network | Module | Allow rules |
| --- | --- | --- |
| Platform | `gcp/modules/portal/vpc` | All protocols to the GKE and range CIDRs. TCP 3307, 5432, 6378, and 6379 to private services. TCP 443 and 8132 to the control plane. TCP 443 to every routed IPv4 destination. |
| Runner | `gcp/modules/github-runner-network` | TCP 80 and 443 to `0.0.0.0/0`. |
| Image build | `gcp/modules/image-build-network` | TCP 80 and 443 to `0.0.0.0/0`, and TCP 1688 to `kms.windows.googlecloud.com`. Both target the Packer build identity. |

The platform rules apply to every VM in the platform VPC. The temporary default
node pool thus gets the same rules as the permanent pools. GKE needs all
protocols and ports among nodes and pods. GKE nodes reach the control plane on
TCP 443 and Konnectivity on TCP 8132. `platform-core` passes the control-plane
CIDR, the range network CIDR, and the OpenVPN pool CIDR to `portal/vpc`.

The platform NetworkPolicies limit public pod egress to the Google API VIPs and
the designated egress proxies (ADR-006-R3). Node egress on TCP 443 serves image
pulls and the CTF content-egress proxy.

In the image-build network, builders and the image export worker run as the
Packer build identity. Validation and SBOM scanner VMs run with no service
account. They get only the deny rule. The workflow reaches them through IAP
ingress.

### Terraform contract

Paths in this section are relative to `platform/terraform`. Each existing
network module owns its firewall resources. Keep their Terraform addresses,
the foundation state moves, and all network and identity outputs. Each
custom-mode network uses IPv4 subnets. Dual stack requires an IPv6 policy
before enablement.

All VPC rules use the owning project and network, direction `EGRESS`, and
the specified priorities. The deny matches
all IPv4 destinations and protocols, without tags or service account targets.
The platform and runner allows are also untargeted. The image web and KMS
allows each target exactly the Packer build service account. Their counts
follow `enable_image_build_network`, including zero rules when disabled.

- **Platform.** `gcp/environments/platform/main.tf` calls
  `gcp/modules/platform-core/main.tf`, the sole caller of `portal/vpc`.
  Derive the five GKE ranges from the existing primary and secondary subnet
  inputs. Pass the same `gke_master_ipv4_cidr` to GKE and the firewall.
  Derive `range_private_cidrs` from the existing range network and OpenVPN
  pool inputs. The private services rule uses
  `google_compute_global_address.services` for its address and prefix.
  Preserve the Private Google Access route and private DNS for
  `*.googleapis.com`. This includes the route to `199.36.153.8/30`.
  Qualify the actual registry path separately.

  Reuse `platform/charts/shifter/templates/networkpolicies.yaml` for the
  pod layer and private-service port evidence. The node firewall protects
  traffic that the pod policies do not cover. Preserve the existing proxy
  and do not route runner traffic through it.
- **Validation.** Reuse the canonical IPv4 CIDR validation form in
  `gcp/modules/platform-core/variables.tf` and the
  `network_topology_invariant` in its `main.tf`. Required CIDRs are
  canonical IPv4 with nonzero prefix lengths. The control-plane range is a
  GKE private IPv4 /28. The two range entries are required and distinct.
  Explicit null and malformed input must fail variable validation.

  Make `portal_vpc` depend on `terraform_data.network_topology_invariant`
  as well as project services. This orders an overlap failure before firewall
  changes if values are unknown until apply. The private service allocation
  becomes known after the provider reserves it.

  In `portal/vpc`, use the start/end comparison from `platform-core` to
  check the assigned service range against the declared private destinations.
  Put this check in a postcondition on `google_compute_global_address.services`.
  Make the internal allow depend on that resource. The private-services allow
  already references it. An overlap blocks both allows and the initial deny.
  Check the effective topology during readback.
- **Runner.** `gcp/global/github-runner/main.tf` calls
  `gcp/modules/github-runner-network`. Preserve its dedicated subnet, Cloud
  NAT, Private Google Access, IAP SSH, OS Login, and instance service account.
  Reuse `scripts/bootstrap/gcp_runner.py` for IAP readiness and registration.
- **Image build.** `gcp/global/cicd-oidc/image-network.tf` calls
  `gcp/modules/image-build-network/main.tf`. Bind the rule target to the
  existing build identity output from `gcp/modules/cicd-oidc-identity`.
  On the enabled network, a lifecycle precondition rejects a null, blank,
  malformed, or foreign-project service account email. Creation of both
  egress allows depends on the network. A disabled network accepts an absent
  identity and emits no egress resources.

  The KMS rule uses TCP 1688 to `35.190.247.13/32`, with the existing
  default route and Private Google Access.
  [Google Windows activation requirements](https://docs.cloud.google.com/compute/docs/instances/windows/creating-managing-windows-instances#configure_access_to_kmswindowsgooglecloudcom)

Reuse the allow-before-deny rule pattern in `gcp/modules/vpn-pool/main.tf`
and the deny priority in `gcp/modules/range/vpc/main.tf`. Keep rules in the
three network owners. Their targets, destination sets, and lifecycles differ.
A common rule generator would add another policy owner.

### Protected image workflow contract

The foundation operator owns the project and placement in the existing
protected build and validation environments. Keep their separate WIF
identities. Reserve the placement variables for these environments. The
workflow dispatch inputs and repository or organization defaults cannot
supply placement.

Extend `image_environment_values` in `scripts/bootstrap/gcp_foundation.py`.
Use the owning Terraform root's network and subnet outputs. After apply,
the foundation owner checks the expected private IPv4 subnet and the
effective image egress policy. Publish its decimal VPC ID as
`GCP_PACKER_NETWORK_ID` in both environments after that check. Keep the
existing network, subnet, project, region, and internal-IP bindings.
Use the existing environment write path and `_require_image_values`.

Reuse the subnet description pattern in
`scripts/gcp/reconcile_foundation_image_network.py`. The foundation owner
checks the firewall separately. The placement check only reads the selected
VPC, subnet, and zone. The validation role already permits these reads in
`gcp/modules/cicd-oidc-identity/variables.tf`.

Put one shared placement check in the Packer GCP scripts. Call it after
purpose authentication and before resources are created in each job.
Read the placement values from the environment. Check the project and
resource name shapes, positive decimal network ID, and zone's region.

Describe the VPC and subnet in that project. Require the exact VPC ID,
custom-mode VPC, and its expected regional IPv4 subnet with Private Google
Access. Reject missing or default names, stale IDs, and mismatched regions
or parents. The builder also requires `GCP_PACKER_USE_INTERNAL_IP=true`.

The build and both validator VM paths use that placement. Keep
`--no-address`, `--no-service-account`, and `--no-scopes` on both
validator paths. The validation workflow collects results by IAP. Local
Packer retains its current input contract.

Export takes both `--network` and `--subnet` from the checked placement.
Both service account flags stay bound to the builder.

The build project's effective `constraints/compute.vmExternalIpAccess`
policy must prohibit external IPv4 on the export worker. The Google export
workflow retries worker creation without an external IP after the policy
denies that IP. Foundation checks the effective policy before it publishes
the placement binding. The export job checks it again with the build
identity's read-only policy permission.
[Google Cloud image export command](https://docs.cloud.google.com/sdk/gcloud/reference/compute/images/export)
[Google export worker workflow](https://github.com/GoogleCloudPlatform/compute-image-import/blob/main/daisy_workflows/export/disk_export_ext_tar.wf.json)

Foundation reads a successful qualification export by Cloud Build ID. It
checks the builder identity, network, subnet, and export arguments. It requires
the worker log entry for private IP fallback and checks that Cloud Storage
contains the export. Foundation withholds the placement binding if proof is
missing or the network or subnet was replaced after qualification.

The export job compares the current worker settings and effective policy
with the qualification binding. Foundation uses the location recorded for
the qualification build, which can be global.
Repeat qualification when the export worker configuration or effective
project policy changes.

The current build and validation workflows use default-network fallbacks.
Export has an optional subnet flag. Remove the fallbacks in the protected
paths. Cut over after foundation readback and qualification.

A missing binding blocks jobs during rollout. A failed readback or export
blocks promotion. Existing candidate ID checks, cleanup, and provenance
still apply. Before disabling the network, withdraw its binding and drain
image jobs and their VMs. The Terraform destroy order can remove the deny
rule before it deletes the VPC.

### Failure behavior and recovery

Reject invalid network inputs with Terraform validation or preconditions.
Use the existing saved plan and state lock for each network owner. The
foundation image-network reconciliation path permits only its named
migration. Apply these rules through the regular foundation owner.
`scripts/gcp/check_image_network_plan.py` keeps its current narrow contract.

On apply failure, read back the effective rules and converge through the
same owner. Treat partial creation and failed probes as incomplete. On an
update, keep the deny rule and restore the last verified scoped allow if a
required connection fails. Use an operator path independent of the affected
runner. An emergency change that restores implied allow requires explicit
authorization and leaves egress acceptance open.

Reuse firewall rule logging and existing VPC flow logs. Use the existing
workflow `::error::` annotation for placement errors. Operator tooling uses
`scripts/bootstrap/bootstrap_core.py` for diagnostics and
`scripts/bootstrap/gcp_process.py` for cloud command errors where it already
uses that wrapper.

Report the workload class, destination class, and stage. Keep credential
values, raw plans, and signed URLs out of evidence. Application
configuration, runtime logging, and authorization APIs stay outside this
contract. The existing pod NetworkPolicies and cloud IAM still apply.

## Systems security engineering

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Platform workloads | A compromised node or pod connects to any public port | Platform deny-all with explicit allows | `portal/vpc` contract test asserts each rule |
| Private services | A platform workload connects on an unexpected port | Scoped service permits and default deny, with shared TCP 443 exposure | `portal/vpc` contract and fresh allowed/denied connections |
| GCP runner | A compromised job connects to any public port | Runner deny-all with TCP 80 and 443 | `github-runner-network` contract test |
| Image candidates | Candidate code on a validation VM sends data out | Validation VMs get no egress allow | `image-build-network` contract test asserts the target identity |
| Gate integrity | An accepted risk hides a later change | Inline waiver on the exact rule with an expiry and a register entry | Trivy gate and ADR registry check |

### Residual risks

- World rules also match routed private addresses on their web ports.
  They do not prove hostname filtering or exclusive private-service ports.
- Public destinations stay open on the allowed ports. GitHub, distribution
  mirrors, and organizer hosts publish no fixed address set.
- The platform internal rule allows all ports to the range VPC. The range VPC
  ingress rules enforce the range ports.
- Metadata DNS and NTP bypass these rules. IAP replies are stateful.
  A validator can still return data over its admitted ingress connection.
- Higher-level firewall policies can change effective reachability.
  A Terraform plan proves declared VPC rules only.
  [Google Cloud VPC firewall rules](https://docs.cloud.google.com/firewall/docs/firewalls)

## Data flow

```mermaid
flowchart LR
  subgraph PLAT[GCP platform VPC]
    node[GKE nodes and pods] -->|all ports| cluster[GKE CIDRs]
    node --> natp[Platform Cloud NAT]
  end
  node -->|scoped range ingress| rangeVPC[Peered range VPC and VPN pool]
  node -->|TCP 3307, 5432, 6378, 6379| ps[(Cloud SQL and Memorystore)]
  node -->|TCP 443, 8132| cp[GKE control plane]
  node -->|Private Google Access, TCP 443| api[Google APIs]
  natp -->|TCP 443| web((Internet))
  subgraph RUN[GCP runner VPC]
    gr[GCP runner] --> natr[Runner Cloud NAT]
  end
  natr -->|TCP 80, 443| web
  subgraph IMG[GCP image-build VPC]
    b[Builder and export worker] --> nati[Image Cloud NAT]
    v[Candidate VM and SBOM scanner]
  end
  nati -->|TCP 80, 443| web
  b -->|Private Google Access, TCP 1688| kms[Google Windows activation]
  b -->|TCP 443| store[Image export storage]
  env[Protected build and validation workflows] -->|Builder identity and placement| b
  env -->|IAP and stateful replies| v
  foundation[Foundation operator] -->|Verified placement| env
  node & gr & b & v -->|DNS and NTP| metadata[Local metadata server]
  node & gr & b & v -.->|Other new IPv4 flows| deny[Deny rule for each VPC]
```

The trust boundaries are each VPC, the GKE control plane, the producer
network of private services, the protected environments, and the internet.

## Diagrams

The data flow diagram above is the only new diagram. The change adds no new
deployment topology or state model.

## Policy as code

- The `github-runner-network` and `image-build-network` modules already have
  `terraform_test` contracts in `platform/terraform/validation-inventory.yaml`.
- `scripts/adr_guard/_guard/checks/cloud_identifiers_public_ip_allowlist.txt`
  already contains the Windows activation address for ADR-004-R14.
- Keep the four existing GCP inline ignores and their exact ADR-004-R11
  entries, with the recorded owner and expiry. Keep `CKV_AWS_382` out of the
  global Checkov skip list. The AWS NGFW management exception remains open.
  Preserve the separate dataplane record. Check the historical #3032, #3033,
  and #3034 dispositions against the current guard output before closure.

## Acceptance evidence

Use the existing `tests/main.tftest.hcl` in `portal/vpc`,
`github-runner-network`, and `image-build-network`. Assert each rule's
owning network, direction, priority, CIDRs, protocol, port set, and targets.
Assert deny logging and all three image rule counts with the network disabled.
Use plan failures for invalid CIDRs, an allocated service range overlap, and
an invalid builder identity.

Use workflow contract tests in `shifter/packer/tests/test_packer_gcp.py` for
missing, default, mismatched, and external-IP placement. Exercise the shared
placement check with simulated cloud reads. Cover the stale network ID,
wrong parent, wrong region, and a failed readback. Keep the existing identity
and IAP assertions. Extend `scripts/bootstrap/tests/test_gcp_foundation.py`
for publishing the verified ID and refusing unsafe placement.

Use targeted mutations during implementation. Change a destination to
`0.0.0.0/0`, remove a builder target, reverse priority, add a port, remove
deny logging, and restore an input fallback. The relevant tests must reject
each mutation. Check apply ordering in the Terraform dependency graph.

Use the existing Checkov and Trivy jobs in `.github/workflows/_quality.yml`,
its pinned scanners, and `platform/terraform/.checkov.yaml`. The repo's plan
rules also require the full ADR guard, recursive TFLint for Terraform, and
`actionlint` for workflow changes. Keep the ADR-008-R4 registry,
ADR-004-R11 waivers, and architecture handbook consistent with the final
rule contracts.

Before rollout completion, check effective rules on a fresh install and an
update. Use fresh connections and include every GKE node pool, the temporary
default pool during create, the runner, builder, exporter, and both
credentialless validator paths.

Confirm GKE registration and cold image pulls. Check Cloud SQL connector
and Redis access, range reachability, and VPN reachability. Verify runner
registration and job execution. Exercise a Linux build and Windows
activation, both validator paths, and an export.

Check denied public ports, validator-initiated web traffic, and a disallowed
private-service port. Use a known listening endpoint for each negative probe.
Check alternative address families and applicable ancestor policies.
Collect the source, expected rule, and connection result without credentials.
Use the existing NetworkPolicy and proxy tests for pod-level control.

## Architecture as code

The existing Terraform network modules express the GCP rule model. Their
contract tests provide the checkable policy. The protected workflow checks
extend that model to deployment callers. The AWS runner module removal is
already in the branch under #2573.

## ADR changes

ADR-008-R4 in `docs/adr/index.yaml` now states that the platform, runner, and
image-build VPCs deny egress by default. No new ADR is added.
`docs/technical/architecture.md` states the GCP egress model.

## Document review

The root README supplies the product purpose in this checkout. The current
architecture is in the technical handbook. This record supplies implementation
contracts and acceptance evidence. The issue plan owns implementation tasks.
