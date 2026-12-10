"""Log range provisioning notifications."""

from __future__ import annotations

import logging

from shared.log_sanitize import safe_log_value
from shared.messages.payloads import RangeProvisionedPayload

logger = logging.getLogger("engine.handlers")


def _handle_provisioned(event: RangeProvisionedPayload) -> None:
    """Handle range.provisioned event notification - log only, no DB updates.

    The provisioner writes all state directly to the database (instances,
    subnets). This handler serves as an audit trail for provisioning events.

    Args:
        event: Event payload with range_id, user_id, request_id.
    """
    event_id = event.get("event_id", "unknown")
    request_id = event.get("request_id")
    range_id = event.get("range_id")
    user_id = event.get("user_id")

    # Log the event for audit purposes
    logger.info(
        "Engine received range.provisioned: request_id=%s range_id=%s user_id=%s event_id=%s",
        safe_log_value(request_id),
        safe_log_value(range_id),
        safe_log_value(user_id),
        safe_log_value(event_id),
    )
