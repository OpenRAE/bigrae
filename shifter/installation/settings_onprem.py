"""Dedicated installation intent, independent of runtime bindings and release content."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import Field, model_validator

from .contract import _ContractModel
from .onprem_inventory import Address, Network, OnpremInventory, OnpremNetwork, _usable
from .settings_gcp_deploy import GcpReleaseTrustSettings

ONPREM_REFERENCE_PATTERN = (
    r"(?:env:[A-Z][A-Z0-9_]*|file:[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*)"
)
Reference = Annotated[str, Field(pattern="^(?:" + ONPREM_REFERENCE_PATTERN + ")$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class FoundationSettings(_ContractModel):
    """Bounded host access and infrastructure destinations, without credentials."""

    operator_user: str = Field(pattern=r"^[a-z_][a-z0-9_-]{0,31}$")
    operator_cidrs: list[Network] = Field(min_length=1, max_length=16)
    dns_servers: list[Address] = Field(min_length=1, max_length=4)
    time_servers: list[Address] = Field(min_length=1, max_length=4)
    mtu: int = Field(strict=True, ge=1280, le=9000)

    @model_validator(mode="after")
    def bounded_operator(self) -> FoundationSettings:
        """Require a non-root account and explicitly bounded management sources."""
        if self.operator_user == "root" or any(network.prefixlen < 8 for network in self.operator_cidrs):
            raise ValueError("foundation requires a non-root operator and bounded management sources")
        return self


class OnpremSettings(_ContractModel):
    """Closed operator inputs; no inline credentials or implicit trust bypass."""

    inventory: OnpremInventory
    network: OnpremNetwork
    ca_bundle_ref: Reference
    release_manifest_digest: Digest
    release_trust: GcpReleaseTrustSettings
    foundation: FoundationSettings | None = None

    @model_validator(mode="after")
    def management_membership(self) -> OnpremSettings:
        """Require each host endpoint to belong to the management segment."""
        if not all(self.network.admits_management(host.management_address) for host in self.inventory.hosts()):
            raise ValueError("host management addresses must be usable management-segment addresses")
        bindings = [host.platform_address for host in self.inventory.platform_hosts]
        assigned = [address for address in bindings if address is not None]
        if len(set(assigned)) != len(assigned) or any(
            not _usable(address, self.network.platform_cidr) or address == self.network.platform_vip
            for address in assigned
        ):
            raise ValueError("platform addresses must be distinct usable platform addresses excluding the VIP")
        if self.foundation is not None:
            self._foundation_bindings(bindings)
        return self

    def _foundation_bindings(self, bindings: list[object]) -> None:
        """Validate complete bindings and exclude participant-controlled destinations."""
        foundation = self.foundation
        assert foundation is not None
        if self.network.service_cidr.num_addresses < 16 or self.network.pod_cidr.num_addresses < 1024:
            raise ValueError("foundation networks must fit cluster DNS and three default node Pod allocations")
        if any(address is None for address in bindings) or any(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host.name) is None
            for host in self.inventory.platform_hosts
        ):
            raise ValueError("foundation requires three platform bindings and Kubernetes-compatible node names")
        denied = (
            self.network.participant_cidr,
            self.network.range_transit_cidr,
            self.network.pod_cidr,
            self.network.service_cidr,
        )
        if any(source.overlaps(segment) for source in foundation.operator_cidrs for segment in denied):
            raise ValueError("operator sources cannot overlap workload or participant segments")
        endpoints = [*foundation.dns_servers, *foundation.time_servers]
        trusted = (self.network.management_cidr, self.network.platform_cidr)
        if any(not any(_usable(address, segment) for segment in trusted) for address in endpoints):
            raise ValueError("DNS and time endpoints must be usable trusted infrastructure addresses")
