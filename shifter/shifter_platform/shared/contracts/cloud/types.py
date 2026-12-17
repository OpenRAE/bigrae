"""Canonical Django-free cloud provider protocol definitions."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, runtime_checkable

if TYPE_CHECKING:
    from io import RawIOBase
    from typing import BinaryIO


_DISPOSITION_FILENAME = re.compile(r'[^"\\\x00-\x1f\x7f]{1,255}')


def attachment_disposition(filename: str) -> str:
    """Return the ``Content-Disposition`` value for a signed attachment download.

    Raises ``ValueError`` for a name that is empty, too long, or contains a quote,
    a backslash, or a control character, so the header cannot be broken.
    """
    if not _DISPOSITION_FILENAME.fullmatch(filename):
        raise ValueError("download filename is not a safe header value")
    return f'attachment; filename="{filename}"'


@runtime_checkable
class EventBus(Protocol):
    """Protocol for publishing events to a topic (SNS, Pub/Sub, etc.)."""

    def publish(
        self,
        topic_id: str,
        message: str,
        attributes: dict[str, str] | None = None,
    ) -> None:
        """Publish an event payload to ``topic_id``."""
        ...


SecretContext = TypeVar("SecretContext", contravariant=True)


@runtime_checkable
class SecretsStore(Protocol[SecretContext]):
    """Secret operations with explicit provider-specific lifecycle context.

    AWS context binds exact ownership and KMS identity. GCP context binds exact
    migration locations. Providers never reinterpret each other's context.
    """

    def get_secret(self, secret_id: str) -> str:
        """Return the secret value for ``secret_id``."""
        ...

    def read_or_create(self, context: SecretContext, factory: Callable[[], str], /) -> tuple[str, str]:
        """Return the published winner; never replace an existing credential."""
        ...

    def delete_all(self, context: SecretContext, /) -> None:
        """Delete exact authorized locations; ignore only provider absence."""
        ...


@runtime_checkable
class ObjectStorage(Protocol):
    """Protocol for object storage operations (S3, GCS, etc.)."""

    def upload_file(
        self,
        file_obj: BinaryIO,
        bucket: str,
        key: str,
        content_type: str = "",
    ) -> None:
        """Upload a binary stream to ``bucket``/``key``."""
        ...

    def upload_new_object(self, bucket: str, key: str, source_path: str) -> None:
        """Create ``bucket``/``key`` from a local file; never replace an existing object.

        Raises ``ObjectPreconditionError`` when the object already exists and
        ``CloudStorageError`` on any other failure.
        """
        ...

    def delete_object(self, bucket: str, key: str) -> None:
        """Delete ``bucket``/``key`` if present."""
        ...

    def copy_object(self, bucket: str, src_key: str, dst_key: str) -> None:
        """Copy ``src_key`` to ``dst_key`` within ``bucket``."""
        ...

    def copy_object_conditional(
        self,
        bucket: str,
        src_key: str,
        dst_key: str,
        *,
        expected_identity: dict[str, Any],
    ) -> None:
        """Copy ``src_key`` to ``dst_key`` gated on source identity.

        ``expected_identity`` is an opaque object-identity mapping as returned by
        :meth:`head_object` (provider-specific keys such as ``etag`` and
        ``generation``). Both providers enforce the source precondition; GCS also
        enforces destination absence (``if_generation_match=0``), whereas S3
        relies on the caller supplying a fresh server-controlled ``dst_key``.
        Raises ``ObjectPreconditionError`` on precondition failure and
        ``CloudStorageError`` on any other failure.
        """
        ...

    def object_exists(self, bucket: str, key: str) -> bool:
        """Return True when ``bucket``/``key`` exists."""
        ...

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        """Return object metadata/identity.

        Always includes ``content_length`` and ``etag``. Providers may include
        additional identity fields (for example GCS ``generation`` or S3
        ``version_id``) used as preconditions by :meth:`copy_object_conditional`
        and :meth:`download_object`.
        """
        ...

    def read_object_header(
        self, bucket: str, key: str, max_bytes: int, *, expected_identity: dict[str, Any] | None = None
    ) -> bytes:
        """Read up to ``max_bytes`` from the start of ``bucket``/``key``."""
        ...

    def download_object(
        self,
        bucket: str,
        key: str,
        dest_path: str | BinaryIO | RawIOBase,
        *,
        max_bytes: int,
        expected_identity: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Download to a path or caller-owned binary sink, bounded by ``max_bytes``.

        When ``expected_identity`` (as returned by :meth:`head_object`, carrying
        provider-specific ``etag`` / ``generation``) is supplied, the download is
        bound to that exact object version so an object replaced after validation
        fails closed with ``ObjectPreconditionError`` (defeats a
        head-then-download TOCTOU). Raises ``CloudStorageError`` when the object
        exceeds ``max_bytes`` or on any other failure, and ``ValueError`` when
        ``max_bytes`` is not positive. Returns the realized object identity
        (always ``content_length`` and ``etag``; providers may add ``generation``).
        """
        ...

    def generate_presigned_upload_url(
        self,
        bucket: str,
        key: str,
        content_type: str,
        expires_in: int,
        content_length: int | None = None,
    ) -> str:
        """Presign a single-object PUT.

        When ``content_length`` is given the adapter binds the exact byte length
        into its signed request where the provider reliably enforces it, so an
        oversized transfer fails at the storage layer. This is defense in depth
        only; it never replaces the server-side finalization size check.
        """
        ...

    def generate_presigned_download_url(
        self,
        bucket: str,
        key: str,
        expires_in: int = 3600,
        *,
        object_version: str | None = None,
        download_filename: str | None = None,
    ) -> str:
        """Return a short-lived signed GET URL for ``bucket``/``key``.

        ``object_version`` is a provider immutable-version selector carried as an
        opaque string: a GCS object generation (a decimal string) or an S3
        ``VersionId`` (an opaque token). When supplied, the URL is bound to that
        exact object version so a replacement after signing does not resolve.
        ``download_filename`` makes the response an attachment with that file
        name; see :func:`attachment_disposition`.
        """
        ...

    def tag_object(self, bucket: str, key: str, tags: dict[str, str]) -> None:
        """Apply metadata tags to ``bucket``/``key``."""
        ...
