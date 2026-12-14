"""Google Cloud Storage adapter implementing ObjectStorage protocol (Django-free)."""

from __future__ import annotations

import logging
import os
from contextlib import nullcontext
from datetime import timedelta
from io import RawIOBase
from typing import TYPE_CHECKING, Any, BinaryIO

from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError
from shared.contracts.cloud.gcp.base import import_google_module
from shared.contracts.cloud.types import attachment_disposition
from shared.contracts.log_sanitize import safe_log_value

if TYPE_CHECKING:
    from google.cloud.storage import Blob as GCSBlob
    from google.cloud.storage import Client as GCSClient
else:
    GCSClient = Any
    GCSBlob = Any

_CONDITIONAL_HEADER_READ_REQUIRES_AN_OBJECT_GENERATION = "conditional header read requires an object generation"
_API_EXCEPTIONS_MODULE = "google.api_core.exceptions"

logger = logging.getLogger(__name__)


def _downloaded_size(destination: str | BinaryIO | RawIOBase) -> int:
    """Measure a file or caller-owned stream after a completed download."""
    return os.path.getsize(destination) if isinstance(destination, (str, os.PathLike)) else destination.tell()


def _authoritative_size_and_generation(blob: GCSBlob, identity: dict[str, Any]) -> tuple[int | None, int | None]:
    """Return (size, generation) for ``blob``, reloading metadata when needed."""
    expected_len = identity.get("content_length")
    generation = identity.get("generation")
    if expected_len is None:
        blob.reload()
        expected_len = blob.size
        if generation is None:
            generation = blob.generation
    return expected_len, generation


