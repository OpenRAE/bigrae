"""Compatibility re-export shim for :mod:`shared.contracts.raes.status`."""

from shared.contracts.raes.status import (
    MAX_DIAGNOSTIC_TEXT_LEN,
    RAES_OPERATION_STATES,
    RAES_STATE_ACCEPTED,
    RAES_STATE_CANCELLED,
    RAES_STATE_FAILED,
    RAES_STATE_INDETERMINATE,
    RAES_STATE_RUNNING,
    RAES_STATE_SUCCEEDED,
    ProjectionDecision,
    RaesOperationStatusObservation,
    RaesStatusProjection,
    RangeOperation,
    project_operation_status,
)

__all__ = [
    "MAX_DIAGNOSTIC_TEXT_LEN",
    "RAES_OPERATION_STATES",
    "RAES_STATE_ACCEPTED",
    "RAES_STATE_CANCELLED",
    "RAES_STATE_FAILED",
    "RAES_STATE_INDETERMINATE",
    "RAES_STATE_RUNNING",
    "RAES_STATE_SUCCEEDED",
    "ProjectionDecision",
    "RaesOperationStatusObservation",
    "RaesStatusProjection",
    "RangeOperation",
    "project_operation_status",
]
