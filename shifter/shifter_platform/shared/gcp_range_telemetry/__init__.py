"""Compatibility re-export shim for :mod:`shared.contracts.gcp_range_telemetry`."""

from shared.contracts.gcp_range_telemetry import (
    FlowLogAggregationInterval,
    FlowLogMetadata,
    GcpRangeTelemetryPolicy,
    GcpRangeTelemetryPolicyError,
    NatLogFilter,
    NatLogPolicy,
    VertexDataAccessLogPolicy,
    VpcFlowLogPolicy,
    dump_policy_json,
    load_policy_json,
)

__all__ = [
    "FlowLogAggregationInterval",
    "FlowLogMetadata",
    "GcpRangeTelemetryPolicy",
    "GcpRangeTelemetryPolicyError",
    "NatLogFilter",
    "NatLogPolicy",
    "VertexDataAccessLogPolicy",
    "VpcFlowLogPolicy",
    "dump_policy_json",
    "load_policy_json",
]
