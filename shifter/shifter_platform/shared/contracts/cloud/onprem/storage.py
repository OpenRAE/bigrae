"""Dedicated Ceph RADOS Gateway (RGW) adapter implementing ObjectStorage (Django-free)."""

from __future__ import annotations

import logging
import os
import tempfile
from contextlib import nullcontext
from dataclasses import dataclass, field
from io import RawIOBase
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Protocol
from urllib.parse import urlsplit

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError
from shared.contracts.cloud.types import attachment_disposition
from shared.contracts.log_sanitize import safe_log_fingerprint

logger = logging.getLogger(__name__)

_DOWNLOAD_CHUNK_BYTES = 1024 * 1024
_DEFAULT_REGION = "us-east-1"
_DEFAULT_MAX_COPY_BYTES = 256 * 1024 * 1024
_DEFAULT_CONNECT_TIMEOUT = 10.0
_DEFAULT_READ_TIMEOUT = 30.0
_DEFAULT_MAX_ATTEMPTS = 3
_MAX_PRESIGNED_EXPIRES_SECONDS = 604800
_MAX_VERSION_ID_LENGTH = 1024
_SENTINEL_VERSIONS = frozenset({"0", "null"})
_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})
_ACCESS_DENIED_CODES = frozenset({"AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch", "Forbidden"})
_QUOTA_CODES = frozenset({"QuotaExceeded", "RequestLimitExceeded", "SlowDown"})

ALL_RGW_OPERATIONS: frozenset[str] = frozenset(
    {
        "upload_file",
        "upload_new_object",
        "delete_object",
        "copy_object",
        "copy_object_conditional",
        "head_object",
        "object_exists",
        "read_object_header",
        "download_object",
        "generate_presigned_upload_url",
        "generate_presigned_download_url",
        "tag_object",
    }
)


def _validate_https_endpoint(url: str, label: str) -> str:
    """Require a clean HTTPS origin URL without userinfo, query, or fragment."""
    cleaned = url.strip() if isinstance(url, str) else ""
    parsed = urlsplit(cleaned)
    if (
        not cleaned
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"{label} must be an HTTPS URL without userinfo, query, or fragment")
    return cleaned.rstrip("/")


def _validate_key_shape(key: str, label: str = "key") -> str:
    """Reject empty, absolute, backslash, or parent-traversal object keys/prefixes."""
    if not isinstance(key, str) or not key or key.startswith("/") or "\\" in key or "\x00" in key:
        raise CloudStorageError(f"RGW object {label} is invalid")
    if ".." in PurePosixPath(key).parts:
        raise CloudStorageError(f"RGW object {label} is invalid")
    return key


def _validate_version_id(value: object) -> str:
    """Require a non-empty, non-sentinel immutable version identifier."""
    if not isinstance(value, str):
        raise CloudStorageError("RGW object version identifier is required")
    if not value or value.strip() != value or value in _SENTINEL_VERSIONS or len(value) > _MAX_VERSION_ID_LENGTH:
        raise CloudStorageError("RGW object version identifier is invalid")
    return value


def _validate_etag(value: object) -> str:
    """Require a non-empty unquoted ETag string from a caller-supplied identity."""
    if not isinstance(value, str) or not value.strip() or '"' in value:
        raise CloudStorageError("RGW object etag is invalid")
    return value


