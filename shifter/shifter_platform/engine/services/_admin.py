"""Read-only operator inspection of Engine ranges, subnets, and capacity (#3040).

Each tuple is the complete field allowlist. Raw configuration, credentials,
secret-store references, provider resource names, and error bodies stay out.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from engine.models import (
    CapacityAssessment,
    CapacityDeclaration,
    CapacityDraw,
    CapacityReservation,
    Range,
    SubnetAllocation,
)
from shared.admin_policy import InspectionView, inspection_registrations

if TYPE_CHECKING:
    from django.db.models import Model

    from shared.admin_policy import PolicyReadOnlyAdmin

INSPECTION_VIEWS = (
    InspectionView(
        Range,
        (
            "id",
            "status",
            "range_backend",
            "instantiation_purpose",
            "placement_zone",
            "created_at",
            "uuid",
            "event_uuid",
            "owner_principal_uuid",
            "scope_kind",
            "subnet_cidr",
            "resource_generation",
            "provisioner_operation_id",
            "ready_at",
            "paused_at",
            "destroyed_at",
        ),
        list_filter=("status", "range_backend"),
    ),
    InspectionView(
        SubnetAllocation,
        ("id", "vpc_id", "cidr", "subnet_size", "range_id", "created_at", "request_id", "reservation_shape"),
        list_filter=("subnet_size",),
        search_fields=("cidr", "vpc_id"),
    ),
    InspectionView(
        CapacityDeclaration,
        (
            "event_name",
            "event_ref",
            "source",
            "expected_concurrent_ranges",
            "cohort_size",
            "declared_at",
            "window_start",
            "window_end",
        ),
        list_filter=("source",),
        search_fields=("event_name",),
    ),
    InspectionView(
        CapacityAssessment,
        ("event_ref", "partition_name", "outcome", "policy_version", "observed_at", "assessed_at"),
        list_filter=("outcome", "partition_name"),
        search_fields=("partition_name", "policy_version"),
    ),
    InspectionView(
        CapacityReservation,
        (
            "event_ref",
            "partition_name",
            "metric_name",
            "amount",
            "consumed",
            "released_at",
            "unit_amount",
            "enforcement",
            "request_id",
            "window_start",
            "window_end",
            "created_at",
            "assessment",
        ),
        list_filter=("partition_name", "metric_name", "enforcement"),
    ),
    InspectionView(
        CapacityDraw,
        ("event_ref", "draw_key", "request_id", "amount", "created_at", "released_at", "reservation"),
        search_fields=("draw_key",),
    ),
)


def policy_admin_registrations() -> tuple[tuple[type[Model], type[PolicyReadOnlyAdmin]], ...]:
    """Return Engine-owned read-only admin registrations to the composition root."""
    return inspection_registrations(INSPECTION_VIEWS)
