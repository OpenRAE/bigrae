"""Compatibility re-export shim for :mod:`shared.contracts.gcp_runtime_nodes`."""

from shared.contracts.gcp_runtime_nodes import (
    cloud_only_node_addresses,
    native_cloud_nodes,
)

__all__ = [
    "cloud_only_node_addresses",
    "native_cloud_nodes",
]
