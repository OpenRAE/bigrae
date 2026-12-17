"""Compatibility re-export shim for :mod:`shared.contracts.gcp_cloud_content`."""

from shared.contracts.gcp_cloud_content import (
    CloudContentEnvelope,
    encode_cloud_content,
    open_cloud_content,
)

__all__ = [
    "CloudContentEnvelope",
    "encode_cloud_content",
    "open_cloud_content",
]
