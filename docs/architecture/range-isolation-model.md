# Range Network Isolation Model

Scope: #959 (review finding NET-7). This document records the AWS range network
isolation model and blast-radius rationale. ADR-020 records the binding
decision; this document is its rationale and live-model reference. DNS
split-horizon containment (#1172) is implemented in
`platform/terraform/modules/range/vpc/dns_resolver.tf` and documented below.

The preflight artifact is
[Range Isolation And Placement ADR Preflight (#959)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-isolation-placement-preflight-959.md).
The configurable egress allowlist layered on top of this base is ADR-017 /
[range-egress-ip-allowlist.md](range-egress-ip-allowlist.md); this document does
not duplicate that contract. The DNS egress hardening preflight for issue #1172
is
[Range DNS Egress Resolver Preflight (#1172)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-dns-egress-resolver-preflight-1172.md).
The commercial self-serve zero-egress posture preflight for issue #1171 is
[Range Zero-Egress Posture Preflight (#1171)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-zero-egress-preflight-1171.md).

## Topology in one paragraph

All concurrent per-user ranges share **one** stable range VPC
(`platform/terraform/modules/range/vpc/`). The native EC2 backend
(`shifter/engine/provisioner/realization/ec2/`) realizes each range. It carves
the range subnets from the VPC CIDR and gives the range its own route table.
That route table holds only the VPC local route and active VPC peering routes
to the management and access CIDRs. It has **no** `0.0.0.0/0` route, so range
guest traffic has no path to the Network Firewall, the NAT Gateway, or the IGW.

Issue #2878 removed the legacy per-range Terraform module. That module attached
range subnets to a route table whose `0.0.0.0/0` target was the firewall
endpoint. The stable range VPC still has the Network Firewall, the NAT Gateway,
and a private route table that sends `0.0.0.0/0` to the firewall endpoint. The
NGFW and SSM-endpoint subnets use that private route table. The layers do
different jobs:

| Layer | Owns | Where |
| --- | --- | --- |
| Per-guest security group | Local L4 **reachability** (ingress) and range-only egress | `realization/ec2/network.py` `_group_for_node` |
| Range route table | Internet **egress** containment: no default route | `realization/ec2/network_apply.py` |
| Stable private route table + Network Firewall | Egress of the stable subnets that use the private route table | `modules/range/vpc/firewall.tf` |

## Egress postures

The native EC2 backend accepts the `status-quo`, `deny-all`, and `none` modes.
It rejects `allowlist` before a launch is persisted or dispatched
(`shifter/shifter_platform/shared/contracts/range_instantiation_policy.py`).

| Posture | Route fact on the native EC2 backend |
| --- | --- |
| `status-quo`, `deny-all`, `none` | The range route table has no `0.0.0.0/0` route and no NAT or IGW target. |
| `allowlist` | Rejected before launch. |

ADR-017 and ADR-026 define `deny-all` as a firewall-enforced policy with a
default route and exception lanes. They define `none` as the removal of the
default-route egress path. The native EC2 backend creates no default route in
any accepted mode. Existing private service endpoints (SSM, STS, S3 gateway
association, Bedrock, Route 53 Resolver) must be classified explicitly for the
commercial shape. If one stays reachable from participant subnets, that is a
design decision, not an incidental implementation detail.

## Security groups

The native EC2 backend gives each guest exactly one security group. Its rules
are:

- **Intra-subnet ingress:** all protocols from the CIDR of the guest subnet.
- **Management ingress:** the management SSH port of the image, over TCP, from
  the management CIDRs (`PORTAL_NETWORK_CIDRS`).
- **Participant ingress:** TCP 22 (SSH) or TCP 3389 (RDP) from the access CIDRs
  (`ACCESS_NETWORK_CIDRS`), only for an admitted participant channel.
- **Service ingress:** each authored TCP or UDP service port, from the subnet
  CIDRs of the range.
- **Egress:** all protocols to the subnet CIDRs of the range only. The backend
  removes the AWS default all-egress rule before a guest can attach.

The backend rejects ordered node ACLs, because security groups cannot realize
them. A guest thus accepts L4 traffic only from its own range and from the
platform management and access networks. Its security group egress also stays
inside the range.

### Why security groups do not own internet egress

Security groups are stateful L4 (protocol/port/CIDR) filters. They cannot
express TLS-SNI or HTTP-Host domain allowlists, direct-IP-as-SNI rejection, or
a default-deny that also covers non-HTTP protocols. ADR-020-R1 does not let
security groups count as the control for range internet egress. On the native
EC2 backend, the absent default route contains internet egress.

## The Network Firewall default-deny in the stable VPC

The stable range VPC pins egress from its private route table to the firewall,
and the firewall enforces default-deny:

- **Routing:** the private route table sends `0.0.0.0/0` to the firewall
  endpoint (`firewall.tf` `aws_route.private_to_firewall`). The firewall subnet
  routes onward to NAT, and NAT routes to the IGW. Range route tables of the
  native EC2 backend do not use this path.
- **Policy (STRICT_ORDER, lower priority evaluated first):** NGFW-subnet bypass
  (priority 1, only with persistent NGFW infrastructure); victim IP allowlist on
  TCP 443 to PANW/GCP CIDRs (chunked); victim domain SNI/Host allowlist; optional
  Kali domain allowlist; NTP (priority 98); and **`drop ip $HOME_NET any ->
  $EXTERNAL_NET any` at priority 100, dropping all unmatched egress** across
  all protocols and ports. There is **no** Network Firewall allow rule for
  UDP/TCP 53 to public recursive resolvers (the former `8.8.8.8:53` lane).
  A separate stateful rule rejects TLS connections whose SNI is a literal IP
  address, so the domain allowlist cannot be bypassed by dialing an IP directly.
- The default SG of the range VPC is adopted and stripped to deny-all
  (`modules/range/vpc/main.tf` `aws_default_security_group.this`) so no workload
  can fall back to a permissive default.

### DNS containment (split-horizon resolver)

Range hosts use **AmazonProvidedDNS** (the VPC CIDR base + 2 address), set via
VPC DHCP options (`modules/range/vpc/dns_resolver.tf`). Name resolution is
filtered by **Route 53 Resolver DNS Firewall** before any external recursive
lookup can succeed:

- **ALLOW** suffixes required for the exercise (`victim_allowed_domains`) and
  bootstrap/service names (`range_dns_allowed_domains`, default `.amazonaws.com`
  for SSM/VPCE).
- **BLOCK** all other names (`NODATA` response).

Direct UDP/TCP 53 egress to public resolvers is not allowlisted in the Network
Firewall policy, so a host cannot bypass the split-horizon resolver by dialing
`8.8.8.8:53` (or any other public resolver). Resolver query logs land in
CloudWatch with the same KMS/retention conventions as firewall logs.

Issue #1172 tracks this posture; the preflight rationale is in
[Range DNS Egress Resolver Preflight (#1172)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-dns-egress-resolver-preflight-1172.md).

## Cross-range and participant isolation

Because all ranges share one VPC, the implicit local route of the VPC makes
every range subnet CIDR reachable at the IP layer. Isolation is the
composition of the layers above:

- **Lateral (within the shared VPC):** a guest security group admits ingress
  only from its own range and from the management and access networks. Its
  egress admits only the subnet CIDRs of its own range. The subnet CIDR of
  another range is **not** in either list. Thus a host in range A cannot open
  L4 connections into range B. Security groups segment ranges from each other
  locally.
- **Internet (egress / exfiltration / C2):** the range route table has no
  default route, so a compromised range host has no routed path to the
  internet. DNS queries use the in-VPC split-horizon resolver, and the Route 53
  Resolver DNS Firewall blocks unknown external names. **This internet
  containment relies on the route table and the split-horizon DNS policy, not
  on security groups.**

That division is the finding NET-7 documents. Security groups own local
reachability, and routing owns internet egress. Neither layer provides VPC-level
isolation between ranges, and the design does not claim it does: ranges are
co-tenant subnets in one VPC by deliberate choice (see the single-AZ placement
decision, ADR-021 / [range-single-az-placement.md](range-single-az-placement.md)).

## Blast radius

- A compromise contained to one range instance cannot reach the hosts of
  another range, because the target security-group ingress denies it. It has
  no routed path to the internet.
- A default route on a range route table would widen the blast radius. Before
  the backend converges routes, it rejects an unadmitted destination in an
  owned range route table. After convergence, it verifies the exact route set.

## The `enable_network_firewall = false` NAT-bypass hazard

When `enable_network_firewall = false`, the `0.0.0.0/0` target of the private
route table becomes the NAT Gateway directly (`firewall.tf`
`aws_route.private_to_nat`). In that mode, the stable subnets that use the
private route table have **no** default-deny. Range route tables of the native
EC2 backend have no default route, so this setting does not give range guests
an internet path. This mode is acceptable only as an explicit, dev-only
opt-out. Making the firewall optional in any production profile is a
security-posture change that requires its own ADR and guardrail. It is out of
scope for this documentation issue.

## Evidence

| Concern | File |
| --- | --- |
| Per-guest SG (range-only egress, ingress allowlist) | `shifter/engine/provisioner/realization/ec2/network.py` |
| Range subnets and route table (no default route) | `shifter/engine/provisioner/realization/ec2/network_apply.py` |
| Egress mode admission (`allowlist` rejected) | `shifter/shifter_platform/shared/contracts/range_instantiation_policy.py` |
| Default SG lockdown | `platform/terraform/modules/range/vpc/main.tf` |
| Firewall policy, default-deny, IP-SNI reject, routing | `platform/terraform/modules/range/vpc/firewall.tf` |
| Split-horizon DNS, DHCP, resolver query logs | `platform/terraform/modules/range/vpc/dns_resolver.tf` |
| NAT path | `platform/terraform/modules/range/vpc/nat.tf` |
| Configurable egress allowlist (layered on this base) | ADR-017, `docs/architecture/range-egress-ip-allowlist.md` |

## Non-goals

- No change to security groups, firewall policy, routing, NAT, or the
  `enable_network_firewall` default.
- No claim that security groups enforce cross-range internet isolation.
- No multi-VPC-per-range redesign; that is a placement question handled by
  ADR-021.
- This document does not restate the ADR-017 egress allowlist contract; it
  documents the base posture that contract configures.
