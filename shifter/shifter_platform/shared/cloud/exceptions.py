"""Provider-agnostic cloud exceptions for the platform.

Re-exports canonical shared exceptions from ``shared.contracts.cloud.exceptions``
and defines platform-only task/queue exceptions.
"""

from shared.contracts.cloud.exceptions import (
    CloudError as CloudError,
)
from shared.contracts.cloud.exceptions import (
    CloudEventBusError as CloudEventBusError,
)
from shared.contracts.cloud.exceptions import (
    CloudProviderNotImplementedError as CloudProviderNotImplementedError,
)
from shared.contracts.cloud.exceptions import (
    CloudSecretsError as CloudSecretsError,
)
from shared.contracts.cloud.exceptions import (
    CloudStorageError as CloudStorageError,
)
from shared.contracts.cloud.exceptions import (
    ObjectPreconditionError as ObjectPreconditionError,
)


class CloudTaskError(CloudError):
    """Error during task/container orchestration operations."""


class CloudQueueError(CloudError):
    """Error during queue operations."""
