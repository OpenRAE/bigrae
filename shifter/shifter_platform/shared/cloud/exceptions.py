"""Provider-agnostic cloud exceptions for the platform.

Re-exports canonical shared exceptions from ``shared.contracts.cloud.exceptions``
and defines platform-only task/queue exceptions.
"""

from shared.contracts.cloud.exceptions import (
    CloudError,
    CloudEventBusError,
    CloudProviderNotImplementedError,
    CloudSecretsError,
    CloudStorageError,
    ObjectPreconditionError,
)


class CloudTaskError(CloudError):
    """Error during task/container orchestration operations."""


class CloudQueueError(CloudError):
    """Error during queue operations."""


__all__ = [
    "CloudError",
    "CloudEventBusError",
    "CloudProviderNotImplementedError",
    "CloudQueueError",
    "CloudSecretsError",
    "CloudStorageError",
    "CloudTaskError",
    "ObjectPreconditionError",
]
