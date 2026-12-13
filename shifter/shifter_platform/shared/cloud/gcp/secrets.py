"""Compatibility re-export for canonical Google Secret Manager adapter."""

from shared.contracts.cloud.gcp.secrets import (
    CLIENT_MODULE,
    DynamicSecretPublicationPending,
    GCPSecretsStore,
    SecretLocations,
    SecretRetrySettings,
)

__all__ = [
    "CLIENT_MODULE",
    "DynamicSecretPublicationPending",
    "GCPSecretsStore",
    "SecretLocations",
    "SecretRetrySettings",
]
