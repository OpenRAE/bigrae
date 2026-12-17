"""Node and network payload wire models and their scalar projections (ADR-032).

The models read the serialized RAES node and network payloads. The projection
functions mirror the reference backend ``raes_backend_libvirt``: ``os_family``
from ``payload.os_family`` then ``spec.node.os``, the image from
``spec.node.source`` (name verbatim), sizing from ``spec.node.resources`` (RAM
in bytes or MiB), and network membership from ``spec.infrastructure``.
"""

from __future__ import annotations

from typing import Annotated, Any, Self

from pydantic import AfterValidator, Field, StrictBool, StrictFloat, StrictInt, StrictStr, model_validator

from realization.plan.acl import AclEntry
from realization.plan.services import ServicePortEntry
from realization.plan.topology import TopologyCarrier
from realization.plan.types import RaesPlanError, RaesPlanImage, RaesPlanNetwork
from realization.plan.wire import NonBlank, NullableObject, OptionalName, PositiveNumber, WireModel, blank_as_none

__all__ = [
    "DomainControllerPlacementPayload",
    "NamedPayload",
    "NetworkPayload",
    "NodePayload",
    "identity_lookup",
    "image",
    "memory_mib",
    "network",
    "os_family",
    "os_identity_term",
    "validate_cloud_runtime",
    "vcpus",
]

_MIB = 1024 * 1024


def _exactly_whole(value: float) -> float:
    """Reject a fractional value; an approximate multiple check accepts near-integers."""
    if not value.is_integer():
        raise ValueError("cpu must be a positive whole number")
    return value


#: A positive whole number of CPUs, authored as an integer or a whole float.
_WholeNumber = Annotated[StrictInt, Field(gt=0)] | Annotated[StrictFloat, Field(gt=0), AfterValidator(_exactly_whole)]


class ImageSource(WireModel):
    """Named authored image source."""

    name: NonBlank
    version: OptionalName | None = None


class NodeResources(NullableObject):
    """Authored node sizing; absent terms keep the backend default."""

    ram: PositiveNumber | None = None
    cpu: _WholeNumber | None = None


class NodeRuntime(NullableObject):
    """Native cloud runtime inventories carried on a node."""

    identity_authorities: tuple[dict[str, Any], ...] = ()
    platform_applications: tuple[dict[str, Any], ...] = ()


class NodeSpec(NullableObject):
    """The ``spec.node`` object of a node payload."""

    os: StrictStr | None = None
    os_distribution: OptionalName | None = None
    os_version: OptionalName | None = None
    source: NonBlank | ImageSource | None = None
    resources: NodeResources = NodeResources()
    runtime: NodeRuntime = NodeRuntime()
    services: tuple[ServicePortEntry, ...] | None = None


class NodeInfrastructure(NullableObject):
    """The ``spec.infrastructure`` object of a node payload."""

    networks: tuple[NonBlank, ...] | None = None
    links: tuple[NonBlank, ...] | None = None
    acls: tuple[AclEntry, ...] | None = None
    properties: tuple[dict[NonBlank, NonBlank], ...] | None = None

    @property
    def network_refs(self) -> tuple[str, ...]:
        """Return the referenced networks: ``networks`` first, then ``links``."""
        return next((refs for refs in (self.networks, self.links) if refs is not None), ())

    @property
    def selection_open(self) -> bool:
        """Return whether network placement is deliberately left to the backend.

        An explicitly present network list, also an empty or null one, is closed.
        """
        return not {"networks", "links"} & self.model_fields_set


class NodeSpecBody(NullableObject):
    """The ``spec`` object of a node payload."""

    node: NodeSpec = NodeSpec()
    infrastructure: NodeInfrastructure = NodeInfrastructure()


class NamedPayload(TopologyCarrier):
    """A payload with an authored name; the full address is the fallback name."""

    name: OptionalName | None = None
    node_name: OptionalName | None = None

    def resolved_name(self, address: str) -> str:
        """Return the authored name, or the complete canonical resource address."""
        return (self.name or self.node_name or "").strip() or address


class NodePayload(NamedPayload):
    """A serialized ``node`` resource payload."""

    os_family: StrictStr | None = None
    os_distribution: OptionalName | None = None
    os_version: OptionalName | None = None
    count: Annotated[StrictInt, Field(ge=1)] | None = None
    spec: NodeSpecBody = NodeSpecBody()

    @model_validator(mode="after")
    def _consistent_os_identity(self) -> Self:
        """Reject an OS identity term that the payload repeats with another value."""
        for field in ("os_distribution", "os_version"):
            outer, inner = os_identity_terms(self, field)
            if outer is not None and inner is not None and outer != inner:
                raise ValueError(f"conflicting {field} in node payload")
        return self


