"""Compatibility re-export shim for :mod:`shared.contracts.native_cloud_plan`."""

from shared.contracts.native_cloud_plan import (
    UNSUPPORTED,
    cloud_only_node_addresses,
    native_cloud_nodes,
    records,
    selected_secret_payloads,
    supported,
    token,
)

__all__ = [
    "UNSUPPORTED",
    "cloud_only_node_addresses",
    "native_cloud_nodes",
    "records",
    "selected_secret_payloads",
    "supported",
    "token",
]
