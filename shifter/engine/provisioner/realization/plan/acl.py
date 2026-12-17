"""Provisioner-side extraction of RAES node ACLs (ADR-031, ADR-032).

:class:`AclEntry` validates one authored ``spec.infrastructure.acls`` entry, and
:func:`build_node_acls` normalizes action, protocol, and direction to the
reference-backend vocabulary. Any invalid field fails closed, so a malformed
ACL never becomes a broad allow.
"""

from __future__ import annotations

from typing import Self

from pydantic import StrictStr, field_validator, model_validator

from realization.plan.types import RaesPlanAcl
from realization.plan.wire import Port, WireModel, blank_as_none

__all__ = ["AclEntry", "build_node_acls"]

#: ACL vocabulary, mirrored from raes_backend_libvirt.acls (the reference backend).
_ACL_ACTIONS = {"allow": "accept", "accept": "accept", "deny": "drop", "drop": "drop"}
_ACL_PROTOCOLS = {"": "all", "all": "all", "any": "all", "tcp": "tcp", "udp": "udp"}
_ACL_DIRECTIONS = {"": "inout", "in": "in", "out": "out", "inout": "inout"}


def _normalized(value: str, vocabulary: dict[str, str], field: str) -> str:
    """Map a case-insensitive authored token to its vocabulary term."""
    term = vocabulary.get(value.lower())
    if term is None:
        raise ValueError(f"ACL unknown {field}")
    return term


class AclEntry(WireModel):
    """One authored node ACL."""

    action: StrictStr
    protocol: StrictStr = "all"
    direction: StrictStr = "inout"
    ports: tuple[Port, ...] = ()
    name: StrictStr = ""
    from_net: StrictStr = ""
    to_net: StrictStr = ""

    @field_validator("action")
    @classmethod
    def _action(cls, value: str) -> str:
        """Normalize the action to ``accept`` or ``drop``."""
        if not value:
            raise ValueError("ACL missing 'action'")
        return _normalized(value, _ACL_ACTIONS, "action")

    @field_validator("protocol")
    @classmethod
    def _protocol(cls, value: str) -> str:
        """Normalize the protocol to ``tcp``, ``udp``, or ``all``."""
        return _normalized(value, _ACL_PROTOCOLS, "protocol")

    @field_validator("direction")
    @classmethod
    def _direction(cls, value: str) -> str:
        """Normalize the direction; an omitted direction is ``inout``."""
        return _normalized(value, _ACL_DIRECTIONS, "direction")

    @model_validator(mode="after")
    def _ports_need_transport(self) -> Self:
        """Reject ports on a wildcard protocol."""
        if self.ports and self.protocol == "all":
            raise ValueError("ACL ports require protocol 'tcp' or 'udp'")
        return self


def build_node_acls(entries: tuple[AclEntry, ...]) -> tuple[RaesPlanAcl, ...]:
    """Project validated ACL entries; an unnamed entry is named by its index."""
    return tuple(
        RaesPlanAcl(
            name=entry.name.strip() or f"acl-{index}",
            action=entry.action,
            direction=entry.direction,
            protocol=entry.protocol,
            ports=entry.ports,
            from_net=blank_as_none(entry.from_net),
            to_net=blank_as_none(entry.to_net),
        )
        for index, entry in enumerate(entries)
    )
