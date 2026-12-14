"""Object storage operations for CTF challenge file attachments."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import BinaryIO, Protocol, cast
from urllib.parse import urlparse
from uuid import uuid4

from django.conf import settings

from shared.cloud import get_object_storage
from shared.cloud.exceptions import CloudStorageError
from shared.log_sanitize import safe_log_value
from shared.s3 import sanitize_s3_filename

# SonarCloud S1192: extracted duplicated string literals.
BUCKET_NOT_CONFIGURED_MSG = "AWS_S3_BUCKET_NAME is not configured"

logger = logging.getLogger(__name__)

# Hosts of signed download URLs for each storage backend, and local development
# endpoints for any backend.
_AWS_HOST_SUFFIX = ".amazonaws.com"
_GCS_HOST = "storage.googleapis.com"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})

# Constraints
# 50 MB
MAX_FILE_SIZE = 50 * 1024 * 1024
MAX_FILES_PER_CHALLENGE = 10
ALLOWED_EXTENSIONS = {
    # Archives
    ".zip",
    ".tar",
    ".gz",
    ".tgz",
    ".bz2",
    ".7z",
    # Binaries / executables
    ".bin",
    ".elf",
    ".exe",
    ".dll",
    ".so",
    ".out",
    # Packet captures
    ".pcap",
    ".pcapng",
    ".cap",
    # Images
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".svg",
    # Documents
    ".pdf",
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".xml",
    ".yaml",
    ".yml",
    # Code / scripts
    ".py",
    ".js",
    ".c",
    ".cpp",
    ".h",
    ".java",
    ".rb",
    ".sh",
    ".ps1",
    # Crypto / certificates
    ".pem",
    ".crt",
    ".key",
    ".p12",
    ".pfx",
    # Disk / forensics
    ".img",
    ".iso",
    ".vmdk",
    ".dd",
    ".raw",
    ".mem",
    # Database
    ".db",
    ".sqlite",
    ".sql",
    # Other
    ".log",
    ".hex",
    ".wav",
    ".mp3",
}


class CTFFileError(Exception):
    """Raised when CTF file operations fail."""

    pass


class _UploadableFile(Protocol):
    """Minimal binary file-like surface upload_challenge_file needs.

    Structurally covers both Django's File / UploadedFile (production) and
    io.BytesIO (tests) without coupling to either concrete type.
    """

    def seek(self, offset: int, whence: int = 0, /) -> int: ...

    def read(self, size: int = -1, /) -> bytes: ...


def upload_challenge_file(
    file_obj: _UploadableFile,
    event_id: str,
    challenge_id: str,
    filename: str,
) -> tuple[str, str, int]:
    """Upload a challenge file to object storage.

    Args:
        file_obj: File-like object to upload.
        event_id: UUID of the event (for the object key path).
        challenge_id: UUID of the challenge (for the object key path).
        filename: Original filename.

    Returns:
        Tuple of (s3_key, sha256_hash, file_size_bytes).

    Raises:
        CTFFileError: If upload fails.
    """
    if not settings.AWS_S3_BUCKET_NAME:
        raise CTFFileError(BUCKET_NOT_CONFIGURED_MSG)

    safe_filename = sanitize_s3_filename(filename)
    unique_id = uuid4().hex[:12]
    s3_key = f"ctf-files/{event_id}/{challenge_id}/{unique_id}_{safe_filename}"

    # Calculate SHA256 while reading (single pass; do not retain chunks).
    sha256 = hashlib.sha256()
    file_obj.seek(0)
    file_size = 0
    while chunk := file_obj.read(8192):
        sha256.update(chunk)
        file_size += len(chunk)

    sha256_hash = sha256.hexdigest()

    file_obj.seek(0)

    try:
        get_object_storage().upload_file(
            cast("BinaryIO", file_obj),
            settings.AWS_S3_BUCKET_NAME,
            s3_key,
            content_type="application/octet-stream",
        )
    except CloudStorageError as e:
        logger.exception("CTF file upload failed: s3_key=%s", safe_log_value(s3_key))
        raise CTFFileError(f"Failed to upload to storage: {e}") from e

    logger.info("CTF file uploaded: s3_key=%s size=%d", safe_log_value(s3_key), file_size)
    return s3_key, sha256_hash, file_size


def delete_challenge_file(s3_key: str) -> None:
    """Delete a challenge file from object storage.

    Args:
        s3_key: Object key.

    Raises:
        CTFFileError: If delete fails.
    """
    if not settings.AWS_S3_BUCKET_NAME:
        raise CTFFileError(BUCKET_NOT_CONFIGURED_MSG)

    try:
        get_object_storage().delete_object(settings.AWS_S3_BUCKET_NAME, s3_key)
    except CloudStorageError as e:
        logger.exception("CTF file delete failed: s3_key=%s", safe_log_value(s3_key))
        raise CTFFileError(f"Storage delete failed: {e}") from e

    logger.info("CTF file deleted: s3_key=%s", safe_log_value(s3_key))


def generate_download_url(s3_key: str, filename: str, expires_in: int = 300) -> str:
    """Generate a presigned download URL for a challenge file.

    Args:
        s3_key: Object key.
        filename: Filename for Content-Disposition header.
        expires_in: URL expiration in seconds (default 5 minutes).

    Returns:
        Presigned URL string.

    Raises:
        CTFFileError: If URL generation fails.
    """
    if not settings.AWS_S3_BUCKET_NAME:
        raise CTFFileError(BUCKET_NOT_CONFIGURED_MSG)

    safe_filename = sanitize_s3_filename(filename)
    # Strip characters that could cause HTTP header injection (S5131).
    # Only allow alphanumeric, dash, underscore, dot, and space.
    safe_filename = re.sub(r"[^a-zA-Z0-9._\- ]", "_", safe_filename)

    try:
        url = get_object_storage().generate_presigned_download_url(
            settings.AWS_S3_BUCKET_NAME,
            s3_key,
            expires_in,
            download_filename=safe_filename,
        )
    except CloudStorageError as e:
        logger.exception("CTF download URL generation failed: s3_key=%s", safe_log_value(s3_key))
        raise CTFFileError(f"Failed to generate download URL: {e}") from e

    # Validate the presigned URL points to a trusted storage host
    _validate_download_url(url)
    return url


def _validate_download_url(url: str) -> None:
    """Validate that a presigned URL points to a trusted storage endpoint.

    Prevents open-redirect if the URL were somehow tampered with.

    Raises:
        CTFFileError: If the URL host is not a trusted storage endpoint.
    """
    host = urlparse(url).hostname or ""
    if host not in _LOCAL_HOSTS and not _is_backend_storage_host(host):
        raise CTFFileError(f"Presigned URL has unexpected host: {host}")


def _is_backend_storage_host(host: str) -> bool:
    """Return True when ``host`` is a signing host of the configured storage backend.

    AWS accepts ``s3.region.amazonaws.com`` and ``bucket.s3.region.amazonaws.com``.
    GCP accepts only the exact V4 signing host.
    """
    provider = str(settings.CLOUD_PROVIDER).lower()
    if provider == "aws":
        return host.endswith(_AWS_HOST_SUFFIX)
    if provider == "gcp":
        return host == _GCS_HOST
    return False
