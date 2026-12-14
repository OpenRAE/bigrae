"""S3 writes for the immutable audit-log archive (#327).

Each archive object is written once with ``IfNoneMatch="*"`` and a SHA-256
request checksum. An object that already exists is checked by its stored
checksum. The command that uses this adapter owns serialization, the bucket
choice, the owner policy, and hot-ledger retention. SDK imports are lazy so the
command reports a missing SDK instead of failing at import.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from botocore.client import BaseClient

_PRECONDITION_CODES = frozenset({"PreconditionFailed", "412"})


class ArchiveWrite(StrEnum):
    """Result of one create-only archive write."""

    CREATED = "created"
    EXISTS = "exists"
    FAILED = "failed"


def caller_account_id() -> str:
    """Return the AWS account of the caller identity (STS ``GetCallerIdentity``)."""
    import boto3

    return boto3.client("sts").get_caller_identity()["Account"]


class S3AuditArchive:
    """Create-only, checksum-verified archive objects in one bucket.

    Raises ``ImportError`` when the AWS SDK is not installed.
    """

    def __init__(self, bucket: str) -> None:
        import boto3

        self.bucket = bucket
        self._client: BaseClient = boto3.client("s3")

    @staticmethod
    def _owner(expected_bucket_owner: str) -> dict[str, str]:
        """Return the ``ExpectedBucketOwner`` argument when an owner is known."""
        return {"ExpectedBucketOwner": expected_bucket_owner} if expected_bucket_owner else {}

    def put_new(self, key: str, body: bytes, checksum_sha256: str, *, expected_bucket_owner: str) -> ArchiveWrite:
        """Write gzip JSONL ``body`` at ``key`` only when no object exists there."""
        from botocore.exceptions import ClientError

        try:
            self._client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=body,
                ContentType="application/x-ndjson",
                ContentEncoding="gzip",
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=checksum_sha256,
                IfNoneMatch="*",
                **self._owner(expected_bucket_owner),
            )
        except ClientError as e:
            code = str(e.response.get("Error", {}).get("Code", ""))
            return ArchiveWrite.EXISTS if code in _PRECONDITION_CODES else ArchiveWrite.FAILED
        return ArchiveWrite.CREATED

    def stored_checksum(self, key: str, *, expected_bucket_owner: str) -> str | None:
        """Return the stored SHA-256 checksum of ``key``: ``""`` when it has none, ``None`` when it cannot be read."""
        from botocore.exceptions import ClientError

        try:
            existing = self._client.head_object(
                Bucket=self.bucket, Key=key, ChecksumMode="ENABLED", **self._owner(expected_bucket_owner)
            )
        except ClientError:
            return None
        return str(existing.get("ChecksumSHA256") or "")
