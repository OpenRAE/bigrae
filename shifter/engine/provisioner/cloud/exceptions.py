"""Provider-agnostic cloud exceptions for the provisioner.

Re-exports canonical shared exceptions from ``shared.contracts.cloud.exceptions``
and defines provisioner-only exceptions.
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


class CloudConfigStoreError(CloudError):
    """Error during config/parameter retrieval operations."""


class CloudDBAuthError(CloudError):
    """Error during database auth token generation."""


class CloudNetworkInventoryError(CloudError):
    """Error during network inventory or subnet exhaustion alert operations."""