def _validate_content_length(value: object) -> int:
    """Require a non-negative integer content length."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CloudStorageError("RGW object content_length is invalid")
    return value


def _validate_expected_identity(identity: dict[str, Any]) -> tuple[str, str, int]:
    """Validate a caller-supplied object identity and return (etag, version_id, content_length)."""
    etag = _validate_etag(identity.get("etag"))
    version_id = _validate_version_id(identity.get("version_id"))
    content_length = _validate_content_length(identity.get("content_length"))
    return etag, version_id, content_length


_INVALID_CONTENT_RANGE_MSG = "RGW ContentRange header is invalid"


def _parse_range_bounds(byte_range: str, total_str: str) -> tuple[int, int, int]:
    """Parse ``start-end`` and ``total`` numeric fields into ordered integers."""
    if "-" not in byte_range or not total_str.isdigit():
        raise CloudStorageError(_INVALID_CONTENT_RANGE_MSG)
    start_str, end_str = byte_range.split("-", 1)
    if not start_str.isdigit() or not end_str.isdigit():
        raise CloudStorageError(_INVALID_CONTENT_RANGE_MSG)
    start, end, total = int(start_str), int(end_str), int(total_str)
    if start > end or end >= total:
        raise CloudStorageError("RGW ContentRange header is inconsistent")
    return start, end, total


def _parse_content_range_total(header: object) -> tuple[int, int, int] | None:
    """Parse ``bytes start-end/total`` strictly; return None only when header is absent."""
    if header is None:
        return None
    if not isinstance(header, str) or not header.startswith("bytes "):
        raise CloudStorageError(_INVALID_CONTENT_RANGE_MSG)
    spec = header[6:].strip()
    if "/" not in spec:
        raise CloudStorageError(_INVALID_CONTENT_RANGE_MSG)
    byte_range, total_str = spec.split("/", 1)
    return _parse_range_bounds(byte_range, total_str)


def _validate_expires_in(expires_in: int) -> int:
    """Bound presigned URL lifetime to the SigV4 protocol maximum."""
    if isinstance(expires_in, bool) or not isinstance(expires_in, int):
        raise ValueError("expires_in must be a positive integer")
    if not 1 <= expires_in <= _MAX_PRESIGNED_EXPIRES_SECONDS:
        raise ValueError(f"expires_in must be between 1 and {_MAX_PRESIGNED_EXPIRES_SECONDS}")
    return expires_in


def _match_error_class(code: str, message: str, status: object) -> str:
    """Map non-precondition S3/RGW error fields to a fixed value-free class label."""
    checks = (
        (code in _QUOTA_CODES or (status == 403 and "quota" in message), "quota_exceeded"),
        (code in _NOT_FOUND_CODES or status == 404, "not_found"),
        (code in _ACCESS_DENIED_CODES or status == 403, "access_denied"),
        (code == "InvalidRange" or status == 416, "invalid_range"),
    )
    return next((label for predicate, label in checks if predicate), "storage_error")


def _classify_client_error(error: ClientError, *, is_create_write: bool = False) -> tuple[str, bool]:
    """Return (classification, is_definite_precondition) without leaking provider text.

    On destination-creating writes, a 412 observed after automatic SDK retries cannot
    prove that an earlier lost-response attempt did not create the object, so it is
    classified conservatively as ``ambiguous_precondition``. On reads, a 412 remains a
    definite ``ObjectPreconditionError`` regardless of retry count.
    """
    details = error.response.get("Error") or {}
    metadata = error.response.get("ResponseMetadata") or {}
    code = str(details.get("Code") or "")
    status = metadata.get("HTTPStatusCode")
    if code == "PreconditionFailed" or status == 412:
        retry_attempts = int(metadata.get("RetryAttempts") or 0)
        return (
            ("ambiguous_precondition", False)
            if is_create_write and retry_attempts > 0
            else ("precondition_failed", True)
        )
    message = str(details.get("Message") or "").lower()
    return _match_error_class(code, message, status), False


def _raise_for_storage_error(
    operation: str,
    error: Exception,
    bucket: str,
    key: str,
    *,
    is_create_write: bool = False,
) -> None:
    """Log a value-free error classification and raise without chaining provider payloads."""
    bucket_ref = safe_log_fingerprint(bucket)
    key_ref = safe_log_fingerprint(key)
    if isinstance(error, ClientError):
        kind, is_precondition = _classify_client_error(error, is_create_write=is_create_write)
        logger.error("rgw.%s failed bucket_ref=%s key_ref=%s class=%s", operation, bucket_ref, key_ref, kind)
        if is_precondition:
            raise ObjectPreconditionError("RGW precondition failed") from None
        if kind == "quota_exceeded":
            raise CloudStorageError("RGW storage quota exceeded") from None
        if kind == "access_denied":
            raise CloudStorageError("RGW access denied") from None
        if kind == "not_found":
            raise CloudStorageError("RGW object not found") from None
        raise CloudStorageError(f"RGW {operation} failed ({kind})") from None
    logger.error("rgw.%s failed bucket_ref=%s key_ref=%s class=transport_error", operation, bucket_ref, key_ref)
    raise CloudStorageError(f"RGW {operation} failed (transport_error)") from None


def _extract_response_identity(response: dict[str, Any]) -> tuple[str, str]:
    """Validate and extract unquoted ETag and VersionId from a provider response."""
    raw_etag = response.get("ETag")
    if not isinstance(raw_etag, str) or not raw_etag.strip('"').strip():
        raise CloudStorageError("RGW response missing valid etag")
    etag = raw_etag.strip('"')
    version_id = _validate_version_id(response.get("VersionId"))
    return etag, version_id


def _verify_response_identity(
    response: dict[str, Any],
    expected_etag: str,
    expected_version_id: str,
) -> tuple[str, str]:
    """Verify the provider returned the exact requested version and ETag."""
    actual_etag, actual_version_id = _extract_response_identity(response)
    if actual_version_id != expected_version_id or actual_etag != expected_etag:
        raise ObjectPreconditionError("RGW object identity changed during read")
    return actual_etag, actual_version_id


def _close_quietly(stream: object) -> None:
    """Close a response stream on every exit path without masking cleanup or primary errors."""
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001  # never mask primary error or skip temp cleanup
            logger.warning("rgw response stream close failed")


def _unlink_quietly(path: str | os.PathLike[str]) -> None:
    """Remove a partially written destination file if present."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        logger.warning("rgw partial download cleanup failed")


