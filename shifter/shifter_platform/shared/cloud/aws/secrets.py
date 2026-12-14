"""Compatibility re-export for canonical AWS Secrets Manager adapter."""

from shared.contracts.cloud.aws.secrets import (
    AWSOwnedSecretsStore,
    AWSSecretsStore,
    Ec2SecretError,
    OwnedSecretContext,
)

__all__ = [
    "AWSOwnedSecretsStore",
    "AWSSecretsStore",
    "Ec2SecretError",
    "OwnedSecretContext",
]
