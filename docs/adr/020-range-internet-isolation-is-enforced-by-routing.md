# ADR-020: Range internet isolation is enforced by routing and Network Firewall default-deny, not security-group egress

## Status

Accepted.

## Scope

`repository`

## Decision

All concurrent per-user ranges share one stable range VPC, each range in its own
ephemeral subnet. Range network isolation splits responsibility across two
layers by design: per-subnet security groups (`aws_security_group.subnet` in
shifter/engine/provisioner/terraform/modules/range/main.tf) own local L4
reachability and gate only ingress (the subnet's own CIDR, `connected_to` peers,
and portal SSH/RDP), while the route table plus AWS Network Firewall own
internet egress containment. The security groups intentionally allow all egress
(`0.0.0.0/0`, protocol -1) because security groups cannot express the domain/SNI
allowlists, direct-IP-SNI rejection, and all-protocol default-deny the range
needs; encoding a partial egress allowlist there would be redundant with and
weaker than the firewall. The all-egress security group is acceptable only
because every range route table sends `0.0.0.0/0` to the firewall endpoint
(`aws_route.private_to_firewall` in
platform/terraform/modules/range/vpc/firewall.tf; runtime `aws_route.firewall`)
and the firewall STRICT_ORDER policy drops all unmatched egress at priority 100
(`drop_all`), with narrow allow lanes for victim IPs/domains, DNS to 8.8.8.8,
and NTP. Blast radius: a compromised range host cannot reach another range
(target security-group ingress denies it) and cannot reach the internet except
through the firewall's allowlisted lanes. Cross-range and participant internet
isolation therefore relies on the Network Firewall default-deny, not on security
groups (review finding NET-7). The rationale and live model are recorded in
docs/architecture/range-isolation-model.md; the configurable egress allowlist
layered on this base is ADR-017.

## Rules

### ADR-020-R1

Per-range security groups gate ingress only (own subnet CIDR, `connected_to`
peers, and portal SSH/RDP) and intentionally allow all egress. Security groups
must not be documented or relied upon as the control for range internet-egress
isolation. The blocking `Run check-tf-sg-cidrs` step in
`.github/workflows/_quality.yml` scans every Terraform file in
`shifter/engine/provisioner/terraform/modules/range` with
`scripts/check_tf_sg_cidrs/check_tf_sg_cidrs.py`; its unit tests lock both the
CIDR policy and the live CI invocation.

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

- `shifter/engine/provisioner/terraform/modules/range/main.tf`
- `platform/terraform/modules/range/vpc/main.tf`
- `platform/terraform/modules/range/vpc/firewall.tf`
- `platform/terraform/modules/range/vpc/nat.tf`
- `docs/architecture/range-isolation-model.md`
- `docs/architecture/range-egress-ip-allowlist.md`
