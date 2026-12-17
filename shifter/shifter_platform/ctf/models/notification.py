"""CTFWebhook — automation model.

Split from monolithic ctf/models.py (PR #856) to satisfy python:S104
(file too large); CTFScheduledTask was further extracted to
``ctf/models/scheduled_task.py`` (#2099), and the legacy ``CTFNotification``
model was retired (#3059). Public symbols are re-exported by
ctf/models/__init__.py so ``from ctf.models import X`` keeps working unchanged.
"""

from __future__ import annotations

import logging

from django.db import models

from ._base import CTFBaseModel

logger = logging.getLogger(__name__)


class CTFWebhook(CTFBaseModel):
    """One organizer-registered webhook endpoint for an event (CTF-1203).

    Deliveries POST a JSON payload with the event type, timestamp, and
    entity data; a per-webhook secret produces an HMAC-SHA256 signature
    header so receivers can authenticate payloads.
    """

    event = models.ForeignKey(
        "ctf.CTFEvent",
        on_delete=models.CASCADE,
        related_name="webhooks",
        help_text="Event this webhook is scoped to",
    )
    url = models.URLField(
        max_length=500,
        help_text="HTTPS endpoint that receives POSTed JSON payloads",
    )
    secret = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Optional shared secret for the X-Shifter-Signature HMAC header",
    )
    subscribed_events = models.JSONField(
        default=list,
        blank=True,
        help_text="Webhook event types to deliver (empty list means all)",
    )
    active = models.BooleanField(
        default=True,
        help_text="Inactive webhooks are kept for audit but never called",
    )
    last_status = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="Outcome of the most recent delivery attempt",
    )
    last_delivery_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the most recent delivery attempt finished",
    )

    class Meta:
        """Django model metadata."""

        db_table = "ctf_webhook"
        ordering = ["created_at"]
        verbose_name = "CTF Webhook"
        verbose_name_plural = "CTF Webhooks"

    def __str__(self) -> str:
        """Return the webhook endpoint with its event."""
        return f"{self.url} ({self.event_id})"
