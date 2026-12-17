"""Compute Engine client bindings for GCE range cells."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, cast

from google.api_core import exceptions as google_api_exceptions
from google.cloud import compute_v1


class ComputeCollectionClient(Protocol):
    """Subset of Compute collection clients used by this backend."""

    def get(self, **kwargs: object) -> object:
        """Return one resource or raise provider NotFound."""

    def insert(self, **kwargs: object) -> object:
        """Insert one resource and return a Compute operation."""

    def delete(self, **kwargs: object) -> object:
        """Delete one resource and return a Compute operation."""


class FirewallsCollectionClient(ComputeCollectionClient, Protocol):
    """Firewall operations additionally used to reconcile existing rules (#1711)."""

    def patch(self, **kwargs: object) -> object:
        """Converge one existing firewall rule to a new body and return an operation."""


class SubnetworksCollectionClient(ComputeCollectionClient, Protocol):
    """Subnetwork operations additionally used to converge flow-log config (#2535)."""

    def patch(self, **kwargs: object) -> object:
        """Patch one existing subnetwork with its fingerprint and return an operation."""


class RoutersCollectionClient(ComputeCollectionClient, Protocol):
    """Router operations including explicit NAT membership reconciliation."""

    def patch(self, **kwargs: object) -> object:
        """Patch NAT gateway membership after a serialized fresh read."""

    def list(self, **kwargs: object) -> Iterable[object]:
        """List regional routers to validate quota and conflicting NAT scopes."""


class ComputeInstancesClient(ComputeCollectionClient, Protocol):
    """Compute instance operations additionally used by range lifecycle."""

    def set_disk_auto_delete(self, **kwargs: object) -> object:
        """Set one attached disk's instance-deletion behavior."""

    def stop(self, **kwargs: object) -> object:
        """Stop one running instance and return a Compute operation (range pause)."""

    def start(self, **kwargs: object) -> object:
        """Start one stopped instance and return a Compute operation (range resume)."""


class OperationWaitClient(Protocol):
    """Subset of Compute operation clients used by this backend."""

    def wait(self, **kwargs: object) -> object:
        """Wait for a Compute operation and return its terminal response."""


class GoogleExceptions(Protocol):
    """Google exception module subset used by this backend."""

    NotFound: type[Exception]


@dataclass(frozen=True)
class GCEClients:
    """Compute Engine clients used by the range-cell backend."""

    networks: ComputeCollectionClient
    subnetworks: SubnetworksCollectionClient
    firewalls: FirewallsCollectionClient
    addresses: ComputeCollectionClient
    routers: RoutersCollectionClient
    instances: ComputeInstancesClient
    global_operations: OperationWaitClient
    region_operations: OperationWaitClient
    zone_operations: OperationWaitClient
    google_exceptions: GoogleExceptions
    disks: ComputeCollectionClient | None = None
    images: ComputeCollectionClient | None = None


def _build_clients() -> GCEClients:
    """Build production Compute Engine clients.

    The protocols above name only the keyword calls this backend makes, so each
    SDK client is cast to the protocol it is used through.
    """
    return GCEClients(
        networks=cast(ComputeCollectionClient, compute_v1.NetworksClient()),
        subnetworks=cast(SubnetworksCollectionClient, compute_v1.SubnetworksClient()),
        firewalls=cast(FirewallsCollectionClient, compute_v1.FirewallsClient()),
        addresses=cast(ComputeCollectionClient, compute_v1.AddressesClient()),
        routers=cast(RoutersCollectionClient, compute_v1.RoutersClient()),
        instances=cast(ComputeInstancesClient, compute_v1.InstancesClient()),
        global_operations=cast(OperationWaitClient, compute_v1.GlobalOperationsClient()),
        region_operations=cast(OperationWaitClient, compute_v1.RegionOperationsClient()),
        zone_operations=cast(OperationWaitClient, compute_v1.ZoneOperationsClient()),
        google_exceptions=cast(GoogleExceptions, google_api_exceptions),
        disks=cast(ComputeCollectionClient, compute_v1.DisksClient()),
        images=cast(ComputeCollectionClient, compute_v1.ImagesClient()),
    )
