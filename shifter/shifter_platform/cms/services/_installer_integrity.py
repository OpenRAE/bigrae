"""Bound installer bytes and immutable object versions at catalog admission."""

import hashlib
import io
from collections.abc import Buffer
from typing import Any

from django.conf import settings

from cms.assets.validation import enforce_max_file_size_bytes, validate_file_extension
from cms.exceptions import CMSError
from cms.models import AgentUpload
from shared.cloud.types import ObjectStorage
from shared.uploads.inspection import validate_magic_bytes


class _InstallerInspection(io.RawIOBase):
    """Consume bounded bytes without retaining the installer in memory or on disk."""

    def __init__(self, max_bytes: int) -> None:
        super().__init__()
        self.max_bytes = max_bytes
        self.length = 0
        self.header = bytearray()
        self.digest = hashlib.sha256()

    def write(self, data: Buffer) -> int:
        chunk = bytes(data)
        if self.length + len(chunk) > self.max_bytes:
            raise CMSError("Installer exceeds declared size")
        self.length += len(chunk)
        self.digest.update(chunk)
        remaining = max(0, settings.UPLOAD_INSPECTION_MAX_HEADER_BYTES - len(self.header))
        self.header.extend(chunk[:remaining])
        return len(chunk)

    def tell(self) -> int:
        return self.length

    def writable(self) -> bool:
        return True


def installer_digest(row: AgentUpload, storage: ObjectStorage, key: str, identity: dict[str, Any]) -> str:
    """Hash the complete identity-bound stream with bounded memory and no staging disk."""
    enforce_max_file_size_bytes(row.file_size)
    with _InstallerInspection(row.file_size) as inspection:
        storage.download_object(
            row.storage_bucket, key, inspection, max_bytes=row.file_size, expected_identity=identity
        )
        if inspection.length != row.file_size:
            raise CMSError("Installer size does not match")
        validate_magic_bytes(bytes(inspection.header), validate_file_extension(row.filename))
        return inspection.digest.hexdigest()


def installer_version(identity: dict[str, Any]) -> str:
    """Require a provider-assigned immutable version rather than an ETag."""
    version = identity.get("version_id") or identity.get("generation")
    if type(version) not in (str, int) or not str(version) or str(version) in {"0", "null"}:
        raise CMSError("Installer immutable version unavailable")
    if len(str(version)) > 1024:
        raise CMSError("Installer immutable version unavailable")
    return str(version)
