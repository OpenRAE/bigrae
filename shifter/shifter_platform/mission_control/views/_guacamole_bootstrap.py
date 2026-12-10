"""Guacamole bootstrap polling views."""

from __future__ import annotations

from uuid import UUID

from django.urls import reverse

from mission_control.models import GuacamoleBootstrapRequest


def _bootstrap_urls(
    request_id: UUID,
    *,
    status_url_name: str = "v1:mission_control:guacamole-bootstrap-status",
    open_url_name: str = "v1:mission_control:guacamole-bootstrap-open",
) -> tuple[str, str]:
    """Return the polling URL and compatibility opener URL for a bootstrap."""
    kwargs = {"request_id": request_id}
    status_url = reverse(status_url_name, kwargs=kwargs)
    open_url = reverse(open_url_name, kwargs=kwargs)
    return status_url, open_url


def _mark_expired(bootstrap: GuacamoleBootstrapRequest) -> None:
    """Persist expiry as a failed bootstrap when the work did not finish."""
    if bootstrap.status not in {
        GuacamoleBootstrapRequest.Status.PENDING,
        GuacamoleBootstrapRequest.Status.RUNNING,
    }:
        return
    bootstrap.status = GuacamoleBootstrapRequest.Status.FAILED
    bootstrap.error_message = "Guacamole session request expired"
    bootstrap.error_status_code = 410
    bootstrap.save(update_fields=("status", "error_message", "error_status_code", "updated_at"))
