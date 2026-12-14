"""AWS S3 adapter implementing the ObjectStorage protocol (Django-free)."""

from __future__ import annotations

import logging
import os
from contextlib import nullcontext
from io import RawIOBase
from typing import Any, BinaryIO

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError
from shared.contracts.cloud.types import attachment_disposition
from shared.contracts.log_sanitize import safe_log_value

logger = logging.getLogger(__name__)

#: Streaming chunk size for bounded full-object downloads.
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024


def _stream_capped_to_file(stream: BinaryIO, dest_path: str | BinaryIO | RawIOBase, max_bytes: int) -> int:
    """Stream ``stream`` to ``dest_path`` in chunks, aborting past ``max_bytes``.

    Returns the number of bytes written. Raises ``CloudStorageError`` the moment
    the running total would exceed ``max_bytes``. The stream is always closed.
    """
    written = 0
    try:
        with open(dest_path, "wb") if isinstance(dest_path, (str, os.PathLike)) else nullcontext(dest_path) as handle:
            while True:
                chunk = stream.read(_DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise CloudStorageError(f"S3 object exceeds max_bytes={max_bytes}")
                handle.write(chunk)
    finally:
        stream.close()
    return written


def _is_not_found(error: ClientError) -> bool:
    """Return True when an S3 ClientError reports a missing object (HTTP 404)."""
    code = (error.response.get("Error") or {}).get("Code")
    status = (error.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return code in {"404", "NoSuchKey", "NotFound"} or status == 404


def _error_label(error: Exception) -> str:
    """Return a value-free error classification label for S3 failures."""
    if isinstance(error, ClientError):
        return str((error.response.get("Error") or {}).get("Code") or type(error).__name__)
    return type(error).__name__


class AWSObjectStorage:
    """S3 implementation of ObjectStorage protocol."""

    def __init__(
        self,
        *,
        region: str = "us-east-2",
        endpoint_url: str | None = None,
        expected_bucket_owner: str = "",
        client: BaseClient | None = None,
    ) -> None:
        self._region = region or "us-east-2"
        self._endpoint_url = endpoint_url or None
        self._expected_bucket_owner = expected_bucket_owner
        self._client = client

    def _get_client(self) -> BaseClient:
        if self._client is not None:
            return self._client
        endpoint_url = self._endpoint_url or f"https://s3.{self._region}.amazonaws.com"
        config = Config(
            s3={"addressing_style": "virtual"},
            signature_version="s3v4",
        )
        return boto3.client(
            "s3",
            region_name=self._region,
            endpoint_url=endpoint_url,
            config=config,
        )

    def _owner_kwargs(self) -> dict[str, str]:
        """Return ``{"ExpectedBucketOwner": account_id}`` when configured."""
        return {"ExpectedBucketOwner": self._expected_bucket_owner} if self._expected_bucket_owner else {}

    def _verify_bucket_owner(self, client: BaseClient, bucket: str) -> None:
        """Fail closed before minting presigned URLs when owner is configured."""
        owner_kwargs = self._owner_kwargs()
        if owner_kwargs:
            client.head_bucket(Bucket=bucket, **owner_kwargs)

    def upload_file(
        self,
        file_obj: BinaryIO,
        bucket: str,
        key: str,
        content_type: str = "",
    ) -> None:
        """Upload a binary file-like object to S3."""
        safe_key = safe_log_value(key)
        logger.debug("upload_file: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            extra_args: dict[str, str] = {}
            if content_type:
                extra_args["ContentType"] = content_type
            extra_args.update(self._owner_kwargs())
            client.upload_fileobj(file_obj, bucket, key, ExtraArgs=extra_args)
        except (ClientError, BotoCoreError) as e:
            logger.error(
                "upload_file: failed bucket=%s key=%s code=%s", bucket, safe_key, _error_label(e), exc_info=False
            )
            raise CloudStorageError(f"Failed to upload to S3 ({_error_label(e)})") from None
        logger.info("upload_file: success bucket=%s key=%s", bucket, safe_key)

    def upload_new_object(self, bucket: str, key: str, source_path: str) -> None:
        """Create ``bucket``/``key`` from a local file; never replace an existing object."""
        safe_key = safe_log_value(key)
        logger.debug("upload_new_object: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            with open(source_path, "rb") as body:
                client.put_object(Bucket=bucket, Key=key, Body=body, IfNoneMatch="*", **self._owner_kwargs())
        except ClientError as e:
            code = (e.response.get("Error") or {}).get("Code")
            if code == "PreconditionFailed":
                raise ObjectPreconditionError("S3 object already exists") from None
            logger.error("upload_new_object: failed bucket=%s code=%s", bucket, _error_label(e), exc_info=False)
            raise CloudStorageError(f"Failed to upload object ({_error_label(e)})") from None
        except BotoCoreError as e:
            logger.error("upload_new_object: failed bucket=%s exc_type=%s", bucket, type(e).__name__, exc_info=False)
            raise CloudStorageError(f"Failed to upload object ({type(e).__name__})") from None

    def delete_object(self, bucket: str, key: str) -> None:
        """Delete an object from S3."""
        safe_key = safe_log_value(key)
        logger.debug("delete_object: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            client.delete_object(Bucket=bucket, Key=key, **self._owner_kwargs())
        except (ClientError, BotoCoreError) as e:
            logger.error(
                "delete_object: failed bucket=%s key=%s code=%s", bucket, safe_key, _error_label(e), exc_info=False
            )
            raise CloudStorageError(f"S3 delete failed ({_error_label(e)})") from None
        logger.info("delete_object: success bucket=%s key=%s", bucket, safe_key)

    def copy_object(self, bucket: str, src_key: str, dst_key: str) -> None:
        """Server-side copy within the same bucket. No data flows through this process."""
        safe_src = safe_log_value(src_key)
        safe_dst = safe_log_value(dst_key)
        logger.debug("copy_object: bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)
        try:
            client = self._get_client()
            owner_kwargs = self._owner_kwargs()
            copy_source_kwargs = (
                {"ExpectedSourceBucketOwner": owner_kwargs["ExpectedBucketOwner"]} if owner_kwargs else {}
            )
            client.copy_object(
                Bucket=bucket,
                CopySource={"Bucket": bucket, "Key": src_key},
                Key=dst_key,
                **owner_kwargs,
                **copy_source_kwargs,
            )
        except (ClientError, BotoCoreError) as e:
            logger.error(
                "copy_object: failed bucket=%s src=%s dst=%s code=%s",
                bucket,
                safe_src,
                safe_dst,
                _error_label(e),
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to copy S3 object ({_error_label(e)})") from None
        logger.info("copy_object: success bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)

    def copy_object_conditional(
        self,
        bucket: str,
        src_key: str,
        dst_key: str,
        *,
        expected_identity: dict[str, Any],
    ) -> None:
        """Server-side copy gated on the source ETag."""
        etag = expected_identity.get("etag")
        if not etag:
            raise CloudStorageError("conditional copy requires a source etag")
        safe_src = safe_log_value(src_key)
        safe_dst = safe_log_value(dst_key)
        logger.debug("copy_object_conditional: bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)
        try:
            client = self._get_client()
            owner_kwargs = self._owner_kwargs()
            copy_source_kwargs = (
                {"ExpectedSourceBucketOwner": owner_kwargs["ExpectedBucketOwner"]} if owner_kwargs else {}
            )
            client.copy_object(
                Bucket=bucket,
                CopySource={"Bucket": bucket, "Key": src_key},
                Key=dst_key,
                CopySourceIfMatch=etag,
                **owner_kwargs,
                **copy_source_kwargs,
            )
        except ClientError as e:
            code = (e.response.get("Error") or {}).get("Code")
            status = (e.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if code in {"PreconditionFailed", "ConditionalRequestConflict"} or status in {412, 409}:
                logger.warning(
                    "copy_object_conditional: precondition failed bucket=%s src=%s dst=%s code=%s",
                    bucket,
                    safe_src,
                    safe_dst,
                    code,
                )
                raise ObjectPreconditionError(
                    "S3 conditional copy precondition failed (source changed or destination exists)"
                ) from None
            logger.error(
                "copy_object_conditional: failed bucket=%s src=%s dst=%s code=%s",
                bucket,
                safe_src,
                safe_dst,
                _error_label(e),
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to conditionally copy S3 object ({_error_label(e)})") from None
        except BotoCoreError as e:
            logger.error(
                "copy_object_conditional: failed bucket=%s src=%s dst=%s exc_type=%s",
                bucket,
                safe_src,
                safe_dst,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to conditionally copy S3 object ({type(e).__name__})") from None
        logger.info("copy_object_conditional: success bucket=%s src=%s dst=%s", bucket, safe_src, safe_dst)

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        """Return object metadata and identity from S3."""
        safe_key = safe_log_value(key)
        logger.debug("head_object: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            response: dict[str, Any] = client.head_object(Bucket=bucket, Key=key, **self._owner_kwargs())
            return {
                "content_length": response["ContentLength"],
                "etag": response["ETag"].strip('"'),
                **({"version_id": response["VersionId"]} if response.get("VersionId") else {}),
            }
        except ClientError as e:
            if _is_not_found(e):
                raise CloudStorageError(f"S3 object not found: s3://{bucket}/{safe_key}") from e
            logger.exception("head_object: failed bucket=%s key=%s", bucket, safe_key)
            raise CloudStorageError(f"Failed to head S3 object ({_error_label(e)})") from e
        except BotoCoreError as e:
            logger.exception("head_object: failed bucket=%s key=%s exc_type=%s", bucket, safe_key, type(e).__name__)
            raise CloudStorageError(f"Failed to head S3 object ({type(e).__name__})") from e

    def read_object_header(
        self, bucket: str, key: str, max_bytes: int, *, expected_identity: dict[str, Any] | None = None
    ) -> bytes:
        """Read up to ``max_bytes`` from the start of the object using a Range GET."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        precondition = {}
        if expected_identity is not None:
            if not expected_identity.get("etag"):
                raise CloudStorageError("conditional header read requires an object etag")
            precondition["IfMatch"] = expected_identity["etag"]
        safe_key = safe_log_value(key)
        logger.debug("read_object_header: bucket=%s key=%s max_bytes=%d", bucket, safe_key, max_bytes)
        try:
            client = self._get_client()
            response = client.get_object(
                Bucket=bucket,
                Key=key,
                Range=f"bytes=0-{max_bytes - 1}",
                **precondition,
                **self._owner_kwargs(),
            )
            stream = response["Body"]
            try:
                body = stream.read(max_bytes)
            finally:
                stream.close()
        except (ClientError, BotoCoreError) as e:
            logger.error(
                "read_object_header: failed bucket=%s key=%s code=%s", bucket, safe_key, _error_label(e), exc_info=False
            )
            raise CloudStorageError(f"Failed to read S3 object header ({_error_label(e)})") from None
        return body[:max_bytes]

    def download_object(
        self,
        bucket: str,
        key: str,
        dest_path: str | BinaryIO | RawIOBase,
        *,
        max_bytes: int,
        expected_identity: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Stream a full object to ``dest_path``, bounded by ``max_bytes``."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        safe_key = safe_log_value(key)
        logger.debug("download_object: bucket=%s key=%s max_bytes=%d", bucket, safe_key, max_bytes)
        get_kwargs: dict[str, Any] = {"Bucket": bucket, "Key": key, **self._owner_kwargs()}
        etag = (expected_identity or {}).get("etag")
        if etag:
            get_kwargs["IfMatch"] = etag
        try:
            client = self._get_client()
            response = client.get_object(**get_kwargs)
            written = _stream_capped_to_file(response["Body"], dest_path, max_bytes)
        except ClientError as e:
            code = (e.response.get("Error") or {}).get("Code")
            status = (e.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if code == "PreconditionFailed" or status == 412:
                logger.warning("download_object: precondition failed bucket=%s key=%s", bucket, safe_key)
                raise ObjectPreconditionError("S3 object changed since validation (IfMatch failed)") from None
            logger.error(
                "download_object: failed bucket=%s key=%s code=%s", bucket, safe_key, _error_label(e), exc_info=False
            )
            raise CloudStorageError(f"Failed to download S3 object ({_error_label(e)})") from None
        except BotoCoreError as e:
            logger.error(
                "download_object: failed bucket=%s key=%s exc_type=%s",
                bucket,
                safe_key,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to download S3 object ({type(e).__name__})") from None
        logger.info("download_object: success bucket=%s key=%s bytes=%d", bucket, safe_key, written)
        return {"content_length": written, "etag": response["ETag"].strip('"')}

    def object_exists(self, bucket: str, key: str) -> bool:
        """Return True iff the object exists."""
        safe_key = safe_log_value(key)
        logger.debug("object_exists: bucket=%s key=%s", bucket, safe_key)
        try:
            client = self._get_client()
            client.head_object(Bucket=bucket, Key=key, **self._owner_kwargs())
            return True
        except ClientError as e:
            if _is_not_found(e):
                return False
            code = (e.response.get("Error") or {}).get("Code")
            logger.error(
                "object_exists: unexpected ClientError bucket=%s key=%s code=%s",
                bucket,
                safe_key,
                code,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to test S3 object existence ({_error_label(e)})") from None
        except BotoCoreError as e:
            logger.error(
                "object_exists: BotoCoreError bucket=%s key=%s exc_type=%s",
                bucket,
                safe_key,
                type(e).__name__,
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to test S3 object existence ({type(e).__name__})") from None

    def generate_presigned_upload_url(
        self,
        bucket: str,
        key: str,
        content_type: str,
        expires_in: int,
        content_length: int | None = None,
    ) -> str:
        """Return a presigned S3 PUT URL."""
        safe_key = safe_log_value(key)
        logger.debug("generate_presigned_upload_url: bucket=%s key=%s", bucket, safe_key)
        params: dict[str, object] = {
            "Bucket": bucket,
            "Key": key,
            "ContentType": content_type,
        }
        if content_length is not None:
            params["ContentLength"] = content_length
        try:
            client = self._get_client()
            self._verify_bucket_owner(client, bucket)
            url: str = client.generate_presigned_url(
                ClientMethod="put_object",
                Params=params,
                ExpiresIn=expires_in,
            )
        except (ClientError, BotoCoreError) as e:
            logger.error(
                "generate_presigned_upload_url: failed bucket=%s key=%s code=%s",
                bucket,
                safe_key,
                _error_label(e),
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to generate presigned upload URL ({_error_label(e)})") from None
        return url

    def generate_presigned_download_url(
        self,
        bucket: str,
        key: str,
        expires_in: int = 3600,
        *,
        object_version: str | None = None,
        download_filename: str | None = None,
    ) -> str:
        """Return a presigned S3 GET URL."""
        safe_key = safe_log_value(key)
        logger.debug("generate_presigned_download_url: bucket=%s key=%s", bucket, safe_key)
        params: dict[str, Any] = {"Bucket": bucket, "Key": key}
        if object_version is not None:
            params["VersionId"] = object_version
        if download_filename is not None:
            params["ResponseContentDisposition"] = attachment_disposition(download_filename)
        try:
            client = self._get_client()
            self._verify_bucket_owner(client, bucket)
            url: str = client.generate_presigned_url(
                ClientMethod="get_object",
                Params=params,
                ExpiresIn=expires_in,
            )
        except (ClientError, BotoCoreError) as e:
            logger.error(
                "generate_presigned_download_url: failed bucket=%s key=%s code=%s",
                bucket,
                safe_key,
                _error_label(e),
                exc_info=False,
            )
            raise CloudStorageError(f"Failed to generate presigned download URL ({_error_label(e)})") from None
        return url

    def tag_object(self, bucket: str, key: str, tags: dict[str, str]) -> None:
        """Apply object tags in S3."""
        safe_key = safe_log_value(key)
        logger.debug("tag_object: bucket=%s key=%s tags=%s", bucket, safe_key, tags)
        try:
            client = self._get_client()
            client.put_object_tagging(
                Bucket=bucket,
                Key=key,
                Tagging={"TagSet": [{"Key": k, "Value": v} for k, v in tags.items()]},
                **self._owner_kwargs(),
            )
        except (ClientError, BotoCoreError) as e:
            logger.error(
                "tag_object: failed bucket=%s key=%s code=%s", bucket, safe_key, _error_label(e), exc_info=False
            )
            raise CloudStorageError(f"Failed to tag S3 object ({_error_label(e)})") from None
        logger.debug("tag_object: success bucket=%s key=%s", bucket, safe_key)
