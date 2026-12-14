# ADR-050: GCP range cells select a persisted multi-region placement zone at creation

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

GCP range-cell placement spreads a range fleet across regions because Compute
CPU quota is enforced per project per region. RANGE_NETWORK_ZONES is an ordered,
deployment-owned zone pool and is the single canonical operator input. A range's
zone is selected from the pool once, in the range-create transaction (alongside
subnet_index, via engine.services.\_range.placement), and persisted on the range
row (mission_control_range.placement_zone, migration engine 0054). The
provisioner is a pure reader: both the legacy gcp.range_cell.backend and the
RAES-native realization.range.ops apply/destroy lifecycles bind the range-cell
config to the stored zone and never recompute from the pool. Deciding placement
at creation makes it a durable property of the range, so teardown reconstructs
the exact zone even if the pool is later reordered or resized, there is no
race at apply time (creation is single and transactional), and an empty
placement_zone unambiguously means a pre-#2029 single-zone range that stays on
the scalar RANGE_NETWORK_ZONE. Cross-region cells keep an egress path:
platform/terraform/gcp/modules/range/vpc provisions a Cloud Router + external
address + Cloud NAT for every non-primary region a pooled zone lives in, and
those NAT regions are derived from the same range_network_zones list (projected
from the same RANGE_NETWORK_ZONES variable) so NAT coverage cannot diverge from
where cells are placed. This reverses two boundaries the issue #2029
architecture preflight had set as non-goals (no new placement column; no
regional NAT), which pre-push review showed documentation alone could not safely
uphold.

## Rules

### ADR-050-R1

Multi-region range placement and per-region range NAT must consume one canonical
operator input (`settings.range_cells.zones` in `bigrae.yaml`, rendered as
`RANGE_NETWORK_ZONES`). `shifter/installation/settings_gcp_deploy.py` projects
it to both the runtime environment (CSV, consumed at range creation) and
Terraform's `range_network_zones` list (which derives per-region NAT); a
separate, independent NAT-region input must not be introduced. Enforced by
`scripts/adr_guard/tests/test_deploy_workflow.py::TestRangePlacementSingleSource`
and the module deriving NAT regions from the zone list.

## Enforcement

- agent-policy
- pre-commit
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/2029`
- [GCP Range-Cell Zone-Pool Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-cell-zone-pool-preflight-2029.md)
- `shifter/shifter_platform/engine/services/_range/placement.py`
- `shifter/shifter_platform/engine/migrations/0054_range_placement_zone.py`
- `shifter/engine/provisioner/gcp/range_cell/placement.py`
- `platform/terraform/gcp/modules/range/vpc/main.tf`