def _validate_header_response(
    response: dict[str, Any],
    content_length: int,
    expected_prefix_len: int,
) -> tuple[bool, bool]:
    """Validate ContentRange and ContentLength on a header GET; return (has_range, has_length)."""
    content_range = _parse_content_range_total(response.get("ContentRange"))
    if content_range is not None:
        start, end, total = content_range
        if start != 0 or total != content_length or end != expected_prefix_len - 1:
            raise CloudStorageError("RGW ContentRange does not match validated identity")
    raw_resp_len = response.get("ContentLength")
    if raw_resp_len is not None:
        resp_len = _validate_content_length(raw_resp_len)
        if resp_len not in (expected_prefix_len, content_length):
            raise CloudStorageError("RGW object header length does not match validated identity")
    return content_range is not None, raw_resp_len is not None


class _WritableSink(Protocol):
    """Minimal binary sink protocol accepted by bounded RGW downloads."""

    def write(self, data: memoryview, /) -> int | None:
        """Write bytes from ``data`` and return the number of bytes accepted."""
        ...


def _write_all(handle: _WritableSink, chunk: bytes) -> None:
    """Write every byte of ``chunk`` to ``handle``, handling short writes fail-closed."""
    view = memoryview(chunk)
    offset = 0
    total = len(view)
    while offset < total:
        accepted = handle.write(view[offset:])
        if isinstance(accepted, bool) or not isinstance(accepted, int) or accepted <= 0:
            raise CloudStorageError("RGW download sink made no write progress")
        if accepted > total - offset:
            raise CloudStorageError("RGW download sink reported invalid write count")
        offset += accepted


def _copy_stream_to_handle(
    stream: BinaryIO,
    handle: _WritableSink,
    max_bytes: int,
    declared_length: int | None,
) -> int:
    """Copy bounded chunks from ``stream`` into ``handle`` and verify declared length."""
    written = 0
    while True:
        chunk = stream.read(_DOWNLOAD_CHUNK_BYTES)
        if not chunk:
            break
        written += len(chunk)
        if written > max_bytes:
            raise CloudStorageError(f"RGW object exceeds max_bytes={max_bytes}")
        _write_all(handle, chunk)
    if declared_length is not None and written != declared_length:
        raise CloudStorageError("RGW object stream truncated")
    return written


def _read_prefix_chunks(stream: BinaryIO, max_bytes: int) -> bytearray:
    """Read up to ``max_bytes`` from ``stream`` across short reads."""
    chunks = bytearray()
    while len(chunks) < max_bytes:
        piece = stream.read(max_bytes - len(chunks))
        if not piece:
            break
        chunks.extend(piece)
    return chunks