class NetworkProperties(NullableObject):
    """The ``spec.infrastructure.properties`` object of a network payload."""

    cidr: NonBlank | None = None
    gateway: NonBlank | None = None
    internal: StrictBool = False


class NetworkInfrastructure(NullableObject):
    """The ``spec.infrastructure`` object of a network payload."""

    properties: NetworkProperties = NetworkProperties()


class NetworkSpecBody(NullableObject):
    """The ``spec`` object of a network payload."""

    infrastructure: NetworkInfrastructure = NetworkInfrastructure()


class NetworkPayload(NamedPayload):
    """A serialized ``network`` resource payload."""

    spec: NetworkSpecBody = NetworkSpecBody()


class DomainControllerPlacementPayload(NamedPayload):
    """A ``domain-controller-placement`` payload; only its target is read."""

    target_address: NonBlank


def os_identity_terms(payload: NodePayload, field: str) -> tuple[str | None, str | None]:
    """Return the outer and ``spec.node`` OS identity term; the empty compiler default is absent."""
    outer = getattr(payload, field) or None
    inner = getattr(payload.spec.node, field) or None
    return outer, inner


def os_identity_term(payload: NodePayload, field: str) -> str | None:
    """Return the authored OS identity term from either location."""
    outer, inner = os_identity_terms(payload, field)
    return outer if outer is not None else inner


def os_family(payload: NodePayload) -> str:
    """Mirror raes_backend_libvirt._os_family: os_family, else spec.node.os."""
    return payload.os_family or payload.spec.node.os or ""


def memory_mib(resources: NodeResources) -> int | None:
    """Authored RAM -> MiB (mirror raes_backend_libvirt._memory_mib); None if absent."""
    if resources.ram is None:
        return None
    if resources.ram >= _MIB:
        return max(128, int((resources.ram + _MIB - 1) // _MIB))
    return max(128, int(resources.ram))


def vcpus(resources: NodeResources) -> int | None:
    """Authored CPU -> vcpus (mirror raes_backend_libvirt._vcpus); None if absent."""
    return None if resources.cpu is None else max(1, int(resources.cpu))


def image(spec: NodeSpec) -> RaesPlanImage | None:
    """Authored image from spec.node.source (name verbatim, mirror _image_ref)."""
    source = spec.source
    if source is None:
        return None
    if isinstance(source, ImageSource):
        return RaesPlanImage(name=source.name.strip(), version=blank_as_none(source.version))
    return RaesPlanImage(name=source.strip())


def validate_cloud_runtime(runtime: NodeRuntime) -> None:
    """Unimplemented native cloud inventories must not become VM-only success.

    Authoring admission also refuses these families. Retained inputs still
    need a worker-side barrier until literal effects and readback exist.
    """
    if runtime.identity_authorities or runtime.platform_applications:
        raise RaesPlanError("native cloud runtime realization is not available")


def network(address: str, payload: NetworkPayload) -> RaesPlanNetwork:
    """Project a network resource payload (cidr, gateway, internal)."""
    properties = payload.spec.infrastructure.properties
    return RaesPlanNetwork(
        address=address,
        name=payload.resolved_name(address),
        cidr=blank_as_none(properties.cidr),
        gateway=blank_as_none(properties.gateway),
        internal=properties.internal,
    )


def identity_lookup(resources: list[tuple[str, NamedPayload]], kind: str) -> dict[str, str]:
    """Map every handle a resource may be referenced by to its canonical address.

    Handles are the canonical address, the authored name, and the address leaf.
    Fails closed (ADR-032-R7) when two distinct resources of ``kind`` share a
    handle, since a reference to that handle would be ambiguous.
    """
    lookup: dict[str, str] = {}
    for address, payload in resources:
        for key in (address, payload.resolved_name(address), address.rsplit(".", 1)[-1]):
            if not key:
                continue
            existing = lookup.get(key)
            if existing is not None and existing != address:
                raise RaesPlanError(f"duplicate {kind} alias {key!r} maps to {existing!r} and {address!r}")
            lookup[key] = address
    return lookup
