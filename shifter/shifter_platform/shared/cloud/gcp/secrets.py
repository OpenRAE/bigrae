"""Compatibility re-export for canonical Google Secret Manager adapter."""

from shared.contracts.cloud.gcp.secrets import (
    DynamicSecretPublicationPending,
    GCPSecretsStore,
    SecretLocations,
    SecretRetrySettings,
)

__all__ = [
    "DynamicSecretPublicationPending",
    "GCPSecretsStore",
    "SecretLocations",
    "SecretRetrySettings",
]
