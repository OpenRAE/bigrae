"""Validate the optional OpenVPN remote-access authority riding an RAES input (#2030, #2480).

The Engine projects the range's persisted ``remote_access_capability`` so the
provisioner never reads it from ``mission_control_range`` (ADR-043). The
capability's teardown window is deliberately not checked here: destroy must
still delete the generation's profile after the deadline has passed. Provision
and activation re-check the window before minting any credential.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from shared.contracts.model_validation import CLOSED_MAPPING, validate_contract
from shared.contracts.remote_access import OpenVpnBindingError, parse_openvpn_capability

from .operation_input_identity import RaesOperationInputError

_FIELD = "raes operation input remote access"


class _RemoteAccessInput(BaseModel):
    """The exact projection: the capability alone, which its own parser checks."""

    model_config = CLOSED_MAPPING

    capability: Any


@dataclass(frozen=True)
class RaesRemoteAccess:
    """The range's canonical OpenVPN capability."""

    capability: dict[str, object]

    @property
    def target_ref(self) -> str:
        """Return the single range member the capability authorizes."""
        return parse_openvpn_capability(self.capability).target_ref

    @property
    def target_refs(self) -> tuple[str, ...]:
        """Return every exact range member the capability authorizes."""
        return parse_openvpn_capability(self.capability).target_refs

    def to_transport(self) -> dict[str, object]:
        """Return the JSON-serialisable transport shape."""
        return {"capability": dict(self.capability)}


def parse_remote_access(value: object) -> RaesRemoteAccess:
    """Parse the exact remote-access projection, failing closed on any tamper."""
    projection = validate_contract(_RemoteAccessInput, value, error=RaesOperationInputError, label=_FIELD)
    try:
        capability = parse_openvpn_capability(projection.capability)
    except OpenVpnBindingError:
        raise RaesOperationInputError(f"{_FIELD} capability is invalid") from None
    return RaesRemoteAccess(capability=capability.as_dict())
