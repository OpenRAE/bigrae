"""Generation-bound OpenVPN profile access at the Engine service boundary."""

from __future__ import annotations

from uuid import UUID

from engine.models import Range
from engine.services._vpn.errors import VpnProfileConflict, VpnProfileNotFound
from engine.services._vpn.profile_authority import admit_vpn_profile_authority
from engine.services._vpn.profile_delivery import get_individual_vpn_profile
from shared.credentials import CredentialContext
from shared.remote_access import OpenVpnProfile, parse_openvpn_capability


def has_openvpn_profile(user: CredentialContext, request_id: UUID, *, participation: bool = False) -> bool:
    """Project only safe readiness for the current owner and READY range."""

    if not isinstance(user, CredentialContext):
        return False
    try:
        admit_vpn_profile_authority(user, request_id, participation=participation)
        runtime = Range.objects.get(request__request_id=request_id)
        parse_openvpn_capability(runtime.remote_access_capability)
        return True
    except Exception:  # noqa: BLE001  # fail-closed readiness projection; any failure reports no profile
        return False


def get_openvpn_profile(user: CredentialContext, request_id: UUID, *, participation: bool = False) -> OpenVpnProfile:
    """Resolve and validate the current participant profile entirely in memory."""

    if not isinstance(user, CredentialContext):
        raise VpnProfileNotFound("No owned range exists")
    runtime = Range.objects.filter(request__request_id=request_id).first()
    if runtime is None:
        raise VpnProfileNotFound("Range not found")
    if runtime.status != Range.Status.READY:
        raise VpnProfileConflict("Range is not ready for VPN profile delivery")
    return get_individual_vpn_profile(user, request_id, participation=participation)
