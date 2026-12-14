"""Wire model for the serialized domain-topology carrier (ADR-032-R7).

Any resource payload can carry ``domain_topology``. The carrier must name a
supported Active Directory profile and role with canonical identity terms. The
domain policy in ``realization.plan.domain`` uses the validated carriers.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import Field, StrictStr, StringConstraints, field_validator

from realization.plan.wire import CanonicalText, NonEmpty, WireModel

__all__ = ["DomainTopology", "TopologyCarrier"]

_DNS_NAME = re.compile(
    r"\A(?=.{1,253}\Z)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z"
)
_NETBIOS_NAME = re.compile(r"\A[A-Za-z0-9](?:[A-Za-z0-9-]{0,13}[A-Za-z0-9])?\Z")


class DomainTopology(WireModel):
    """One serialized identity-domain carrier."""

    domain_id: CanonicalText
    profile: Literal["active_directory"]
    dns_name: Annotated[StrictStr, StringConstraints(pattern=_DNS_NAME)]
    netbios_name: Annotated[StrictStr, StringConstraints(pattern=_NETBIOS_NAME)]
    authority_account_address: CanonicalText
    role: Literal["controller", "member"]
    controller_addresses: Annotated[tuple[NonEmpty, ...], Field(min_length=1)]

    @field_validator("controller_addresses")
    @classmethod
    def _unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Reject a repeated controller address."""
        if len(value) != len(set(value)):
            raise ValueError("domain topology address list is malformed")
        return value

    @property
    def signature(self) -> tuple[object, ...]:
        """Return the domain identity fields that must agree on every carrier."""
        return (
            self.profile,
            self.dns_name,
            self.netbios_name,
            self.authority_account_address,
            self.controller_addresses,
        )


class TopologyCarrier(WireModel):
    """Base for every resource payload: each can carry a domain topology."""

    domain_topology: DomainTopology | None = None