def _stream_bounded(
    stream: BinaryIO,
    dest_path: str | os.PathLike[str] | BinaryIO | RawIOBase,
    max_bytes: int,
    declared_length: int | None,
) -> int:
    """Stream bytes up to ``max_bytes``, verifying declared length and closing ``stream``.

    Path destinations use a private temporary file in the target directory followed by
    atomic ``os.replace`` so open or transfer failures never delete or corrupt an
    existing file.
    """
    tmp_path: Path | None = None
    failed = False
    try:
        if isinstance(dest_path, (str, os.PathLike)):
            target = Path(dest_path)
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".rgw-dl-", delete=False) as handle:
                tmp_path = Path(handle.name)
                written = _copy_stream_to_handle(stream, handle, max_bytes, declared_length)
            os.replace(tmp_path, target)
            tmp_path = None
        else:
            with nullcontext(dest_path) as handle:
                written = _copy_stream_to_handle(stream, handle, max_bytes, declared_length)
    except OSError:
        failed = True
        logger.error("rgw download local I/O failed")
        raise CloudStorageError("RGW download failed (local_io_error)") from None
    except BaseException:
        failed = True
        raise
    finally:
        _close_quietly(stream)
        if failed and tmp_path is not None:
            _unlink_quietly(tmp_path)
    return written


def _validate_scope_keys(key_prefixes: tuple[str, ...], exact_keys: tuple[str, ...]) -> None:
    """Validate immutable slash-delimited prefixes and exact object keys."""
    if not isinstance(key_prefixes, tuple) or not isinstance(exact_keys, tuple):
        raise ValueError("scope key_prefixes and exact_keys must be tuples")
    if not key_prefixes and not exact_keys:
        raise ValueError("scope requires at least one key prefix or exact key")
    for prefix in key_prefixes:
        _validate_key_shape(prefix, label="prefix")
        if not prefix.endswith("/"):
            raise ValueError("scope key_prefixes entries must end with '/'")
    for exact_key in exact_keys:
        _validate_key_shape(exact_key, label="exact_key")


def _validate_signing_credentials(key_id: str | None, secret_key: str | None) -> None:
    """Require optional signing credentials to be supplied as a non-empty pair."""
    has_key = key_id is not None
    has_secret = secret_key is not None
    if has_key != has_secret:
        raise ValueError("signing_access_key_id and signing_secret_access_key must be supplied together")
    if has_key and (not key_id or not secret_key):
        raise ValueError("signing credentials must be non-empty")


def _validate_numeric_bounds(
    max_copy_bytes: int, connect_timeout: float, read_timeout: float, max_attempts: int
) -> None:
    """Require positive transfer ceilings, timeouts, and retry counts."""
    if isinstance(max_copy_bytes, bool) or max_copy_bytes <= 0:
        raise ValueError("max_copy_bytes must be positive")
    if connect_timeout <= 0 or read_timeout <= 0:
        raise ValueError("timeouts must be positive")
    if isinstance(max_attempts, bool) or max_attempts <= 0:
        raise ValueError("max_attempts must be positive")


@dataclass(frozen=True)
class RGWScopeBinding:
    """Explicit bucket, operation, exact-key, and slash-delimited namespace boundary."""

    bucket: str
    operations: frozenset[str]
    key_prefixes: tuple[str, ...] = ()
    exact_keys: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.bucket, str) or not self.bucket.strip():
            raise ValueError("scope bucket must be non-empty")
        valid_ops = (
            isinstance(self.operations, frozenset)
            and bool(self.operations)
            and self.operations.issubset(ALL_RGW_OPERATIONS)
        )
        if not valid_ops:
            raise ValueError("scope operations must be a non-empty frozenset subset of ALL_RGW_OPERATIONS")
        _validate_scope_keys(self.key_prefixes, self.exact_keys)

    def allows(self, bucket: str, operation: str, key: str) -> bool:
        """Return True iff this binding authorizes ``operation`` on ``bucket``/``key``."""
        return (
            bucket == self.bucket
            and operation in self.operations
            and (key in self.exact_keys or any(key.startswith(prefix) for prefix in self.key_prefixes))
        )


