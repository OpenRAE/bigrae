"""Compatibility re-export shim for :mod:`shared.contracts.gcp_project_completion`."""

from shared.contracts.gcp_project_completion import (
    GcpProjectCompletion,
    cloud_configuration_digest,
)

__all__ = [
    "GcpProjectCompletion",
    "cloud_configuration_digest",
]
