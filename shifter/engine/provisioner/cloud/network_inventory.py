"""Network inventory factory for the configured cloud provider.

The GCP network inventory adapter reads the GDC network-access configuration,
and that loader reads its secret through ``cloud.get_secrets_store``. So this
factory sits above the ``cloud`` package factories and the provisioner ``config``
package, not in the ``cloud`` package initializer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from installation.contract import BackendCapability

from cloud import _require_capability
from cloud.aws.network import AWSNetworkInventory
from cloud.exceptions import CloudProviderNotImplementedError
from cloud.gcp.network import GCPNetworkInventory

if TYPE_CHECKING:
    from cloud.types import NetworkInventory


def get_network_inventory() -> NetworkInventory:
    """Return a NetworkInventory implementation for the configured provider."""
    provider = _require_capability(BackendCapability.NETWORK_INVENTORY)
    if provider == "aws":
        return AWSNetworkInventory()
    if provider == "gcp":
        return GCPNetworkInventory()
    raise CloudProviderNotImplementedError(provider, BackendCapability.NETWORK_INVENTORY)
