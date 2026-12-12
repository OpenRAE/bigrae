"""Compatibility re-export shim for :mod:`shared.contracts.gcp_runtime_plan`."""

from shared.contracts.gcp_runtime_plan import (
    GcpProjectWork,
    cloud_only_node_addresses,
    compile_cloud_work,
    native_cloud_nodes,
    selected_secret_payloads,
)

__all__ = [
    "GcpProjectWork",
    "cloud_only_node_addresses",
    "compile_cloud_work",
    "native_cloud_nodes",
    "selected_secret_payloads",
]
