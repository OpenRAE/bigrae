"""GCS writer for content-addressed feature artifacts (ADR-034-R11, R12).

Writes are create-only (``if_generation_match=0``): the key is the content
digest, so an object already there holds the same bytes, and the identity
needs object create only, never overwrite (which GCS authorizes as delete).
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from shared.contracts.cloud.gcp.base import import_google_module

_OCTET_STREAM = "application/octet-stream"

__all__ = ["GcsArtifactStore"]


class _GcsBlob(Protocol):
    """The GCS blob operation that the writer calls."""

    def upload_from_filename(self, filename: str, content_type: str, if_generation_match: int) -> None:
        """Upload the file at ``filename`` under the generation precondition."""
        ...


class _GcsBucket(Protocol):
    """The GCS bucket operation that the writer calls."""

    def blob(self, blob_name: str) -> _GcsBlob:
        """Return the blob named ``blob_name``."""
        ...


class _GcsClient(Protocol):
    """The GCS client operation that the writer calls."""

    def bucket(self, bucket_name: str) -> _GcsBucket:
        """Return the bucket named ``bucket_name``."""
        ...


class GcsArtifactStore:
    """Minimal GCS writer for the content-addressed prefix (no Django settings)."""

    def __init__(self, bucket: str, client: _GcsClient | None = None) -> None:
        gcs: _GcsClient = client or import_google_module("google.cloud.storage").Client()
        self._bucket = gcs.bucket(bucket)

    def put(self, path: Path, key: str) -> None:
        """Store the file at ``path`` under ``key``; an existing object is already stored."""
        precondition_failed = import_google_module("google.api_core.exceptions").PreconditionFailed
        try:
            self._bucket.blob(key).upload_from_filename(str(path), content_type=_OCTET_STREAM, if_generation_match=0)
        except precondition_failed:
            return
