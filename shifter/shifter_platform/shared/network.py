"""Compatibility re-export shim for :mod:`shared.contracts.network`."""

from shared.contracts.network import (
    RFC1918_IPV4_NETWORKS,
    private_listener_address,
)

__all__ = [
    "RFC1918_IPV4_NETWORKS",
    "private_listener_address",
]
