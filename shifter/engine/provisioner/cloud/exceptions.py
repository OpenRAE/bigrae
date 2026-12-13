"""Provider-agnostic cloud exceptions for the provisioner.

Re-exports canonical shared exceptions from ``shared.contracts.cloud.exceptions``
and defines provisioner-only exceptions.
"""

from shared.contracts.cloud.exceptions import (
    CloudError,
    CloudEventBusError,
    CloudProviderNotImplementedError,
    CloudSecretsError,
    CloudStorageError,
    ObjectPreconditionError,
)


class CloudConfigStoreError(CloudError):
    """Error during config/parameter retrieval operations."""


class CloudDBAuthError(CloudError):
    """Error during database auth token generation."""


class CloudNetworkInventoryError(CloudError):
    """Error during network inventory or subnet exhaustion alert operations."""


__all__ = [
    "CloudConfigStoreError",
    "CloudDBAuthError",
    "CloudError",
    "CloudEventBusError",
    "CloudNetworkInventoryError",
    "CloudProviderNotImplementedError",
    "CloudSecretsError",
    "CloudStorageError",
    "ObjectPreconditionError",
]
