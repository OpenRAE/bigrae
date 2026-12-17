"""Compatibility re-export shim for :mod:`shared.contracts.gcp_project_registration`."""

from shared.contracts.gcp_project_registration import (
    PROTECTED_IMAGE_ENV_NAMES,
    PROTECTED_PROJECT_ENV_NAMES,
    BucketName,
    GcpProjectRegistrationInput,
    GcpProjectRegistrationReceipt,
    configured_project_ids,
)

__all__ = [
    "PROTECTED_IMAGE_ENV_NAMES",
    "PROTECTED_PROJECT_ENV_NAMES",
    "BucketName",
    "GcpProjectRegistrationInput",
    "GcpProjectRegistrationReceipt",
    "configured_project_ids",
]
