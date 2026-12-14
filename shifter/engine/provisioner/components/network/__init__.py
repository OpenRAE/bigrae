"""Subnet reservation for Shifter range provisioning.

Reservation is coordinated by the Engine (ADR-043-R6): this package observes the
provider network and calls the Engine-owned coordination routines, which hold the
PostgreSQL EXCLUSIVE table lock across drift reconciliation, candidate selection,
and insertion. The provisioner has no direct privilege on the allocation table.

The private submodules hold the implementation:

- ``_db``: the database connection seam and the provider network observation.
- ``_allocate``: subnet reservation, lookup, and release through coordination.
- ``subnet_allocation``: the per-range CIDR lifecycle that range operations use.

This package exports the three coordination calls. Other names stay in their
defining submodules.
"""

from components.network._allocate import (
    read_range_subnets,
    release_range_subnets,
    reserve_range_subnets,
)

__all__ = [
    "read_range_subnets",
    "release_range_subnets",
    "reserve_range_subnets",
]
