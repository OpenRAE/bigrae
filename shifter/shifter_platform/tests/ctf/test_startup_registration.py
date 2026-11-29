"""Django startup binds every CTF port to its CTF implementation (#2866).

The CTF registrations run once from the composition root. A missing visibility
policy is fail-open: the shared fallback returns the unfiltered range list.
"""

from __future__ import annotations

from django.db.models.signals import post_save

import shared.authorization.inventory as authorization_inventory
import shared.pack_references as pack_references
import shared.range_visibility as range_visibility
import shared.range_workspace_aggregate as range_aggregate
from cms.services import range_status_changed
from ctf import signals as ctf_signals
from ctf.models import CTFChallenge, CTFEvent, CTFEventPage, CTFNotification
from ctf.services import authorization_inventory as ctf_authorization_inventory
from ctf.services import pack_references as ctf_pack_references
from ctf.services.notification import realtime
from ctf.services.range import aggregate, participation, visibility, vpn
from shared.notifications import _registry as notification_registry


def _receivers(signal, sender=None) -> list[object]:
    sync_receivers, _async_receivers = signal._live_receivers(sender)
    return list(sync_receivers)


def test_startup_binds_range_ports_to_ctf():
    assert range_visibility._policy is visibility.ctf_instance_visibility_policy
    assert range_aggregate._vpn_participation is vpn.admit_assigned_range_vpn
    assert range_aggregate._remote_participation is participation.admit_owned_range_remote_participation
    assert aggregate.ctf_range_aggregate_guard in range_aggregate._guards


def test_startup_binds_inventory_and_pack_reference_ports_to_ctf():
    assert authorization_inventory._resolvers["ctf.events"] is ctf_authorization_inventory._authorization_event_targets
    assert authorization_inventory._authority_plan_resolver is ctf_authorization_inventory.retained_event_authority_plan
    assert pack_references._projections["ctf"] is ctf_pack_references.project_ctf_pack_references


def test_startup_registers_ctf_notifications():
    assert realtime.NOTIFICATION_TYPE in notification_registry


def test_startup_connects_ctf_signal_receivers():
    status_receivers = _receivers(range_status_changed)
    assert ctf_signals.sync_ctf_participant_range_status in status_receivers
    assert ctf_signals.sync_ctf_spare_range_status in status_receivers
    for sender in (CTFEvent, CTFChallenge, CTFEventPage, CTFNotification):
        assert ctf_signals.sync_content_images_on_save in _receivers(post_save, sender)
