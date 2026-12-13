"""Serialized resource model and collection for the provisioner RAES plan reader."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Self

from pydantic import model_validator

from realization.plan.composition import AccountPayload, ContentPayload, FeaturePayload
from realization.plan.topology import TopologyCarrier
from realization.plan.types import RaesPlanError
from realization.plan.values import DomainControllerPlacementPayload, NetworkPayload, NodePayload
from realization.plan.wire import NonBlank, NonEmpty, WireModel

NODE_RESOURCE_TYPE = "node"
NETWORK_RESOURCE_TYPE = "network"
CONTENT_RESOURCE_TYPE = "content-placement"
FEATURE_RESOURCE_TYPE = "feature-binding"
ACCOUNT_RESOURCE_TYPE = "account-placement"
DOMAIN_CONTROLLER_PLACEMENT_RESOURCE_TYPE = "domain-controller-placement"

#: The payload model for each supported resource type.
PAYLOAD_MODELS: dict[str, type[TopologyCarrier]] = {
    NODE_RESOURCE_TYPE: NodePayload,
    NETWORK_RESOURCE_TYPE: NetworkPayload,
    CONTENT_RESOURCE_TYPE: ContentPayload,
    FEATURE_RESOURCE_TYPE: FeaturePayload,
    ACCOUNT_RESOURCE_TYPE: AccountPayload,
    DOMAIN_CONTROLLER_PLACEMENT_RESOURCE_TYPE: DomainControllerPlacementPayload,
}
SUPPORTED_RESOURCE_TYPES: frozenset[str] = frozenset(PAYLOAD_MODELS)

ResourceType = Literal[
    "node",
    "network",
    "content-placement",
    "feature-binding",
    "account-placement",
    "domain-controller-placement",
]


class Resource(WireModel):
    """One serialized plan resource; its payload stays raw for operation equality."""

    address: NonBlank
    domain: Literal["provisioning"] = "provisioning"
    resource_type: ResourceType
    payload: dict[str, Any]
    ordering_dependencies: tuple[NonEmpty, ...] | None = None
    refresh_dependencies: tuple[NonEmpty, ...] = ()

    @model_validator(mode="after")
    def _fresh_create_dependencies(self) -> Self:
        """Require each refresh dependency to be an ordering dependency."""
        if not set(self.refresh_dependencies) <= set(self.ordering_dependencies or ()):
            raise ValueError("resource refresh_dependencies outside fresh-create ordering are unsupported")
        return self


@dataclass
class ResourceCollection:
    """Validated payloads in plan order, with resolved ordering dependencies."""

    payloads: list[tuple[str, TopologyCarrier]] = field(default_factory=list)
    ordering_dependencies: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def of[Payload: TopologyCarrier](self, model: type[Payload]) -> list[tuple[str, Payload]]:
        """Return the ``(address, payload)`` pairs of one payload model."""
        return [(address, payload) for address, payload in self.payloads if isinstance(payload, model)]


def _validate_topology_identity(payloads: list[TopologyCarrier]) -> None:
    """Require every carrier of one domain to agree on its identity."""
    signatures: dict[str, tuple[object, ...]] = {}
    for payload in payloads:
        topology = payload.domain_topology
        if topology is None:
            continue
        previous = signatures.setdefault(topology.domain_id, topology.signature)
        if previous != topology.signature:
            raise RaesPlanError("domain topology identity is inconsistent")


def collect_resources(resources: dict[str, Resource], payloads: dict[str, TopologyCarrier]) -> ResourceCollection:
    """Group validated payloads and resolve dependency aliases."""
    if any(key != resource.address for key, resource in resources.items()):
        raise RaesPlanError("resource map key must match resource.address")
    collection = ResourceCollection(payloads=[(address, payloads[address]) for address in resources])
    _validate_topology_identity(list(payloads.values()))
    aliases = {address: payload.target_address for address, payload in collection.of(DomainControllerPlacementPayload)}
    for alias, target in aliases.items():
        if target not in resources:
            raise RaesPlanError(f"domain-controller placement {alias!r} targets unknown resource {target!r}")
    for address, resource in resources.items():
        dependencies = resource.ordering_dependencies or ()
        collection.ordering_dependencies[address] = tuple(
            dict.fromkeys(aliases.get(dependency, dependency) for dependency in dependencies)
        )
    return collection
