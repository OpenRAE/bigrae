# ADR-020: Range internet isolation is enforced by routing and Network Firewall default-deny, not security-group egress

## Status

Accepted.

## Scope

`repository`

## Decision

All concurrent per-user ranges share one stable range VPC, each range in its own
ephemeral subnet. Range network isolation splits responsibility across two
layers by design: per-subnet security groups (formerly
`aws_security_group.subnet` in the removed legacy range module; see the
implementation note below) own local L4
reachability and gate only ingress (the subnet's own CIDR, `connected_to` peers,
and portal SSH/RDP), while the route table plus AWS Network Firewall own
internet egress containment. The security groups intentionally allow all egress
(`0.0.0.0/0`, protocol -1) because security groups cannot express the domain/SNI
allowlists, direct-IP-SNI rejection, and all-protocol default-deny the range
needs; encoding a partial egress allowlist there would be redundant with and
weaker than the firewall. The all-egress security group is acceptable only
because every range route table sends `0.0.0.0/0` to the firewall endpoint
(`aws_route.private_to_firewall` in
platform/terraform/modules/range/vpc/firewall.tf)
and the firewall STRICT_ORDER policy drops all unmatched egress at priority 100
(`drop_all`), with narrow allow lanes for victim IPs/domains, DNS to 8.8.8.8,
and NTP. Blast radius: a compromised range host cannot reach another range
(target security-group ingress denies it) and cannot reach the internet except
through the firewall's allowlisted lanes. Cross-range and participant internet
isolation therefore relies on the Network Firewall default-deny, not on security
groups (review finding NET-7). The rationale and live model are recorded in
docs/architecture/range-isolation-model.md; the configurable egress allowlist
layered on this base is ADR-017.

Implementation note (#2878): the legacy per-range Terraform module is removed.
It held `aws_security_group.subnet` and the runtime `aws_route.firewall`. The
native EC2 backend now realizes every AWS range, in
`shifter/engine/provisioner/realization/ec2/network.py` and `network_apply.py`.
It gives each guest one security group. That group admits this ingress:

- All protocols from the subnet of the guest.
- The management SSH port from the management CIDRs.
- Participant SSH or RDP from the access CIDRs.
- Authored service ports from the range CIDRs.

The egress of each guest security group admits all protocols to the subnet
CIDRs of the range only. Each range has its own route table. That table holds
only the VPC local route and active peering routes to the management and access
CIDRs. It has no `0.0.0.0/0` route, so range guest traffic does not reach the
Network Firewall, the NAT Gateway, or the Internet Gateway.

## Rules

### ADR-020-R1

Per-range security groups gate ingress only (own subnet CIDR, `connected_to`
peers, and portal SSH/RDP) and intentionally allow all egress. Security groups
must not be documented or relied upon as the control for range internet-egress
isolation. No automated check enforces this rule. The `check_tf_sg_cidrs`
checker and its CI step were retired with the legacy range module (#2878). No
rule replaces them.

### ADR-020-R2

Range internet-egress isolation is owned by the route table (user-subnet
`0.0.0.0/0` to the firewall endpoint) plus the AWS Network Firewall STRICT_ORDER
default-deny (`drop_all`, priority 100). The all-egress security groups are
acceptable only while that route-table-to-firewall path and default-deny remain
intact; weakening either is a security-posture change requiring a matching ADR
update.

### ADR-020-R3

`enable_network_firewall = false` routes user subnets straight to NAT
(`aws_route.private_to_nat`) and removes the default-deny, leaving the
all-egress security groups unrestricted; it is an explicit dev-only opt-out.
Making the firewall optional in any production profile requires its own ADR and
guardrail.

## Enforcement

- agent-policy

## Evidence

- `shifter/engine/provisioner/realization/ec2/network.py`
- `shifter/engine/provisioner/realization/ec2/network_apply.py`
- `platform/terraform/modules/range/vpc/main.tf`
- `platform/terraform/modules/range/vpc/firewall.tf`
- `platform/terraform/modules/range/vpc/nat.tf`
- `docs/architecture/range-isolation-model.md`
- `docs/architecture/range-egress-ip-allowlist.md`
