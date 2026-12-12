"""Compatibility re-export shim for :mod:`shared.contracts.worker_observations`."""

from shared.contracts.worker_observations import (
    Fingerprint,
    WorkerHardware,
    WorkerHostObservation,
    require_fresh_observation,
    validate_worker_observations,
)

__all__ = [
    "Fingerprint",
    "WorkerHardware",
    "WorkerHostObservation",
    "require_fresh_observation",
    "validate_worker_observations",
]