@dataclass(frozen=True)
class RGWStorageConfig:
    """Validated transport, trust, credential, and exact-scope bindings for RGW."""

    internal_endpoint: str
    ca_bundle_path: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    scopes: tuple[RGWScopeBinding, ...]
    signing_endpoint: str | None = None
    region: str = _DEFAULT_REGION
    session_token: str | None = field(default=None, repr=False)
    signing_access_key_id: str | None = field(default=None, repr=False)
    signing_secret_access_key: str | None = field(default=None, repr=False)
    signing_session_token: str | None = field(default=None, repr=False)
    max_copy_bytes: int = _DEFAULT_MAX_COPY_BYTES
    connect_timeout_seconds: float = _DEFAULT_CONNECT_TIMEOUT
    read_timeout_seconds: float = _DEFAULT_READ_TIMEOUT
    max_attempts: int = _DEFAULT_MAX_ATTEMPTS
    temp_dir: str | None = None
    expected_bucket_owner: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "internal_endpoint",
            _validate_https_endpoint(self.internal_endpoint, "internal_endpoint"),
        )
        signing = self.internal_endpoint if self.signing_endpoint is None else self.signing_endpoint
        object.__setattr__(self, "signing_endpoint", _validate_https_endpoint(signing, "signing_endpoint"))
        if not self.region or not self.region.strip():
            raise ValueError("region must be non-empty")
        if not self.access_key_id or not self.secret_access_key:
            raise ValueError("explicit RGW credentials are required")
        _validate_signing_credentials(self.signing_access_key_id, self.signing_secret_access_key)
        if not self.scopes:
            raise ValueError("scopes must contain at least one RGWScopeBinding")
        _validate_numeric_bounds(
            self.max_copy_bytes,
            self.connect_timeout_seconds,
            self.read_timeout_seconds,
            self.max_attempts,
        )
        if not self.ca_bundle_path or not Path(self.ca_bundle_path).is_file():
            raise CloudStorageError("RGW CA bundle file is missing")


