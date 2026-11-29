"""Mark scenario-managed event content as drifted before an organizer edit.

Challenge, flag, hint, prerequisite, and attachment writers call this lock.
It sits below those writers and below content hydration, which also uses them.
"""

from __future__ import annotations

from uuid import UUID

from django.utils import timezone

from ctf.exceptions import CTFStateError
from ctf.models import CTFContentHydrationReceipt, CTFEvent
from ctf.services.audit import audit_content_hydration_drift


def mark_content_hydration_drift(
    event_id: UUID,
    *,
    actor_id: object | None,
    reason: str,
    allow_live_repair: bool = False,
) -> bool:
    """Lock and mark managed content before the caller mutates it."""
    receipt = CTFContentHydrationReceipt.objects.select_for_update().filter(event_id=event_id).first()
    if receipt is None:
        return False
    event = CTFEvent.objects.get(pk=event_id)
    if not event.is_content_modifiable and not (allow_live_repair and event.is_live_flag_repairable):
        raise CTFStateError(
            "Event content is not modifiable.",
            code="CTF_CONTENT_EVENT_STATE",
        )
    if receipt.state == CTFContentHydrationReceipt.State.DRIFTED:
        return False
    receipt.state = CTFContentHydrationReceipt.State.DRIFTED
    receipt.drift_reason = reason[:64]
    receipt.drifted_at = timezone.now()
    receipt.save(update_fields=["state", "drift_reason", "drifted_at", "updated_at"])

    audit_content_hydration_drift(actor_id=actor_id, receipt=receipt)
    return True
