"""Compatibility re-export shim for :mod:`shared.contracts.raes.completion_evidence`."""

from shared.contracts.raes.completion_evidence import (
    MAX_COMPLETION_INSTANCES,
    MAX_COMPLETION_RESOURCES,
    build_completion_evidence,
    plan_digest,
    validate_completion_evidence,
)

__all__ = [
    "MAX_COMPLETION_INSTANCES",
    "MAX_COMPLETION_RESOURCES",
    "build_completion_evidence",
    "plan_digest",
    "validate_completion_evidence",
]
