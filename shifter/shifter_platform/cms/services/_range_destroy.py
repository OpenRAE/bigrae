"""Authorized cancellation and teardown, including server-owned cleanup."""

from typing import TYPE_CHECKING
from uuid import UUID

from django.db.models import Q

from cms.exceptions import CMSError
from cms.models import RangeInstance
from shared.audit import AuditActorType
from shared.credentials import CredentialContext
from shared.enums import RangeSource, ResourceStatus
from workspaces.services import WorkspaceOperation

from ._range_destroy_transition import _dispatch_compatibility_cleanup
from ._range_workspace import authorize_range_workspace
from ._scoped_range_lifecycle import destroy_expired_scoped_range, run_scoped_range_lifecycle

if TYPE_CHECKING:
    from django.contrib.auth.models import User

_MISSING_REQUEST_MSG = "Range has no associated request"


def destroy_range(credential: CredentialContext, range_instance_pk: int) -> None:
    """Tear down an authorized range by its CMS primary key."""
    run_scoped_range_lifecycle(credential, "destroy", instance_pk=range_instance_pk)


def destroy_range_by_request_id(credential: CredentialContext, request_id: str) -> None:
    """Tear down an authorized range by its request UUID."""
    run_scoped_range_lifecycle(credential, "destroy", request_id=request_id)


def cancel_range(credential: CredentialContext, range_id: int) -> None:
    """Cancel an authorized range by its CMS primary key."""
    run_scoped_range_lifecycle(credential, "cancel", instance_pk=range_id)


def cancel_range_by_request_id(credential: CredentialContext, request_id: str) -> None:
    """Cancel an authorized range by its request UUID."""
    run_scoped_range_lifecycle(credential, "cancel", request_id=request_id)


def destroy_validation_range(user: User, request_id: UUID) -> None:
    """Clean up the exact unscoped Mission Control request created by a validation command."""
    instance = (
        RangeInstance.all_objects.filter(
            Q(deleted_at__isnull=True) | Q(status=ResourceStatus.FAILED.value),
            request__request_id=request_id,
            range_source=RangeSource.MISSION_CONTROL.value,
            owner_principal_uuid__isnull=True,
            user_id=user.pk,
        )
        .exclude(status=ResourceStatus.DESTROYED.value)
        .first()
    )
    if instance is None:
        raise CMSError("Range not found")
    authorize_range_workspace(user, instance.workspace_id, WorkspaceOperation.MANAGE_RANGE)
    _dispatch_compatibility_cleanup(
        instance=instance,
        request_id=request_id,
        user=user,
        audit_entity_id=instance.range_id or 0,
    )


def destroy_expired_range(instance: RangeInstance) -> None:
    """Destroy a server-expired range through the canonical Engine lifecycle."""
    if instance.owner_principal_uuid is not None:
        destroy_expired_scoped_range(instance.uuid)
        return
    request_id = instance.request.request_id if instance.request else None
    if request_id is None:
        raise CMSError(_MISSING_REQUEST_MSG)
    _dispatch_compatibility_cleanup(
        instance=instance,
        request_id=request_id,
        user=None,
        audit_entity_id=instance.pk,
        audit_actor_type=AuditActorType.SYSTEM,
        audit_context="range_lease_expired",
    )
