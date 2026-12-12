"""Dedicated installation intent, independent of runtime bindings and release content."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from .contract import _ContractModel
from .onprem_inventory import OnpremInventory, OnpremNetwork
from .settings_gcp_deploy import GcpReleaseTrustSettings

ONPREM_REFERENCE_PATTERN = (
    r"(?:env:[A-Z][A-Z0-9_]*|file:[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*)"
)
Reference = Annotated[str, Field(pattern="^(?:" + ONPREM_REFERENCE_PATTERN + ")$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class OnpremSettings(_ContractModel):
    """Closed operator inputs; no inline credentials or implicit trust bypass."""

    inventory: OnpremInventory
    network: OnpremNetwork
    ca_bundle_ref: Reference
    release_manifest_digest: Digest
    release_trust: GcpReleaseTrustSettings

    @model_validator(mode="after")
    def management_membership(self) -> OnpremSettings:
        """Require each host endpoint to belong to the management segment."""
        if not all(self.network.admits_management(host.management_address) for host in self.inventory.hosts()):
            raise ValueError("host management addresses must be usable management-segment addresses")
        return self
