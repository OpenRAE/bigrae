"""Named file metadata and versions under the incumbent native upload custody."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from django.db import transaction
from django.utils import timezone

from cms.content_authority import content_scope, content_scope_fields, fence_content_scope, require_content_scope
from cms.exceptions import CMSError
from cms.models import AgentUpload, AgentUploadBudget, NamedFileAsset
from shared.audit import AuditAction, AuditEntityType, AuditEvent, audit_log, principal_actor_fields

from ._file_asset_records import _UNAVAILABLE, file_asset_for_action
from ._scoped_uploads import cancel_scoped_upload, complete_scoped_upload, initiate_scoped_upload
from ._upload_scope import UploadOptions

if TYPE_CHECKING:
    from typing import Any

    from shared.credentials import CredentialContext
    from shared.identity_scope import ResourceScope
    from shared.schemas.cms_projections import UploadInitiation


def initiate_file_upload(
    credential: CredentialContext,
    name: str,
    filename: str,
    file_size: int,
    *,
    scope: ResourceScope | None,
    replaces: int | None = None,
) -> UploadInitiation:
    """Use the existing signed staging capability for opaque input bytes."""

    return initiate_scoped_upload(
        credential, scope, name, filename, file_size, "", options=UploadOptions("file", replaces)
    )


def complete_file_upload(credential: CredentialContext, token: str) -> NamedFileAsset:
    """Complete only a live file-purpose admission through the common copy flow."""

    return cast(NamedFileAsset, complete_scoped_upload(credential, token, asset_kind="file"))


def cancel_file_upload(credential: CredentialContext, token: str) -> None:
    """Cancel only this file admission; retained cleanup remains authoritative."""

    cancel_scoped_upload(credential, token, asset_kind="file")


def list_file_assets(credential: CredentialContext, *, scope: ResourceScope | None) -> list[dict[str, Any]]:
    """Return active metadata only after authorizing the selected content parent."""
    if scope is None:
        raise CMSError(_UNAVAILABLE)
    current = require_content_scope(credential, scope, "read_content")
    rows = NamedFileAsset.objects.filter(**content_scope_fields(scope))
    projection = [
        {
            "id": row.pk,
            "uuid": row.asset_uuid,
            "name": row.name,
            "original_filename": row.original_filename,
            "file_size_bytes": row.file_size_bytes,
            "created_at": row.created_at,
        }
        for row in rows
    ]
    require_content_scope(current, scope, "read_content")
    return projection


def delete_file_asset(credential: CredentialContext, identifier: int) -> None:
    """Retire an exact version; existing range uses keep their original bytes."""
    snapshot = file_asset_for_action(credential, identifier, "manage_content")
    scope = content_scope(snapshot)
    current = require_content_scope(credential, scope, "manage_content")
    upload = AgentUpload.objects.filter(
        file_asset_id=snapshot.pk, install_key=snapshot.s3_key, state="completed"
    ).first()
    if upload is None:
        raise CMSError(_UNAVAILABLE)
    with transaction.atomic():
        AgentUploadBudget.objects.select_for_update().get(pk=upload.scope_digest)
        row = (
            NamedFileAsset.objects.select_for_update()
            .filter(
                pk=snapshot.pk,
                owner_principal_uuid=snapshot.owner_principal_uuid,
                scope_generation=snapshot.scope_generation,
                s3_key=snapshot.s3_key,
                **content_scope_fields(scope),
            )
            .first()
        )
        if row is None:
            raise CMSError(_UNAVAILABLE)
        fence_content_scope(current, scope)
        row.deleted_at = timezone.now()
        row.save(update_fields=["deleted_at"])
        AgentUpload.objects.filter(pk=upload.pk).update(cleanup_pending=True)
        audit_log(
            AuditEvent(
                entity_type=AuditEntityType.FILE_ASSET,
                entity_id=row.pk,
                action=AuditAction.DELETE,
                **principal_actor_fields(current.principal),
                new_state={"upload_id": str(upload.pk)},
            ),
            strict=True,
        )
