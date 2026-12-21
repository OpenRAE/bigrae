"""Shared synthetic fixtures and helpers for RGW ObjectStorage tests."""

from __future__ import annotations

from pathlib import Path

from botocore.exceptions import ClientError

from shared.contracts.cloud.onprem.storage import (
    ALL_RGW_OPERATIONS,
    RGWScopeBinding,
    RGWStorageConfig,
)


def make_scope(
    bucket: str = "bucket-a",
    operations: frozenset[str] = ALL_RGW_OPERATIONS,
    key_prefixes: tuple[str, ...] = ("allowed/", "upload/", "download/"),
    exact_keys: tuple[str, ...] = (
        "src",
        "dst",
        "obj",
        "obj-missing",
        "obj-denied",
        "obj-timeout",
        "obj-empty",
        "obj-sensitive-key-name",
    ),
) -> RGWScopeBinding:
    """Return a default scoped binding covering synthetic test keys and prefixes."""
    return RGWScopeBinding(bucket=bucket, operations=operations, key_prefixes=key_prefixes, exact_keys=exact_keys)


def make_config(tmp_path: Path, **overrides: object) -> RGWStorageConfig:
    """Return a validated RGWStorageConfig backed by a temporary synthetic CA file."""
    ca = tmp_path / "ca.pem"
    if not ca.exists():
        ca.write_text("synthetic-ca", encoding="utf-8")
    defaults: dict[str, object] = {
        "internal_endpoint": "https://rgw.internal.svc:8443",
        "signing_endpoint": "https://objects.example.invalid",
        "ca_bundle_path": str(ca),
        "region": "us-east-1",
        "access_key_id": "synthetic-access-key-value",
        "secret_access_key": "synthetic-secret-key-value",
        "scopes": (make_scope(),),
        "max_copy_bytes": 1024,
    }
    defaults.update(overrides)
    return RGWStorageConfig(**defaults)  # type: ignore[arg-type]


def make_client_error(
    code: str,
    *,
    status: int = 400,
    message: str = "secret-provider-detail",
    op: str = "Op",
    retry_attempts: int = 0,
) -> ClientError:
    """Build a synthetic botocore ClientError with optional retry metadata."""
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status, "RetryAttempts": retry_attempts},
        },
        op,
    )


class FailingStream:
    """Fake botocore StreamingBody that yields one chunk and raises on the next read."""

    def __init__(self, first_chunk: bytes, exc: Exception) -> None:
        self._first_chunk = first_chunk
        self._exc = exc
        self._calls = 0
        self.closed = False

    def read(self, _amt: int = -1) -> bytes:
        self._calls += 1
        if self._calls == 1 and self._first_chunk:
            return self._first_chunk
        raise self._exc

    def close(self) -> None:
        self.closed = True
