"""Compatibility re-export shim for :mod:`shared.contracts.gcp_runtime_types`."""

from shared.contracts.gcp_runtime_types import (
    UNSUPPORTED,
    GcpProjectWork,
    SubjectMap,
    TargetMap,
    records,
    supported,
    token,
)

__all__ = [
    "UNSUPPORTED",
    "GcpProjectWork",
    "SubjectMap",
    "TargetMap",
    "records",
    "supported",
    "token",
]
