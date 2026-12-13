"""Compatibility re-export for canonical Google Secret Manager adapter."""

from shared.contracts.cloud.gcp.secrets import (
    DynamicSecretPublicationPending as DynamicSecretPublicationPending,
)
from shared.contracts.cloud.gcp.secrets import (
    GCPSecretsStore as GCPSecretsStore,
)
from shared.contracts.cloud.gcp.secrets import (
    GoogleSecretExceptions as GoogleSecretExceptions,
)
from shared.contracts.cloud.gcp.secrets import (
    SecretDeletionClient as SecretDeletionClient,
)
from shared.contracts.cloud.gcp.secrets import (
    SecretLocations as SecretLocations,
)
from shared.contracts.cloud.gcp.secrets import (
    SecretManagerClient as SecretManagerClient,
)
from shared.contracts.cloud.gcp.secrets import (
    SecretRetrySettings as SecretRetrySettings,
)
from shared.contracts.cloud.gcp.secrets import (
    delete_all as delete_all,
)
from shared.contracts.cloud.gcp.secrets import (
    read_or_create as read_or_create,
)
from shared.contracts.cloud.gcp.secrets import (
    read_published_or_wait as read_published_or_wait,
)
from shared.contracts.cloud.gcp.secrets import (
    wait_for_published_value as wait_for_published_value,
)
