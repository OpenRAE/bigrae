# ADR-021: Range placement is single-AZ; multi-AZ is deferred

## Status

Accepted.

## Scope

`repository`

## Decision

The stable range VPC and every concurrent range placed in it are pinned to a
single availability zone, the first AZ the account exposes (`local.primary_az =
data.aws_availability_zones.available.names[0]` in
platform/terraform/modules/range/vpc/nat.tf). The NAT, firewall,
persistent-NGFW, and SSM-endpoint subnets are placed in that AZ; the AZ is
published as the module `availability_zone` output, bound into the provisioner
as `RANGE_AVAILABILITY_ZONE`
(platform/terraform/modules/portal/eks-provisioner-env/main.tf,
shifter/engine/provisioner/realization/ec2/runtime.py), and applied to runtime
range subnets, and so to their instances
(shifter/engine/provisioner/realization/ec2/network_apply.py).
`ec2:RunInstances` is IAM-constrained to that AZ
(platform/terraform/modules/provisioner-iam/main.tf). This is a deliberate
cost-and-simplicity decision for ephemeral ranges: one NAT Gateway and one
firewall endpoint serve all ranges, inter-AZ data-transfer charges are avoided,
and routing/endpoint placement stays single-target. It accepts a concentrated
failure domain (a single-AZ impairment takes out all concurrent ranges) and a
capacity ceiling bounded by one AZ. Explicit decision: multi-AZ range placement
is not warranted now (review finding NET-8); it is revisited if ranges gain
non-reprovisionable durable state, an availability SLO is placed on individual
active ranges, or one AZ's capacity becomes the binding constraint. The
rationale, trade-offs, and future placement seam are recorded in
docs/architecture/range-single-az-placement.md.

## Rules

### ADR-021-R1

The range VPC and all concurrent ranges are placed in a single availability
zone, selected once as the account's first AZ and propagated through the
`availability_zone` output, `RANGE_AVAILABILITY_ZONE`, and the
`ec2:AvailabilityZone` IAM condition. This is the accepted posture for ephemeral
ranges and trades availability and per-AZ capacity for cost and simplicity.

### ADR-021-R2

Multi-AZ range placement is deferred. If later warranted it must be introduced
as an explicit placement contract -- an environment-owned ordered zone list, a
per-range placement selector feeding both stable and runtime modules, and a
deterministic per-AZ egress target (firewall endpoint per AZ) so the ADR-020
default-deny holds in every AZ -- not as an ad-hoc `multi_az` boolean or a stray
`data.aws_availability_zones` lookup in the runtime module.

## Enforcement

- agent-policy

## Evidence

- `platform/terraform/modules/range/vpc/nat.tf`
- `platform/terraform/modules/range/vpc/outputs.tf`
- `platform/terraform/modules/portal/eks-provisioner-env/main.tf`
- `platform/terraform/modules/provisioner-iam/main.tf`
- `shifter/engine/provisioner/realization/ec2/runtime.py`
- `shifter/engine/provisioner/realization/ec2/network_apply.py`
- `docs/architecture/range-single-az-placement.md`
