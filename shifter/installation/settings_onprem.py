"""Dedicated installation intent, independent of runtime bindings and release content."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import Field, model_validator

from .contract import _ContractModel
from .onprem_inventory import Address, Network, OnpremInventory, OnpremNetwork, PositiveCount, _usable
from .schema import _validate_domain
from .settings_gcp_deploy import GcpReleaseTrustSettings

ONPREM_REFERENCE_PATTERN = (
    r"(?:env:[A-Z][A-Z0-9_]*|file:[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*)"
)
Reference = Annotated[str, Field(pattern="^(?:" + ONPREM_REFERENCE_PATTERN + ")$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Hostname = Annotated[
    str,
    Field(
        min_length=4,
        max_length=253,
        pattern=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$",
    ),
]
DutyName = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[a-z](?:[a-z0-9-]{0,30}[a-z0-9])?$")]
BucketName = Annotated[str, Field(min_length=3, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")]
RatioPercent = Annotated[int, Field(strict=True, ge=50, le=95)]


class StorageBucketSettings(_ContractModel):
    """One isolated RGW bucket duty with bounded byte and object quotas."""

    duty: DutyName
    name: BucketName
    max_size_gib: PositiveCount
    max_objects: PositiveCount


class StorageSettings(_ContractModel):
    """Typed Rook/Ceph block and RGW object storage intent, without inline secrets."""

    rgw_hostname: Hostname
    rgw_tls_cert_ref: Reference
    rgw_tls_key_ref: Reference
    block_pool_quota_gib: PositiveCount
    object_pool_quota_gib: PositiveCount
    nearfull_percent: RatioPercent = 85
    backfillfull_percent: RatioPercent = 90
    full_percent: RatioPercent = 95
    buckets: list[StorageBucketSettings] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def consistent_storage(self) -> StorageSettings:
        """Require valid DNS naming, ordered full ratios, distinct references, and bounded quotas."""
        _validate_domain(self.rgw_hostname)
        if not (self.nearfull_percent < self.backfillfull_percent < self.full_percent):
            raise ValueError("storage full ratios must satisfy nearfull < backfillfull < full")
        if self.rgw_tls_cert_ref == self.rgw_tls_key_ref:
            raise ValueError("RGW TLS certificate and private key references must differ")
        duties = [bucket.duty for bucket in self.buckets]
        names = [bucket.name for bucket in self.buckets]
        if len(set(duties)) != len(duties) or len(set(names)) != len(names):
            raise ValueError("storage bucket duties and bucket names must be unique")
        if sum(bucket.max_size_gib for bucket in self.buckets) > self.object_pool_quota_gib:
            raise ValueError("bucket size quotas cannot exceed object_pool_quota_gib")
        return self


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
    storage: StorageSettings | None = None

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
        if self.storage is not None:
            if self.foundation is None:
                raise ValueError("storage installation requires explicit foundation bindings")
            if self.ca_bundle_ref in (self.storage.rgw_tls_cert_ref, self.storage.rgw_tls_key_ref):
                raise ValueError("RGW TLS references must be distinct from ca_bundle_ref")
        return self

    def _foundation_bindings(self, bindings: list[object]) -> None:
        """Validate complete bindings and exclude participant-controlled destinations."""
        foundation = self.foundation
        if foundation is None:
            raise ValueError("foundation bindings require settings.foundation")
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