class GCPObjectStorage:
    """GCS implementation of ObjectStorage protocol."""

    def __init__(self, *, client: GCSClient | None = None) -> None:
        self._client = client

    def _get_client(self) -> GCSClient:
        if self._client is not None:
            return self._client
        try:
            storage = import_google_module("google.cloud.storage")
            return storage.Client()
        except ImportError as e:
            raise CloudStorageError("GCP storage support requires google-cloud-storage") from e

    @staticmethod
    def _iam_signing_kwargs() -> dict[str, str]:
        """Return ``generate_signed_url`` kwargs for IAM-based V4 signing."""
        google_auth = import_google_module("google.auth")
        auth_requests = import_google_module("google.auth.transport.requests")
        credentials, _ = google_auth.default()
        if getattr(credentials, "signer", None) is not None and getattr(credentials, "signer_email", None):
            return {}
        credentials.refresh(auth_requests.Request())
        return {
            "service_account_email": credentials.service_account_email,
            "access_token": credentials.token,
        }

    def upload_file(
        self,
        file_obj: BinaryIO,
        bucket: str,
        key: str,
        content_type: str = "",
    ) -> None:
        """Upload a binary file-like object to GCS."""
        safe_key = safe_log_value(key)
        logger.debug("upload_file: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            blob = client.bucket(bucket).blob(key)
            blob.upload_from_file(file_obj, content_type=content_type or None, rewind=True)
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "upload_file: failed bucket=%s key=%s exc_type=%s", bucket, safe_key, type(e).__name__, exc_info=False
            )
            raise CloudStorageError(f"Failed to upload to GCS ({type(e).__name__})") from None
        logger.info("upload_file: success bucket=%s key=%s", bucket, safe_key)

    def upload_new_object(self, bucket: str, key: str, source_path: str) -> None:
        """Create ``bucket``/``key`` from a local file; never replace an existing object."""
        safe_key = safe_log_value(key)
        logger.debug("upload_new_object: bucket=%s key=%s", bucket, safe_key)
        google_exceptions = import_google_module(_API_EXCEPTIONS_MODULE)
        try:
            client = self._get_client()
            client.bucket(bucket).blob(key).upload_from_filename(source_path, if_generation_match=0)
        except google_exceptions.PreconditionFailed:
            raise ObjectPreconditionError("GCS object already exists") from None
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error("upload_new_object: failed bucket=%s exc_type=%s", bucket, type(e).__name__, exc_info=False)
            raise CloudStorageError(f"Failed to upload GCS object ({type(e).__name__})") from None

    def delete_object(self, bucket: str, key: str) -> None:
        """Delete ``key``; an already-absent object is success, as on S3."""
        safe_key = safe_log_value(key)
        logger.debug("delete_object: bucket=%s key=%s", bucket, safe_key)
        api_exceptions = import_google_module(_API_EXCEPTIONS_MODULE)
        try:
            client = self._get_client()
            client.bucket(bucket).blob(key).delete()
        except api_exceptions.NotFound:
            logger.info("delete_object: already absent bucket=%s key=%s", bucket, safe_key)
            return
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "delete_object: failed bucket=%s key=%s exc_type=%s", bucket, safe_key, type(e).__name__, exc_info=False
            )
            raise CloudStorageError(f"Failed to delete GCS object ({type(e).__name__})") from None
        logger.info("delete_object: success bucket=%s key=%s", bucket, safe_key)

    def copy_object(self, bucket: str, src_key: str, dst_key: str) -> None:
        """Copy a blob within the same bucket using GCS rewrite."""
        safe_src = safe_log_value(src_key)
        safe_dst = safe_log_value(dst_key)
        logger.debug("copy_object: bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)
        try:
            client = self._get_client()
            source_bucket = client.bucket(bucket)
            source_blob = source_bucket.blob(src_key)
            source_bucket.copy_blob(source_blob, source_bucket, dst_key)
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "copy_object: failed bucket=%s src=%s dst=%s exc_type=%s",
                bucket,
                safe_src,
                safe_dst,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to copy GCS object ({type(e).__name__})") from None
        logger.info("copy_object: success bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)

    def copy_object_conditional(
        self,
        bucket: str,
        src_key: str,
        dst_key: str,
        *,
        expected_identity: dict[str, Any],
    ) -> None:
        """Copy a blob gated on the source generation and destination absence."""
        generation = expected_identity.get("generation")
        if not generation:
            raise CloudStorageError("conditional copy requires a source generation")
        safe_src = safe_log_value(src_key)
        safe_dst = safe_log_value(dst_key)
        logger.debug("copy_object_conditional: bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)
        api_exceptions = import_google_module(_API_EXCEPTIONS_MODULE)
        try:
            client = self._get_client()
            source_bucket = client.bucket(bucket)
            source_blob = source_bucket.blob(src_key)
            source_bucket.copy_blob(
                source_blob,
                source_bucket,
                dst_key,
                if_source_generation_match=int(generation),
                if_generation_match=0,
            )
        except api_exceptions.PreconditionFailed:
            logger.warning(
                "copy_object_conditional: precondition failed bucket=%s src=%s dst=%s",
                bucket,
                safe_src,
                safe_dst,
            )
            raise ObjectPreconditionError(
                "GCS conditional copy precondition failed (source changed or destination exists)"
            ) from None
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "copy_object_conditional: failed bucket=%s src=%s dst=%s exc_type=%s",
                bucket,
                safe_src,
                safe_dst,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to conditionally copy GCS object ({type(e).__name__})") from None
        logger.info("copy_object_conditional: success bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)

    def download_object(
        self,
        bucket: str,
        key: str,
        dest_path: str | BinaryIO | RawIOBase,
        *,
        max_bytes: int,
        expected_identity: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Download a full blob to ``dest_path``, bounded by ``max_bytes``."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        safe_key = safe_log_value(key)
        logger.debug("download_object: bucket=%s key=%s max_bytes=%d", bucket, safe_key, max_bytes)
        api_exceptions = import_google_module(_API_EXCEPTIONS_MODULE)
        try:
            client = self._get_client()
            blob = client.bucket(bucket).blob(key)
            expected_len, generation = _authoritative_size_and_generation(blob, expected_identity or {})
            if expected_len is None or int(expected_len) > max_bytes:
                raise CloudStorageError(f"GCS object exceeds max_bytes={max_bytes}")
            download_kwargs = {"if_generation_match": int(generation)} if generation else {}
            with (
                open(dest_path, "wb") if isinstance(dest_path, (str, os.PathLike)) else nullcontext(dest_path) as handle
            ):
                blob.download_to_file(handle, **download_kwargs)
            written = _downloaded_size(dest_path)
            if written > max_bytes:
                raise CloudStorageError(f"GCS object exceeds max_bytes={max_bytes}")
        except api_exceptions.PreconditionFailed:
            logger.warning("download_object: precondition failed bucket=%s key=%s", bucket, safe_key)
            raise ObjectPreconditionError("GCS object changed since validation (generation mismatch)") from None
        except CloudStorageError:
            raise
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "download_object: failed bucket=%s key=%s exc_type=%s",
                bucket,
                safe_key,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to download GCS object ({type(e).__name__})") from None
        logger.info("download_object: success bucket=%s key=%s bytes=%d", bucket, safe_key, written)
        return {"content_length": written, "etag": str(blob.etag or ""), "generation": int(blob.generation or 0)}

    def object_exists(self, bucket: str, key: str) -> bool:
        """Return True iff the blob exists."""
        safe_key = safe_log_value(key)
        logger.debug("object_exists: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            blob = client.bucket(bucket).get_blob(key)
            return blob is not None
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "object_exists: failed bucket=%s key=%s exc_type=%s", bucket, safe_key, type(e).__name__, exc_info=False
            )
            raise CloudStorageError(f"Failed to test GCS object existence ({type(e).__name__})") from None

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        """Return object metadata and identity from GCS."""
        safe_key = safe_log_value(key)
        logger.debug("head_object: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            blob = client.bucket(bucket).get_blob(key)
            if blob is None:
                raise CloudStorageError(f"GCS object not found: gs://{bucket}/{safe_key}")
            return {
                "content_length": int(blob.size or 0),
                "etag": str(blob.etag or ""),
                "generation": int(blob.generation or 0),
            }
        except CloudStorageError:
            raise
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "head_object: failed bucket=%s key=%s exc_type=%s", bucket, safe_key, type(e).__name__, exc_info=False
            )
            raise CloudStorageError(f"Failed to head GCS object ({type(e).__name__})") from None

    def read_object_header(
        self, bucket: str, key: str, max_bytes: int, *, expected_identity: dict[str, Any] | None = None
    ) -> bytes:
        """Read up to ``max_bytes`` from the start of the blob."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        precondition = {}
        if expected_identity is not None:
            value = expected_identity.get("generation")
            if not isinstance(value, (int, str)) or isinstance(value, bool):
                raise CloudStorageError(_CONDITIONAL_HEADER_READ_REQUIRES_AN_OBJECT_GENERATION)
            try:
                generation = int(value)
            except (KeyError, ValueError, TypeError):
                raise CloudStorageError(_CONDITIONAL_HEADER_READ_REQUIRES_AN_OBJECT_GENERATION) from None
            if generation <= 0:
                raise CloudStorageError(_CONDITIONAL_HEADER_READ_REQUIRES_AN_OBJECT_GENERATION)
            precondition["if_generation_match"] = generation
        safe_key = safe_log_value(key)
        logger.debug("read_object_header: bucket=%s key=%s max_bytes=%d", bucket, safe_key, max_bytes)
        try:
            client = self._get_client()
            blob = client.bucket(bucket).blob(key)
            body = blob.download_as_bytes(start=0, end=max_bytes - 1, **precondition)
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "read_object_header: failed bucket=%s key=%s exc_type=%s",
                bucket,
                safe_key,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to read GCS object header ({type(e).__name__})") from None
        return body[:max_bytes]

    def generate_presigned_upload_url(
        self,
        bucket: str,
        key: str,
        content_type: str,
        expires_in: int,
        content_length: int | None = None,
    ) -> str:
        """Return a presigned GCS V4 PUT URL."""
        safe_key = safe_log_value(key)
        logger.debug("generate_presigned_upload_url: bucket=%s key=%s", bucket, safe_key)
        signed_headers = {"Content-Length": str(content_length)} if content_length is not None else None
        try:
            client = self._get_client()
            blob = client.bucket(bucket).blob(key)
            return blob.generate_signed_url(
                version="v4",
                expiration=timedelta(seconds=expires_in),
                method="PUT",
                content_type=content_type,
                headers=signed_headers,
                **self._iam_signing_kwargs(),
            )
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary  # noqa: BLE001
            logger.error(
                "generate_presigned_upload_url: failed bucket=%s key=%s exc_type=%s",
                bucket,
                safe_key,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError("Failed to generate GCS upload URL") from None

    def generate_presigned_download_url(
        self,
        bucket: str,
        key: str,
        expires_in: int = 3600,
        *,
        object_version: str | None = None,
        download_filename: str | None = None,
    ) -> str:
        """Return a presigned GCS V4 GET URL."""
        safe_key = safe_log_value(key)
        logger.debug("generate_presigned_download_url: bucket=%s key=%s", bucket, safe_key)
        disposition = attachment_disposition(download_filename) if download_filename is not None else None
        try:
            client = self._get_client()
            generation = int(object_version) if object_version is not None else None
            blob = client.bucket(bucket).blob(key, generation=generation)
            kwargs: dict[str, Any] = {
                "version": "v4",
                "expiration": timedelta(seconds=expires_in),
                "method": "GET",
                **self._iam_signing_kwargs(),
            }
            if generation is not None:
                kwargs["generation"] = generation
            if disposition is not None:
                kwargs["response_disposition"] = disposition
            return blob.generate_signed_url(**kwargs)
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary  # noqa: BLE001
            logger.error(
                "generate_presigned_download_url: failed bucket=%s key=%s exc_type=%s",
                bucket,
                safe_key,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError("Failed to generate GCS download URL") from None

    def tag_object(self, bucket: str, key: str, tags: dict[str, str]) -> None:
        """Apply custom metadata tags to a GCS object."""
        safe_key = safe_log_value(key)
        logger.debug("tag_object: bucket=%s key=%s tags=%s", bucket, safe_key, tags)
        try:
            client = self._get_client()
            blob = client.bucket(bucket).get_blob(key)
            if blob is None:
                raise CloudStorageError(f"GCS object not found: gs://{bucket}/{safe_key}")
            metadata = dict(blob.metadata or {})
            metadata.update(tags)
            blob.metadata = metadata
            blob.patch()
        except CloudStorageError:
            raise
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error(
                "tag_object: failed bucket=%s key=%s exc_type=%s", bucket, safe_key, type(e).__name__, exc_info=False
            )
            raise CloudStorageError(f"Failed to tag GCS object ({type(e).__name__})") from None
        logger.debug("tag_object: success bucket=%s key=%s", bucket, safe_key)