class RGWObjectStorage:
    """Dedicated Ceph RGW implementation of the ObjectStorage protocol."""

    def __init__(
        self,
        config: RGWStorageConfig,
        *,
        client: BaseClient | None = None,
        no_retry_client: BaseClient | None = None,
        signing_client: BaseClient | None = None,
    ) -> None:
        self._config = config
        self._client = client
        self._no_retry_client = no_retry_client
        self._signing_client = signing_client

    def _build_client(
        self,
        endpoint_url: str,
        *,
        access_key_id: str,
        secret_access_key: str,
        session_token: str | None,
        total_max_attempts: int,
    ) -> BaseClient:
        botocore_config = Config(
            s3={"addressing_style": "path"},
            signature_version="s3v4",
            connect_timeout=self._config.connect_timeout_seconds,
            read_timeout=self._config.read_timeout_seconds,
            retries={"total_max_attempts": total_max_attempts, "mode": "standard"},
            proxies={},
        )
        kwargs: dict[str, Any] = {
            "region_name": self._config.region,
            "endpoint_url": endpoint_url,
            "aws_access_key_id": access_key_id,
            "aws_secret_access_key": secret_access_key,
            "verify": self._config.ca_bundle_path,
            "config": botocore_config,
        }
        if session_token is not None:
            kwargs["aws_session_token"] = session_token
        return boto3.client("s3", **kwargs)

    def _get_internal_client(self) -> BaseClient:
        if self._client is None:
            self._client = self._build_client(
                self._config.internal_endpoint,
                access_key_id=self._config.access_key_id,
                secret_access_key=self._config.secret_access_key,
                session_token=self._config.session_token,
                total_max_attempts=self._config.max_attempts,
            )
        return self._client

    def _get_no_retry_client(self) -> BaseClient:
        """Return a single-attempt internal client (zero retries) for create-only writes."""
        if self._no_retry_client is None:
            self._no_retry_client = self._build_client(
                self._config.internal_endpoint,
                access_key_id=self._config.access_key_id,
                secret_access_key=self._config.secret_access_key,
                session_token=self._config.session_token,
                total_max_attempts=1,
            )
        return self._no_retry_client

    def _get_signing_client(self) -> BaseClient:
        if self._signing_client is None:
            endpoint = self._config.signing_endpoint or self._config.internal_endpoint
            access_key = self._config.signing_access_key_id or self._config.access_key_id
            secret_key = self._config.signing_secret_access_key or self._config.secret_access_key
            session_token = (
                self._config.signing_session_token
                if self._config.signing_access_key_id is not None
                else self._config.session_token
            )
            self._signing_client = self._build_client(
                endpoint,
                access_key_id=access_key,
                secret_access_key=secret_key,
                session_token=session_token,
                total_max_attempts=1,
            )
        return self._signing_client

    def _authorize(self, bucket: str, operation: str, key: str) -> None:
        """Enforce bucket, operation, and key-prefix scope before any I/O or signing."""
        _validate_key_shape(key)
        if not any(scope.allows(bucket, operation, key) for scope in self._config.scopes):
            raise CloudStorageError("RGW operation is not permitted for this scope binding")

    def _owner_kwargs(self) -> dict[str, str]:
        """Return ``{"ExpectedBucketOwner": owner}`` when configured."""
        return {"ExpectedBucketOwner": self._config.expected_bucket_owner} if self._config.expected_bucket_owner else {}

    def _source_owner_kwargs(self) -> dict[str, str]:
        """Return ``{"ExpectedSourceBucketOwner": owner}`` when configured."""
        owner = self._config.expected_bucket_owner
        return {"ExpectedSourceBucketOwner": owner} if owner else {}

    def _resolve_identity(
        self,
        bucket: str,
        key: str,
        expected_identity: dict[str, Any] | None,
    ) -> tuple[str, str, int]:
        """Validate caller identity or resolve the exact current version via HEAD."""
        if expected_identity is None:
            resolved = self._head_object_version(bucket, key)
            return resolved["etag"], resolved["version_id"], resolved["content_length"]
        return _validate_expected_identity(expected_identity)

    def upload_file(
        self,
        file_obj: BinaryIO,
        bucket: str,
        key: str,
        content_type: str = "",
    ) -> None:
        """Upload a binary stream to ``bucket``/``key`` (supports non-seekable streams)."""
        self._authorize(bucket, "upload_file", key)
        extra_args = {"ContentType": content_type} if content_type else {}
        extra_args.update(self._owner_kwargs())
        try:
            self._get_internal_client().upload_fileobj(file_obj, bucket, key, ExtraArgs=extra_args)
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("upload_file", exc, bucket, key)

    def upload_new_object(self, bucket: str, key: str, source_path: str) -> None:
        """Atomically create ``bucket``/``key`` without automatic retries."""
        self._authorize(bucket, "upload_new_object", key)
        try:
            with open(source_path, "rb") as body:
                self._get_no_retry_client().put_object(
                    Bucket=bucket,
                    Key=key,
                    Body=body,
                    IfNoneMatch="*",
                    **self._owner_kwargs(),
                )
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("upload_new_object", exc, bucket, key, is_create_write=True)
        except OSError:
            logger.error("rgw.upload_new_object failed class=local_io_error")
            raise CloudStorageError("RGW upload_new_object failed (local_io_error)") from None

    def delete_object(self, bucket: str, key: str) -> None:
        """Delete ``bucket``/``key`` if present."""
        self._authorize(bucket, "delete_object", key)
        try:
            self._get_internal_client().delete_object(Bucket=bucket, Key=key, **self._owner_kwargs())
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("delete_object", exc, bucket, key)

    def copy_object(self, bucket: str, src_key: str, dst_key: str) -> None:
        """Server-side copy within an authorized scope."""
        self._authorize(bucket, "copy_object", src_key)
        self._authorize(bucket, "copy_object", dst_key)
        try:
            self._get_internal_client().copy_object(
                Bucket=bucket,
                CopySource={"Bucket": bucket, "Key": src_key},
                Key=dst_key,
                **self._owner_kwargs(),
                **self._source_owner_kwargs(),
            )
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("copy_object", exc, bucket, dst_key)

    def copy_object_conditional(
        self,
        bucket: str,
        src_key: str,
        dst_key: str,
        *,
        expected_identity: dict[str, Any],
    ) -> None:
        """Copy a verified source version into a new destination with atomic absence.

        Because RGW server-side copy does not uniformly enforce both source identity
        and destination absence, this method performs a bounded version-bound download
        into a private temporary file followed by non-retrying ``PutObject`` with
        ``IfNoneMatch="*"``.
        """
        self._authorize(bucket, "copy_object_conditional", src_key)
        self._authorize(bucket, "copy_object_conditional", dst_key)
        etag, version_id, content_length = _validate_expected_identity(expected_identity)
        if content_length > self._config.max_copy_bytes:
            raise CloudStorageError(f"RGW object exceeds max_copy_bytes={self._config.max_copy_bytes}")
        complete_identity = {"content_length": content_length, "etag": etag, "version_id": version_id}
        try:
            with tempfile.TemporaryDirectory(prefix="rgw-copy-", dir=self._config.temp_dir) as staging:
                staging_path = Path(staging) / "payload"
                self._download_object_unchecked(
                    bucket,
                    src_key,
                    str(staging_path),
                    max_bytes=self._config.max_copy_bytes,
                    expected_identity=complete_identity,
                )
                with open(staging_path, "rb") as body:
                    self._get_no_retry_client().put_object(
                        Bucket=bucket,
                        Key=dst_key,
                        Body=body,
                        IfNoneMatch="*",
                        **self._owner_kwargs(),
                    )
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("copy_object_conditional", exc, bucket, dst_key, is_create_write=True)
        except OSError:
            logger.error("rgw.copy_object_conditional failed class=local_io_error")
            raise CloudStorageError("RGW copy_object_conditional failed (local_io_error)") from None

    def _head_object_version(self, bucket: str, key: str, version_id: str | None = None) -> dict[str, Any]:
        """Head ``bucket``/``key`` (optionally pinned to ``version_id``) and return strict identity."""
        kwargs: dict[str, Any] = {"Bucket": bucket, "Key": key, **self._owner_kwargs()}
        if version_id is not None:
            kwargs["VersionId"] = version_id
        try:
            response = self._get_internal_client().head_object(**kwargs)
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("head_object", exc, bucket, key)
        content_length = _validate_content_length(response.get("ContentLength"))
        etag, resolved_version = _extract_response_identity(response)
        return {"content_length": content_length, "etag": etag, "version_id": resolved_version}

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        """Return object metadata with exact ``content_length``, unquoted ``etag``, and ``version_id``."""
        self._authorize(bucket, "head_object", key)
        return self._head_object_version(bucket, key)

    def object_exists(self, bucket: str, key: str) -> bool:
        """Return False only on definite object absence; raise on all other failures."""
        self._authorize(bucket, "object_exists", key)
        try:
            self._get_internal_client().head_object(Bucket=bucket, Key=key, **self._owner_kwargs())
            return True
        except ClientError as exc:
            kind, _ = _classify_client_error(exc)
            if kind == "not_found":
                return False
            _raise_for_storage_error("object_exists", exc, bucket, key)
        except BotoCoreError as exc:
            _raise_for_storage_error("object_exists", exc, bucket, key)
        return False

    def _verify_zero_length_object(self, bucket: str, key: str, etag: str, version_id: str) -> bytes:
        """Confirm an expected zero-length object still matches identity and length."""
        verified = self._head_object_version(bucket, key, version_id)
        if verified["version_id"] != version_id or verified["etag"] != etag:
            raise ObjectPreconditionError("RGW object identity changed during read")
        if verified["content_length"] != 0:
            raise CloudStorageError("RGW object length does not match validated identity")
        return b""

    def read_object_header(
        self,
        bucket: str,
        key: str,
        max_bytes: int,
        *,
        expected_identity: dict[str, Any] | None = None,
    ) -> bytes:
        """Read up to ``max_bytes`` from a version- and ETag-bound object."""
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self._authorize(bucket, "read_object_header", key)
        etag, version_id, content_length = self._resolve_identity(bucket, key, expected_identity)
        if content_length == 0:
            return self._verify_zero_length_object(bucket, key, etag, version_id)
        expected_prefix_len = min(max_bytes, content_length)
        stream: object = None
        try:
            response = self._get_internal_client().get_object(
                Bucket=bucket,
                Key=key,
                VersionId=version_id,
                IfMatch=etag,
                Range=f"bytes=0-{max_bytes - 1}",
                **self._owner_kwargs(),
            )
            stream = response["Body"]
            _verify_response_identity(response, etag, version_id)
            has_range, has_length = _validate_header_response(response, content_length, expected_prefix_len)
            chunks = _read_prefix_chunks(response["Body"], max_bytes)
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("read_object_header", exc, bucket, key)
        finally:
            if stream is not None:
                _close_quietly(stream)
        if len(chunks) < expected_prefix_len or (
            not has_range and not has_length and len(chunks) > expected_prefix_len
        ):
            raise CloudStorageError("RGW object header length does not match validated identity")
        return bytes(chunks[:expected_prefix_len])

    def _download_object_unchecked(
        self,
        bucket: str,
        key: str,
        dest_path: str | BinaryIO | RawIOBase,
        *,
        max_bytes: int,
        expected_identity: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Download a version- and ETag-bound object after caller authorization."""
        etag, version_id, declared_length = self._resolve_identity(bucket, key, expected_identity)
        if declared_length > max_bytes:
            raise CloudStorageError(f"RGW object exceeds max_bytes={max_bytes}")
        stream: object = None
        try:
            response = self._get_internal_client().get_object(
                Bucket=bucket,
                Key=key,
                VersionId=version_id,
                IfMatch=etag,
                **self._owner_kwargs(),
            )
            stream = response["Body"]
            actual_etag, actual_version = _verify_response_identity(response, etag, version_id)
            raw_response_length = response.get("ContentLength")
            response_length = None if raw_response_length is None else _validate_content_length(raw_response_length)
            if response_length is not None and response_length != declared_length:
                raise CloudStorageError("RGW response length does not match validated identity")
            written = _stream_bounded(response["Body"], dest_path, max_bytes, declared_length)
            stream = None
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("download_object", exc, bucket, key)
        finally:
            if stream is not None:
                _close_quietly(stream)
        return {"content_length": written, "etag": actual_etag, "version_id": actual_version}

    def download_object(
        self,
        bucket: str,
        key: str,
        dest_path: str | BinaryIO | RawIOBase,
        *,
        max_bytes: int,
        expected_identity: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Download a version- and ETag-bound object, bounded by ``max_bytes``."""
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self._authorize(bucket, "download_object", key)
        return self._download_object_unchecked(
            bucket,
            key,
            dest_path,
            max_bytes=max_bytes,
            expected_identity=expected_identity,
        )

    def generate_presigned_upload_url(
        self,
        bucket: str,
        key: str,
        content_type: str,
        expires_in: int,
        content_length: int | None = None,
    ) -> str:
        """Sign a single-object PUT URL against the configured signing endpoint."""
        self._authorize(bucket, "generate_presigned_upload_url", key)
        _validate_expires_in(expires_in)
        params: dict[str, Any] = {"Bucket": bucket, "Key": key, "ContentType": content_type}
        if content_length is not None:
            validated_length = _validate_content_length(content_length)
            if validated_length > self._config.max_copy_bytes:
                raise CloudStorageError(f"RGW object exceeds max_copy_bytes={self._config.max_copy_bytes}")
            params["ContentLength"] = validated_length
        try:
            return str(
                self._get_signing_client().generate_presigned_url(
                    ClientMethod="put_object",
                    Params=params,
                    ExpiresIn=expires_in,
                )
            )
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("generate_presigned_upload_url", exc, bucket, key)
        raise CloudStorageError("RGW generate_presigned_upload_url failed")

    def generate_presigned_download_url(
        self,
        bucket: str,
        key: str,
        expires_in: int = 3600,
        *,
        object_version: str | None = None,
        download_filename: str | None = None,
    ) -> str:
        """Sign a version-pinned single-object GET URL against the signing endpoint.

        When ``object_version`` is omitted, resolves the exact immutable version via
        ``head_object`` and refuses to mint a versionless download URL.
        """
        self._authorize(bucket, "generate_presigned_download_url", key)
        _validate_expires_in(expires_in)
        resolved_version = (
            self._head_object_version(bucket, key)["version_id"]
            if object_version is None
            else _validate_version_id(object_version)
        )
        params: dict[str, Any] = {"Bucket": bucket, "Key": key, "VersionId": resolved_version}
        if download_filename is not None:
            params["ResponseContentDisposition"] = attachment_disposition(download_filename)
        try:
            return str(
                self._get_signing_client().generate_presigned_url(
                    ClientMethod="get_object",
                    Params=params,
                    ExpiresIn=expires_in,
                )
            )
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("generate_presigned_download_url", exc, bucket, key)
        raise CloudStorageError("RGW generate_presigned_download_url failed")

    def tag_object(self, bucket: str, key: str, tags: dict[str, str]) -> None:
        """Apply object tags without logging tag names or values."""
        self._authorize(bucket, "tag_object", key)
        try:
            self._get_internal_client().put_object_tagging(
                Bucket=bucket,
                Key=key,
                Tagging={"TagSet": [{"Key": k, "Value": v} for k, v in tags.items()]},
                **self._owner_kwargs(),
            )
        except (ClientError, BotoCoreError) as exc:
            _raise_for_storage_error("tag_object", exc, bucket, key)
