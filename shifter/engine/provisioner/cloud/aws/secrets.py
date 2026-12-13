"""Compatibility re-export for canonical AWS Secrets Manager adapter."""

from shared.contracts.cloud.aws.secrets import (
    AWSOwnedSecretsStore as AWSOwnedSecretsStore,
)
from shared.contracts.cloud.aws.secrets import (
    AWSSecretsStore as AWSSecretsStore,
)
from shared.contracts.cloud.aws.secrets import (
    Ec2SecretError as Ec2SecretError,
)
from shared.contracts.cloud.aws.secrets import (
    OwnedSecretContext as OwnedSecretContext,
)
