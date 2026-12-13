"""S3 writer for content-addressed feature artifacts (ADR-034-R11, R12).

The acquisition Job identity may only put objects under its delivery prefix.
The key is the content digest, so an unconditional PUT stores the same bytes
again and needs no read, list, or delete permission.
"""

from __future__ import annotations

from pathlib import Path
from typing import BinaryIO, Protocol

import boto3

_OCTET_STREAM = "application/octet-stream"

__all__ = ["S3ArtifactStore"]


class _S3Uploader(Protocol):
    """The S3 client operation that the writer calls."""

    def upload_fileobj(self, fileobj: BinaryIO, bucket: str, key: str, extra_args: dict[str, str], /) -> None:
        """Upload ``fileobj`` to ``bucket``/``key`` with the ``extra_args`` object settings."""
        ...


class S3ArtifactStore:
    """Minimal S3 writer for the content-addressed prefix (no Django settings)."""

    def __init__(self, bucket: str, region: str, client: _S3Uploader | None = None) -> None:
        self._bucket = bucket
        self._client = client or boto3.client("s3", region_name=region)

    def put(self, path: Path, key: str) -> None:
        """Store the file at ``path`` under ``key``."""
        with path.open("rb") as handle:
            self._client.upload_fileobj(handle, self._bucket, key, {"ContentType": _OCTET_STREAM})
