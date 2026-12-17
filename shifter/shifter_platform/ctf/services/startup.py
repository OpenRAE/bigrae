"""Bind CTF signal receivers and ports after Django loads all models.

``ctf.apps.CtfConfig`` loads before the models, so it cannot import CTF
services at module level. The composition root calls
``register_ctf_runtime()`` from ``config.apps.PortalConfig.ready()``.
"""

from __future__ import annotations

import ctf.signals  # noqa: F401  # registers the CTF signal receivers
from ctf.services.authorization_inventory import register_authorization_event_inventory
from ctf.services.notification.realtime import register_ctf_notifications
from ctf.services.pack_references import register_ctf_pack_references
from ctf.services.range.aggregate import register_ctf_range_aggregate_guard
from ctf.services.range.participation import admit_owned_range_remote_participation
from ctf.services.range.visibility import register_ctf_visibility_policy
from ctf.services.range.vpn import admit_assigned_range_vpn
from shared.range_workspace_aggregate import register_range_remote_participation, register_range_vpn_participation


def register_ctf_runtime() -> None:
    """Register every CTF port in the order the CTF app has always used."""
    register_ctf_notifications()
    register_ctf_visibility_policy()
    register_ctf_range_aggregate_guard()
    register_range_vpn_participation(admit_assigned_range_vpn)
    register_range_remote_participation(admit_owned_range_remote_participation)
    register_authorization_event_inventory()
    register_ctf_pack_references()
