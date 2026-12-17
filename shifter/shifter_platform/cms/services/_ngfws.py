"""Native device entrypoints and safe status projections."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from cms.content_authority import require_native_content_credential
from cms.exceptions import CMSError
from shared.identity_scope import ResourceScope
from shared.schemas.app import NGFWAppContext

from ._scoped_device_create import create_scoped_device
from ._scoped_devices import (
    authorize_scoped_device,
    destroy_scoped_device,
    get_scoped_device,
    list_scoped_devices,
)

if TYPE_CHECKING:
    from shared.schemas.app import NGFWAppRef, NGFWOneTimeRegistration


def list_ngfws(user: object, *, scope: ResourceScope | None = None) -> list[NGFWAppContext]:
    """List devices within the explicitly authorized native scope."""

    return list_scoped_devices(require_native_content_credential(user), scope)


def authorize_device_status(user: object, app_id: UUID | str) -> None:
    """Recheck live ``read_devices`` authority for one device status stream."""
    authorize_scoped_device(require_native_content_credential(user), app_id)


def get_ngfw(user: object, app_id: UUID | str) -> NGFWAppContext:
    """Resolve one device under current native custody."""

    return get_scoped_device(require_native_content_credential(user), app_id)


def create_ngfw(
    user: object,
    name: str,
    deployment_profile_id: int,
    registration_method: str,
    scm_credential_id: int | None = None,
    otp: NGFWOneTimeRegistration | None = None,
    *,
    scope: ResourceScope | None = None,
) -> NGFWAppRef:
    """Create a scoped device through the owning native admission."""

    credential = require_native_content_credential(user)
    if registration_method not in {"otp", "pin"}:
        raise CMSError("Invalid registration method")
    return create_scoped_device(
        credential, scope, name, deployment_profile_id, registration_method, scm_credential_id, otp
    )


def destroy_ngfw(user: object, app_id: UUID | str, confirm_name: str) -> NGFWAppRef:
    """Retire the exact device under current native authority."""

    return destroy_scoped_device(require_native_content_credential(user), app_id, confirm_name)
