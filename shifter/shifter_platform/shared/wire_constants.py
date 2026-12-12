"""Compatibility re-export shim for :mod:`shared.contracts.wire_constants`."""

from shared.contracts.wire_constants import (
    EVENT_TYPE_CANCELLED,
    EVENT_TYPE_DESTROYED,
    EVENT_TYPE_NGFW,
    EVENT_TYPE_PROVISIONED,
    EVENT_TYPE_STATUS_UPDATED,
)

__all__ = [
    "EVENT_TYPE_CANCELLED",
    "EVENT_TYPE_DESTROYED",
    "EVENT_TYPE_NGFW",
    "EVENT_TYPE_PROVISIONED",
    "EVENT_TYPE_STATUS_UPDATED",
]
