"""Compatibility re-export shim for :mod:`shared.contracts.worker_trial`."""

from shared.contracts.worker_trial import (
    MAX_ARCHIVE_BYTES,
    MAX_STAGED_BYTES,
    RUN_OVERDUE_SECONDS,
    STAGED_FILES,
    TRIAL_EXPORT_PREFIX,
    TRIAL_INPUT_PREFIX,
    ArchiveObject,
    ObjectKey,
    Sha256,
    StagedObject,
    WorkerTrialInput,
    WorkerTrialReceipt,
    parse_worker_trial_input,
    parse_worker_trial_receipt,
    parse_worker_trial_result,
)

__all__ = [
    "MAX_ARCHIVE_BYTES",
    "MAX_STAGED_BYTES",
    "RUN_OVERDUE_SECONDS",
    "STAGED_FILES",
    "TRIAL_EXPORT_PREFIX",
    "TRIAL_INPUT_PREFIX",
    "ArchiveObject",
    "ObjectKey",
    "Sha256",
    "StagedObject",
    "WorkerTrialInput",
    "WorkerTrialReceipt",
    "parse_worker_trial_input",
    "parse_worker_trial_receipt",
    "parse_worker_trial_result",
]
