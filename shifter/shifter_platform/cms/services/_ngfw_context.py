"""NGFW device projection and name validation shared by the device services."""

from __future__ import annotations

from typing import TYPE_CHECKING

from shared.schemas.app import NGFWAppContext

if TYPE_CHECKING:
    from cms.models import App


def _app_to_ngfw_context(app: App) -> NGFWAppContext:
    """Convert App model to NGFWAppContext projection.

    Internal helper - do not call from outside cms.services.
    AWS infrastructure details are owned by Engine, not exposed here.

    Args:
        app: App model with ``instance`` and ``instance.request`` loaded.
    """

    assert app.instance is not None, "App must have an instance"
    return NGFWAppContext(
        app_id=app.id,
        instance_id=app.instance.id,
        request_id=app.instance.request.request_id,
        name=app.name,
        status=app.status,
        created_at=app.created_at,
        serial_number=app.data.get("serial_number"),
    )


def _validate_ngfw_name(name: str) -> str:
    """Strip and require a non-empty NGFW display name."""
    if not name or not name.strip():
        raise ValueError("name is required")
    return name.strip()
