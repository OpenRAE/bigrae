"""Closed operator inventory; parsing grants no host or disk authority."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from itertools import combinations
from typing import Annotated

from pydantic import BeforeValidator, Field, PlainSerializer, WithJsonSchema, model_validator

from .contract import _ContractModel


def _text(value: object) -> str:
    """Require textual address input without numeric coercion."""
    if not isinstance(value, str):
        raise ValueError("address must be text")
    return value


Address = Annotated[IPv4Address, BeforeValidator(_text), PlainSerializer(str, return_type=str)]
Network = Annotated[
    IPv4Network,
    BeforeValidator(_text),
    PlainSerializer(str, return_type=str),
    WithJsonSchema({"type": "string", "pattern": r"^[0-9.]+/[0-9]{1,2}$", "format": "ipv4-network"}),
]
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$")]
PositiveCount = Annotated[int, Field(strict=True, gt=0, le=1048576)]


class Host(_ContractModel):
    """An exact physical identity and its separately owned boot disk."""

    name: Identifier
    hardware_id: Identifier
    management_address: Address
    ssh_host_key_sha256: str = Field(pattern=r"^SHA256:[A-Za-z0-9+/]{43}$")
    boot_disk_serial: Identifier


class DataHost(Host):
    """Platform or backup host with a dedicated data disk."""

    data_disk_serial: Identifier

    @model_validator(mode="after")
    def separate_disks(self) -> DataHost:
        """Reject reuse of the boot disk for platform or backup data."""
        if self.boot_disk_serial == self.data_disk_serial:
            raise ValueError("boot and data disks must differ")
        return self


class RangeHost(Host):
    """Separate KVM host with mirrored data disks and explicit placement bounds."""

    data_disk_serials: list[Identifier] = Field(min_length=2)
    vcpu_limit: PositiveCount
    memory_gib_limit: PositiveCount
    range_limit: PositiveCount
    network_slot_limit: PositiveCount
    range_transit_address: Address | None = None
    range_interface: str | None = Field(default=None, pattern=r"^[a-zA-Z][a-zA-Z0-9_.-]{0,14}$")

    @model_validator(mode="after")
    def separate_disks(self) -> RangeHost:
        """Require separate boot and mirrored data disks."""
        disks = [self.boot_disk_serial, *self.data_disk_serials]
        if len(set(disks)) != len(disks):
            raise ValueError("disk duties must have distinct serials")
        return self

    @model_validator(mode="after")
    def paired_transit_binding(self) -> RangeHost:
        """Never infer a missing range transit address or interface."""
        if (self.range_transit_address is None) != (self.range_interface is None):
            raise ValueError("range transit address and interface must be supplied together")
        return self


class PlatformHost(DataHost):
    """Optional foundation bindings; contract-only inventories remain valid."""

    platform_address: Address | None = None
    platform_interface: str | None = Field(default=None, pattern=r"^[a-zA-Z][a-zA-Z0-9_.-]{0,14}$")

    @model_validator(mode="after")
    def paired_binding(self) -> PlatformHost:
        """Never infer a missing address or interface."""
        if (self.platform_address is None) != (self.platform_interface is None):
            raise ValueError("platform address and interface must be supplied together")
        return self


class OnpremInventory(_ContractModel):
    """The selected dedicated footprint; later readback must verify the claims."""

    platform_hosts: list[PlatformHost] = Field(min_length=3, max_length=3)
    range_hosts: list[RangeHost] = Field(min_length=1, max_length=1024)
    backup_host: DataHost

    def hosts(self) -> list[Host]:
        """Return every host across the three physical duties."""
        return [*self.platform_hosts, *self.range_hosts, self.backup_host]

    @model_validator(mode="after")
    def separate_hosts(self) -> OnpremInventory:
        """Reject duplicate host identities and management endpoints."""
        hosts = self.hosts()
        for field in ("name", "hardware_id", "management_address"):
            if len({getattr(host, field) for host in hosts}) != len(hosts):
                raise ValueError("physical host roles must have distinct identities and endpoints")
        return self


def _usable(address: IPv4Address, network: IPv4Network) -> bool:
    """Exclude reserved and non-host addresses from assigned endpoints."""
    return (
        address in network
        and address not in (network.network_address, network.broadcast_address)
        and not (
            address.is_unspecified
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
        )
    )


class OnpremNetwork(_ContractModel):
    """Distinct IPv4 segments, one platform VIP, and bounded range transit addresses."""

    management_cidr: Network
    platform_cidr: Network
    participant_cidr: Network
    range_transit_cidr: Network
    pod_cidr: Network
    service_cidr: Network
    platform_vip: Address
    range_pool_start: Address
    range_pool_end: Address

    @model_validator(mode="after")
    def consistent_networks(self) -> OnpremNetwork:
        """Check segment separation, virtual IP membership, and pool bounds."""
        networks = [getattr(self, name) for name in type(self).model_fields if name.endswith("_cidr")]
        if any(left.overlaps(right) for left, right in combinations(networks, 2)):
            raise ValueError("network segments must not overlap")
        if not _usable(self.platform_vip, self.platform_cidr):
            raise ValueError("platform VIP must be a usable platform address")
        if not all(
            _usable(address, self.range_transit_cidr) for address in (self.range_pool_start, self.range_pool_end)
        ):
            raise ValueError("range pool must use usable range transit addresses")
        if self.range_pool_start > self.range_pool_end:
            raise ValueError("range pool bounds must be ordered")
        return self

    def admits_management(self, address: IPv4Address) -> bool:
        """Check whether an address is usable on the management segment."""
        return _usable(address, self.management_cidr)
