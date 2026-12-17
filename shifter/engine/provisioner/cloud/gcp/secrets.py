"""Compatibility re-export for canonical Google Secret Manager adapter."""

from shared.contracts.cloud.gcp.secrets import (
    DynamicSecretPublicationPending,
    GCPSecretsStore,
    GoogleSecretExceptions,
    SecretDeletionClient,
    SecretLocations,
    SecretManagerClient,
    SecretRetrySettings,
    delete_all,
    read_or_create,
    read_published_or_wait,
    wait_for_published_value,
)

__all__ = [
    "DynamicSecretPublicationPending",
    "GCPSecretsStore",
    "GoogleSecretExceptions",
    "SecretDeletionClient",
    "SecretLocations",
    "SecretManagerClient",
    "SecretRetrySettings",
    "delete_all",
    "read_or_create",
    "read_published_or_wait",
    "wait_for_published_value",
]
