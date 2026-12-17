"""Provisioner-side extraction of RAES node service ports (ADR-031, ADR-032, ADR-032-R8).

:class:`ServicePortEntry` validates one authored ``spec.node.services`` entry,
and :func:`build_node_services` projects the validated entries. Any invalid field
fails closed (ADR-032-R8): a malformed service is never dropped, an unknown
protocol is never coerced to TCP, and a declared service never widens into an
unintended ingress rule. Diagnostics name the field, never the authored value.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import StrictStr, StringConstraints, field_validator

from realization.plan.types import RaesPlanError, RaesPlanServicePort
from realization.plan.wire import Port, WireModel

__all__ = ["ServicePortEntry", "build_node_services"]

#: Supported transport protocols, mirroring the reference backend's L4 vocabulary.
_SERVICE_PROTOCOLS = frozenset({"tcp", "udp"})
#: Authored ``ServicePort.protocol`` defaults to TCP when omitted or blank (raes).
_DEFAULT_PROTOCOL = "tcp"
#: Upper bound on an accepted service name at this trust boundary. The name is never
#: provider identity; the bound stops an unbounded authored string from flowing into
#: the plan or diagnostics.
_MAX_SERVICE_NAME_LEN = 64


class ServicePortEntry(WireModel):
    """One authored node service port."""

    port: Port
    protocol: StrictStr | None = None
    name: Annotated[StrictStr, StringConstraints(strip_whitespace=True, max_length=_MAX_SERVICE_NAME_LEN)] | None = None

    @field_validator("protocol")
    @classmethod
    def _protocol(cls, value: str | None) -> str:
        """Normalize the protocol to ``tcp`` or ``udp``; omitted is ``tcp``."""
        if not value:
            return _DEFAULT_PROTOCOL
        if value.lower() not in _SERVICE_PROTOCOLS:
            raise ValueError("service protocol must be tcp or udp")
        return value.lower()


def build_node_services(entries: tuple[ServicePortEntry, ...]) -> tuple[RaesPlanServicePort, ...]:
    """Project validated services, rejecting a duplicate ``(protocol, port)`` binding.

    The separate provisioner trust boundary re-checks the SDL uniqueness
    invariant, so two entries never emit overlapping ingress rules.
    """
    services = tuple(
        RaesPlanServicePort(port=entry.port, protocol=entry.protocol or _DEFAULT_PROTOCOL, name=entry.name or "")
        for entry in entries
    )
    bindings = [(service.protocol, service.port) for service in services]
    if len(bindings) != len(set(bindings)):
        raise RaesPlanError("duplicate service binding")
    return services
