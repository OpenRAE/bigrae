# Management and control-plane egress: design (#2563)

Status: implementation design. Date: 2026-11-29.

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

The preflight note lists a world CIDR on TCP 443 as a non-goal. These
decisions replace that non-goal.

## Architecture

### AWS runner

#2573 lands in the same pull request. It removes the AWS runner root
(`global/github-runner`) and its network module, because AWS deployments run
from `deploy.py aws-deploy` without GitHub runners (ADR-073). No AWS runner
egress remains to narrow.

### GCP networks

Each network gets a deny-all egress rule at priority 65534. The allow rules use
priority 1000, so each allow takes precedence. Traffic to the metadata server
bypasses VPC firewall rules. That traffic includes DNS, NTP, and Workload
Identity tokens. The deny rule logs its matches. Terraform creates each deny
rule only after every allow rule in its network exists.

| Network | Module | Allow rules |
| --- | --- | --- |
| Platform | `gcp/modules/portal/vpc` | All protocols to the GKE and range CIDRs. TCP 3307, 5432, 6378, and 6379 to private services. TCP 443 and 8132 to the control plane. TCP 443 to `0.0.0.0/0`. |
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

### Failure behavior

A missing allow blocks the traffic. The deny rule logs the blocked flow with
its destination and port. The Terraform plan fails when a required input is
absent.

## Systems security engineering

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Platform workloads | A compromised node or pod connects to any public port | Platform deny-all with explicit allows | `portal/vpc` contract test asserts each rule |
| Private services | A platform pod reaches Cloud SQL or Memorystore on an unexpected port | Private-service ports only | `portal/vpc` contract test |
| GCP runner | A compromised job connects to any public port | Runner deny-all with TCP 80 and 443 | `github-runner-network` contract test |
| Image candidates | Candidate code on a validation VM sends data out | Validation VMs get no egress allow | `image-build-network` contract test asserts the target identity |
| Gate integrity | An accepted risk hides a later change | Inline waiver on the exact rule with an expiry and a register entry | Trivy gate and ADR registry check |

Residual risks:

- Public destinations stay open on the allowed ports. GitHub, distribution
  mirrors, and organizer hosts publish no fixed address set.
- The platform internal rule allows all ports to the range VPC. The range VPC
  ingress rules enforce the range ports.
- The public TCP 443 rule also matches private destinations, which includes
  the private services range. Cloud SQL and Memorystore serve other ports.
- A static scan cannot prove live reachability. A first install and update on a
  tenant verifies it.

## Data flow

```mermaid
flowchart LR
  subgraph PLAT[GCP platform VPC]
    node[GKE nodes and pods] -->|all ports| cluster[GKE and range CIDRs]
    node -->|TCP 3307, 5432, 6378, 6379| ps[(Cloud SQL, Memorystore)]
    node -->|TCP 443, 8132| cp[GKE control plane]
    node -->|TCP 443| net2((Internet))
    node -.->|denied, logged| deny1[Other egress]
  end
  subgraph RUN[GCP runner VPC]
    gr[GCP runner] -->|TCP 80, 443| net3((Internet))
  end
  subgraph IMG[GCP image-build VPC]
    b[Builder, export worker] -->|TCP 80, 443, KMS 1688| net4((Internet))
    v[Validation VM] -.->|denied, logged| deny2[All egress]
  end
```

Trust boundaries: each VPC, the GKE control plane, the producer network of
private services, and the internet.

## Diagrams

The data flow diagram above is the only new diagram. The change adds no new
deployment topology or state model.

## Policy as code

- Terraform contract tests assert each egress rule set. The
  `github-runner-network` and `image-build-network` modules move from a
  deferred contract to `terraform_test` in `validation-inventory.yaml`.
- `docs/adr/exceptions.yaml` records each Trivy waiver. The AWS runner entries
  are removed with the runner.
- The ADR-004-R14 public-IP allowlist adds the Google Windows activation
  address. It is public infrastructure, as are the IAP and API VIP entries.
- The register drops two expired entries whose paths no longer exist:
  `modules/portal/ec2` and `modules/guacamole`.

## Architecture as code

- `gcp/modules/portal/vpc` adds five egress rules and two inputs.
- `gcp/modules/platform-core` passes the control-plane and range CIDRs.
- `gcp/modules/github-runner-network` adds two egress rules.
- `gcp/modules/image-build-network` adds three egress rules.
- `global/github-runner` (AWS) and `modules/github-runner-network` (AWS) are
  removed (#2573).

## ADR changes

ADR-008-R4 in `docs/adr/index.yaml` now states that the platform, runner, and
image-build VPCs deny egress by default. No new ADR is added.
`docs/technical/architecture.md` states the GCP egress model.

## Document review

This document uses ASD-STE100 Simplified Technical English. Each sentence states
one fact. Descriptions stay within 25 words. The document describes the system
and its decisions. Implementation tasks stay in the issue plan.
