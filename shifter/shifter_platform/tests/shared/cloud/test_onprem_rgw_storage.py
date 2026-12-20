"""Behavior tests for the dedicated Ceph RGW ObjectStorage adapter."""

from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from botocore.exceptions import BotoCoreError, ClientError, IncompleteReadError, ReadTimeoutError
from botocore.stub import Stubber

from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError
from shared.contracts.cloud.onprem.storage import (
    ALL_RGW_OPERATIONS,
    RGWObjectStorage,
    RGWScopeBinding,
    RGWStorageConfig,
)
from shared.contracts.cloud.types import ObjectStorage


def _scope(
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
    return RGWScopeBinding(bucket=bucket, operations=operations, key_prefixes=key_prefixes, exact_keys=exact_keys)


def _config(tmp_path: Path, **overrides: object) -> RGWStorageConfig:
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
        "scopes": (_scope(),),
        "max_copy_bytes": 1024,
    }
    defaults.update(overrides)
    return RGWStorageConfig(**defaults)  # type: ignore[arg-type]


def _client_error(
    code: str,
    *,
    status: int = 400,
    message: str = "secret-provider-detail",
    op: str = "Op",
    retry_attempts: int = 0,
) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status, "RetryAttempts": retry_attempts},
        },
        op,
    )


class TestConfigAndClientConstruction:
    def test_satisfies_object_storage_protocol(self, tmp_path: Path) -> None:
        adapter = RGWObjectStorage(_config(tmp_path))
        assert isinstance(adapter, ObjectStorage)

    def test_repr_redacts_credentials(self, tmp_path: Path) -> None:
        cfg = _config(
            tmp_path,
            signing_access_key_id="synthetic-sign-key",
            signing_secret_access_key="synthetic-sign-secret",
        )
        rendered = repr(cfg)
        assert "synthetic-access-key-value" not in rendered
        assert "synthetic-secret-key-value" not in rendered
        assert "synthetic-sign-key" not in rendered
        assert "synthetic-sign-secret" not in rendered

    @pytest.mark.parametrize(
        "override",
        [
            {"internal_endpoint": "http://rgw.internal.svc:80"},
            {"internal_endpoint": "https://user:pass@rgw.internal.svc:8443"},
            {"internal_endpoint": "https://rgw.internal.svc:8443?foo=bar"},
            {"internal_endpoint": "https://rgw.internal.svc:8443#frag"},
            {"signing_endpoint": "http://objects.example.invalid"},
            {"signing_endpoint": "https://user:pass@objects.example.invalid"},
            {"region": " "},
            {"access_key_id": ""},
            {"secret_access_key": ""},
            {"signing_access_key_id": "only-key"},
            {"signing_secret_access_key": "only-secret"},
            {"signing_access_key_id": "", "signing_secret_access_key": ""},
            {"scopes": ()},
            {"max_copy_bytes": 0},
            {"connect_timeout_seconds": 0},
            {"read_timeout_seconds": -1},
            {"max_attempts": 0},
        ],
    )
    def test_rejects_invalid_config(self, tmp_path: Path, override: dict[str, object]) -> None:
        with pytest.raises((ValueError, CloudStorageError)):
            _config(tmp_path, **override)

    def test_rejects_missing_ca_bundle_file(self, tmp_path: Path) -> None:
        with pytest.raises(CloudStorageError):
            _config(tmp_path, ca_bundle_path=str(tmp_path / "missing.pem"))

    def test_builds_isolated_internal_no_retry_and_signing_clients(self, tmp_path: Path) -> None:
        cfg = _config(
            tmp_path,
            signing_access_key_id="sign-ak",
            signing_secret_access_key="sign-sk",
        )
        adapter = RGWObjectStorage(cfg)
        with patch("boto3.client", side_effect=[MagicMock(), MagicMock(), MagicMock()]) as mock_client:
            adapter._get_internal_client()
            adapter._get_no_retry_client()
            adapter._get_signing_client()

        assert mock_client.call_count == 3
        internal_kwargs = mock_client.call_args_list[0].kwargs
        no_retry_kwargs = mock_client.call_args_list[1].kwargs
        signing_kwargs = mock_client.call_args_list[2].kwargs

        assert internal_kwargs["endpoint_url"] == "https://rgw.internal.svc:8443"
        assert internal_kwargs["config"].retries["total_max_attempts"] == cfg.max_attempts
        assert no_retry_kwargs["endpoint_url"] == "https://rgw.internal.svc:8443"
        assert no_retry_kwargs["config"].retries["total_max_attempts"] == 1
        assert signing_kwargs["endpoint_url"] == "https://objects.example.invalid"
        assert signing_kwargs["aws_access_key_id"] == "sign-ak"
        assert signing_kwargs["aws_secret_access_key"] == "sign-sk"
        assert signing_kwargs["config"].retries["total_max_attempts"] == 1
        for kwargs in (internal_kwargs, no_retry_kwargs, signing_kwargs):
            assert kwargs["verify"] == cfg.ca_bundle_path
            assert kwargs["region_name"] == "us-east-1"
            botocore_cfg = kwargs["config"]
            assert botocore_cfg.s3 == {"addressing_style": "path"}
            assert botocore_cfg.signature_version == "s3v4"
            assert botocore_cfg.proxies == {}
            assert botocore_cfg.connect_timeout == cfg.connect_timeout_seconds
            assert botocore_cfg.read_timeout == cfg.read_timeout_seconds


class TestExactScopeBindings:
    def test_no_retry_client_normalizes_to_single_botocore_attempt(self, tmp_path: Path) -> None:
        adapter = RGWObjectStorage(_config(tmp_path, max_attempts=3))
        client = adapter._get_no_retry_client()
        assert client.meta.config.retries["total_max_attempts"] == 1

    def test_rejects_disallowed_bucket_operation_and_prefix_before_io(self, tmp_path: Path) -> None:
        scope = RGWScopeBinding(
            bucket="bucket-a",
            operations=frozenset({"head_object", "copy_object"}),
            key_prefixes=("tenant-1/",),
            exact_keys=("agents/x/staging",),
        )
        client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path, scopes=(scope,)), client=client, signing_client=client)

        with pytest.raises(CloudStorageError, match="not permitted"):
            adapter.head_object("other-bucket", "tenant-1/obj")
        with pytest.raises(CloudStorageError, match="not permitted"):
            adapter.head_object("bucket-a", "tenant-2/obj")
        with pytest.raises(CloudStorageError, match="not permitted"):
            adapter.head_object("bucket-a", "tenant-10/obj")
        with pytest.raises(CloudStorageError, match="not permitted"):
            adapter.head_object("bucket-a", "agents/x/staging-old")
        with pytest.raises(CloudStorageError, match="not permitted"):
            adapter.delete_object("bucket-a", "tenant-1/obj")
        with pytest.raises(CloudStorageError, match="not permitted"):
            adapter.copy_object("bucket-a", "tenant-1/src", "tenant-2/dst")
        with pytest.raises(CloudStorageError, match="not permitted"):
            adapter.generate_presigned_download_url("bucket-a", "tenant-1/obj", 60)

        client.head_object.assert_not_called()
        client.delete_object.assert_not_called()
        client.copy_object.assert_not_called()
        client.generate_presigned_url.assert_not_called()

    def test_rejects_prefix_without_trailing_slash(self) -> None:
        with pytest.raises(ValueError, match="'/'"):
            RGWScopeBinding(bucket="bucket-a", operations=frozenset({"head_object"}), key_prefixes=("tenant-1",))

    def test_rejects_bare_string_collections_on_scope_binding(self) -> None:
        with pytest.raises(ValueError, match="tuples"):
            RGWScopeBinding(
                bucket="bucket-a",
                operations=frozenset({"head_object"}),
                exact_keys="agents/x/staging",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="tuples"):
            RGWScopeBinding(
                bucket="bucket-a",
                operations=frozenset({"head_object"}),
                key_prefixes="tenant-1/",  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize("bad_key", ["", "/abs", "a/../b", "a\\b", "bad\x00key"])
    def test_rejects_unsafe_key_and_prefix_shapes(self, tmp_path: Path, bad_key: str) -> None:
        with pytest.raises(CloudStorageError, match="invalid"):
            RGWScopeBinding(bucket="bucket-a", operations=frozenset({"head_object"}), exact_keys=(bad_key,))
        adapter = RGWObjectStorage(_config(tmp_path), client=MagicMock())
        with pytest.raises(CloudStorageError, match="invalid"):
            adapter.head_object("bucket-a", bad_key)


class TestHeadAndObjectExists:
    def test_head_object_returns_normalized_identity(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.return_value = {"ContentLength": 12, "ETag": '"abc123"', "VersionId": "ver-1"}
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        assert adapter.head_object("bucket-a", "obj") == {
            "content_length": 12,
            "etag": "abc123",
            "version_id": "ver-1",
        }

    @pytest.mark.parametrize("version_id", [None, "", "null", "0"])
    def test_head_object_rejects_missing_or_sentinel_version(self, tmp_path: Path, version_id: str | None) -> None:
        client = MagicMock()
        resp: dict[str, object] = {"ContentLength": 12, "ETag": '"abc123"'}
        if version_id is not None:
            resp["VersionId"] = version_id
        client.head_object.return_value = resp
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="version"):
            adapter.head_object("bucket-a", "obj")

    def test_object_exists_false_only_on_definite_not_found(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.side_effect = _client_error("NoSuchKey", status=404, op="HeadObject")
        adapter = RGWObjectStorage(_config(tmp_path), client=client)
        assert adapter.object_exists("bucket-a", "obj-missing") is False

        client.head_object.side_effect = _client_error("AccessDenied", status=403, op="HeadObject")
        with pytest.raises(CloudStorageError, match="access denied"):
            adapter.object_exists("bucket-a", "obj-denied")

        client.head_object.side_effect = ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443")
        with pytest.raises(CloudStorageError):
            adapter.object_exists("bucket-a", "obj-timeout")


class _FailingStream:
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


class TestBoundedVersionBoundReads:
    def test_read_object_header_binds_version_and_etag_and_caps_ignored_range(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        stream.read.side_effect = [b"abcdef0123456789", b""]
        client.get_object.return_value = {
            "Body": stream,
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 16,
        }
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        data = adapter.read_object_header(
            "bucket-a",
            "obj",
            max_bytes=6,
            expected_identity={"content_length": 16, "etag": "e1", "version_id": "v1"},
        )

        assert data == b"abcdef"
        kwargs = client.get_object.call_args.kwargs
        assert kwargs["VersionId"] == "v1"
        assert kwargs["IfMatch"] == "e1"
        assert kwargs["Range"] == "bytes=0-5"
        stream.close.assert_called_once()

    def test_read_object_header_loops_until_prefix_satisfied_and_rejects_short(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        stream.read.side_effect = [b"ab", b"cdef", b""]
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 6}
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        assert (
            adapter.read_object_header(
                "bucket-a",
                "obj",
                max_bytes=6,
                expected_identity={"content_length": 16, "etag": "e1", "version_id": "v1"},
            )
            == b"abcdef"
        )

        short_stream = MagicMock()
        short_stream.read.side_effect = [b"ab", b""]
        client.get_object.return_value = {"Body": short_stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 2}
        with pytest.raises(CloudStorageError, match="header length"):
            adapter.read_object_header(
                "bucket-a",
                "obj",
                max_bytes=6,
                expected_identity={"content_length": 16, "etag": "e1", "version_id": "v1"},
            )
        short_stream.close.assert_called_once()

    def test_read_object_header_rejects_missing_length_and_bad_content_range(self, tmp_path: Path) -> None:
        client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="content_length"):
            adapter.read_object_header(
                "bucket-a", "obj", max_bytes=6, expected_identity={"etag": "e1", "version_id": "v1"}
            )

        stream = MagicMock()
        stream.read.side_effect = [b"abc", b""]
        client.get_object.return_value = {
            "Body": stream,
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentRange": "bytes 0-5/99",
        }
        with pytest.raises(CloudStorageError, match="ContentRange"):
            adapter.read_object_header(
                "bucket-a",
                "obj",
                max_bytes=6,
                expected_identity={"content_length": 16, "etag": "e1", "version_id": "v1"},
            )
        stream.close.assert_called_once()

    def test_read_object_header_zero_length_verifies_identity_without_range_get(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.return_value = {
            "ContentLength": 0,
            "ETag": '"d41d8cd98f00b204e9800998ecf8427e"',
            "VersionId": "v0",
        }
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        result = adapter.read_object_header(
            "bucket-a",
            "obj-empty",
            max_bytes=64,
            expected_identity={"content_length": 0, "etag": "d41d8cd98f00b204e9800998ecf8427e", "version_id": "v0"},
        )

        assert result == b""
        client.get_object.assert_not_called()
        client.head_object.assert_called_once_with(Bucket="bucket-a", Key="obj-empty", VersionId="v0")

        client.head_object.return_value = {
            "ContentLength": 5,
            "ETag": '"d41d8cd98f00b204e9800998ecf8427e"',
            "VersionId": "v0",
        }
        with pytest.raises(CloudStorageError, match="length"):
            adapter.read_object_header(
                "bucket-a",
                "obj-empty",
                max_bytes=64,
                expected_identity={"content_length": 0, "etag": "d41d8cd98f00b204e9800998ecf8427e", "version_id": "v0"},
            )

    def test_read_object_header_translates_mid_stream_sdk_error_and_closes(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = _FailingStream(b"", ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443"))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1"}
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError) as exc:
            adapter.read_object_header(
                "bucket-a",
                "obj",
                max_bytes=8,
                expected_identity={"content_length": 8, "etag": "e1", "version_id": "v1"},
            )
        assert exc.value.__cause__ is None
        assert stream.closed

    def test_read_object_header_rejects_identity_mismatch_and_closes_stream(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        client.get_object.return_value = {"Body": stream, "ETag": '"other"', "VersionId": "v1"}
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(ObjectPreconditionError):
            adapter.read_object_header(
                "bucket-a",
                "obj",
                max_bytes=8,
                expected_identity={"content_length": 8, "etag": "e1", "version_id": "v1"},
            )
        stream.close.assert_called_once()

    def test_download_object_verifies_identity_before_writing_to_sink(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        stream.read.side_effect = [b"secret", b""]
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v2", "ContentLength": 6}
        sink = BytesIO()
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(ObjectPreconditionError):
            adapter.download_object(
                "bucket-a",
                "obj",
                sink,
                max_bytes=64,
                expected_identity={"content_length": 6, "etag": "e1", "version_id": "v1"},
            )

        assert sink.getvalue() == b""
        assert not sink.closed
        stream.close.assert_called_once()

    def test_download_object_translates_mid_stream_incomplete_read_and_cleans_file(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = _FailingStream(b"first-chunk", IncompleteReadError(actual_bytes=11, expected_bytes=100))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 100}
        dest = tmp_path / "partial.bin"
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError) as exc:
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=1024,
                expected_identity={"content_length": 100, "etag": "e1", "version_id": "v1"},
            )
        assert exc.value.__cause__ is None
        assert stream.closed
        assert not dest.exists()

    def test_download_object_handles_short_writes_and_rejects_zero_progress(self, tmp_path: Path) -> None:
        class _ShortWriteSink:
            def __init__(self, max_per_write: int) -> None:
                self.max_per_write = max_per_write
                self.buf = bytearray()
                self.closed = False

            def write(self, data: bytes | memoryview) -> int:
                view = memoryview(data)
                take = min(self.max_per_write, len(view))
                self.buf.extend(view[:take])
                return take

        stream = _FailingStream(b"", ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443"))
        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"hello-world"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 11,
        }
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        partial_sink = _ShortWriteSink(max_per_write=3)
        identity = adapter.download_object(
            "bucket-a",
            "obj",
            partial_sink,  # type: ignore[arg-type]
            max_bytes=64,
            expected_identity={"content_length": 11, "etag": "e1", "version_id": "v1"},
        )
        assert bytes(partial_sink.buf) == b"hello-world"
        assert not partial_sink.closed
        assert identity == {"content_length": 11, "etag": "e1", "version_id": "v1"}

        stalled_sink = _ShortWriteSink(max_per_write=0)
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 5}
        client.get_object.return_value = {
            "Body": BytesIO(b"hello"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 5,
        }
        with pytest.raises(CloudStorageError, match="no write progress"):
            adapter.download_object(
                "bucket-a",
                "obj",
                stalled_sink,  # type: ignore[arg-type]
                max_bytes=64,
                expected_identity={"content_length": 5, "etag": "e1", "version_id": "v1"},
            )
        assert not stalled_sink.closed

    def test_download_object_leaves_caller_sink_open_and_returns_identity(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"hello"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 5,
        }
        sink = BytesIO()
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        identity = adapter.download_object(
            "bucket-a",
            "obj",
            sink,
            max_bytes=10,
            expected_identity={"content_length": 5, "etag": "e1", "version_id": "v1"},
        )

        assert sink.getvalue() == b"hello"
        assert not sink.closed
        assert identity == {"content_length": 5, "etag": "e1", "version_id": "v1"}

    def test_download_object_preserves_existing_file_on_stream_failure(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = _FailingStream(b"partial", IncompleteReadError(actual_bytes=7, expected_bytes=100))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 100}
        dest = tmp_path / "existing.bin"
        dest.write_bytes(b"original-content")
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError):
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=1024,
                expected_identity={"content_length": 100, "etag": "e1", "version_id": "v1"},
            )
        assert dest.read_bytes() == b"original-content"
        assert stream.closed

    def test_download_object_removes_partial_file_on_oversize_stream(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"x" * 2048),
            "ETag": '"e1"',
            "VersionId": "v1",
        }
        dest = tmp_path / "out.bin"
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="max_bytes"):
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=64,
                expected_identity={"content_length": 32, "etag": "e1", "version_id": "v1"},
            )

        assert not dest.exists()

    def test_download_object_rejects_response_length_mismatch_against_identity(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = _FailingStream(b"hello", ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443"))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 5}
        dest = tmp_path / "mismatch.bin"
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="length does not match"):
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=1024,
                expected_identity={"content_length": 100, "etag": "e1", "version_id": "v1"},
            )
        assert stream.closed
        assert not dest.exists()

    def test_download_object_rejects_truncated_body(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"short"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 100,
        }
        dest = tmp_path / "trunc.bin"
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="truncated"):
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=1024,
                expected_identity={"content_length": 100, "etag": "e1", "version_id": "v1"},
            )

        assert not dest.exists()

    def test_download_object_resolves_identity_when_omitted(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.return_value = {"ContentLength": 4, "ETag": '"e9"', "VersionId": "v9"}
        client.get_object.return_value = {
            "Body": BytesIO(b"data"),
            "ETag": '"e9"',
            "VersionId": "v9",
            "ContentLength": 4,
        }
        adapter = RGWObjectStorage(_config(tmp_path), client=client)
        dest = tmp_path / "data.bin"

        identity = adapter.download_object("bucket-a", "obj", str(dest), max_bytes=100)

        assert identity == {"content_length": 4, "etag": "e9", "version_id": "v9"}
        assert client.get_object.call_args.kwargs["VersionId"] == "v9"
        assert client.get_object.call_args.kwargs["IfMatch"] == "e9"


class TestAtomicCreationAndOverwriteRaces:
    def test_upload_new_object_uses_no_retry_client_with_if_none_match_star(self, tmp_path: Path) -> None:
        src = tmp_path / "src.bin"
        src.write_bytes(b"payload")
        retrying_client = MagicMock()
        no_retry_client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path), client=retrying_client, no_retry_client=no_retry_client)

        adapter.upload_new_object("bucket-a", "dst", str(src))
        retrying_client.put_object.assert_not_called()
        assert no_retry_client.put_object.call_args.kwargs["IfNoneMatch"] == "*"

    def test_upload_new_object_classifies_post_retry_412_as_ambiguous(self, tmp_path: Path) -> None:
        src = tmp_path / "src.bin"
        src.write_bytes(b"payload")
        no_retry_client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path), no_retry_client=no_retry_client)

        no_retry_client.put_object.side_effect = _client_error("PreconditionFailed", status=412, op="PutObject")
        with pytest.raises(ObjectPreconditionError):
            adapter.upload_new_object("bucket-a", "dst", str(src))

        no_retry_client.put_object.side_effect = _client_error(
            "PreconditionFailed", status=412, op="PutObject", retry_attempts=1
        )
        with pytest.raises(CloudStorageError, match="ambiguous_precondition") as exc_retry_412:
            adapter.upload_new_object("bucket-a", "dst", str(src))
        assert not isinstance(exc_retry_412.value, ObjectPreconditionError)

        no_retry_client.put_object.side_effect = _client_error("ConditionalRequestConflict", status=409, op="PutObject")
        with pytest.raises(CloudStorageError) as exc_409:
            adapter.upload_new_object("bucket-a", "dst", str(src))
        assert not isinstance(exc_409.value, ObjectPreconditionError)

        no_retry_client.put_object.side_effect = ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443")
        with pytest.raises(CloudStorageError) as exc_timeout:
            adapter.upload_new_object("bucket-a", "dst", str(src))
        assert not isinstance(exc_timeout.value, ObjectPreconditionError)

    def test_copy_object_conditional_uses_version_bound_download_and_non_retrying_put(self, tmp_path: Path) -> None:
        temp_dir = tmp_path / "staging"
        temp_dir.mkdir()
        client = MagicMock()
        no_retry_client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"verified-bytes"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 14,
        }
        uploaded: dict[str, object] = {}

        def _put_object(**kwargs: object) -> dict[str, object]:
            uploaded["if_none_match"] = kwargs.get("IfNoneMatch")
            uploaded["body"] = kwargs["Body"].read()  # type: ignore[attr-defined]
            return {}

        no_retry_client.put_object.side_effect = _put_object
        adapter = RGWObjectStorage(
            _config(tmp_path, temp_dir=str(temp_dir)),
            client=client,
            no_retry_client=no_retry_client,
        )

        adapter.copy_object_conditional(
            "bucket-a",
            "src",
            "dst",
            expected_identity={"content_length": 14, "etag": "e1", "version_id": "v1"},
        )

        client.copy_object.assert_not_called()
        client.put_object.assert_not_called()
        assert client.get_object.call_args.kwargs["VersionId"] == "v1"
        assert client.get_object.call_args.kwargs["IfMatch"] == "e1"
        assert uploaded == {"if_none_match": "*", "body": b"verified-bytes"}
        assert list(temp_dir.iterdir()) == []

    def test_copy_object_conditional_rejects_oversize_before_download(self, tmp_path: Path) -> None:
        client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path, max_copy_bytes=10), client=client)

        with pytest.raises(CloudStorageError, match="max_copy_bytes"):
            adapter.copy_object_conditional(
                "bucket-a",
                "src",
                "dst",
                expected_identity={"content_length": 11, "etag": "e1", "version_id": "v1"},
            )
        client.get_object.assert_not_called()
        client.put_object.assert_not_called()

    def test_copy_object_conditional_retried_source_412_stays_precondition_error(self, tmp_path: Path) -> None:
        temp_dir = tmp_path / "staging"
        temp_dir.mkdir()
        client = MagicMock()
        no_retry_client = MagicMock()
        client.get_object.side_effect = _client_error(
            "PreconditionFailed", status=412, op="GetObject", retry_attempts=2
        )
        adapter = RGWObjectStorage(
            _config(tmp_path, temp_dir=str(temp_dir)),
            client=client,
            no_retry_client=no_retry_client,
        )

        with pytest.raises(ObjectPreconditionError):
            adapter.copy_object_conditional(
                "bucket-a",
                "src",
                "dst",
                expected_identity={"content_length": 5, "etag": "e1", "version_id": "v1"},
            )
        no_retry_client.put_object.assert_not_called()
        assert list(temp_dir.iterdir()) == []

    def test_local_io_errors_translate_to_cloud_storage_error_and_preserve_dest(self, tmp_path: Path) -> None:
        no_retry_client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path), no_retry_client=no_retry_client)
        with pytest.raises(CloudStorageError, match="local_io_error") as exc:
            adapter.upload_new_object("bucket-a", "dst", str(tmp_path / "does-not-exist.bin"))
        assert exc.value.__cause__ is None

        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"new-bytes"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 9,
        }
        dest = tmp_path / "existing.bin"
        dest.write_bytes(b"keep-me")
        adapter = RGWObjectStorage(_config(tmp_path), client=client)
        with (
            patch("os.replace", side_effect=OSError("disk full")),
            pytest.raises(CloudStorageError, match="local_io_error") as dl_exc,
        ):
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=64,
                expected_identity={"content_length": 9, "etag": "e1", "version_id": "v1"},
            )
        assert dl_exc.value.__cause__ is None
        assert dest.read_bytes() == b"keep-me"
        assert list(tmp_path.glob(".rgw-dl-*")) == []

    def test_copy_object_conditional_cleans_temp_file_on_destination_race(self, tmp_path: Path) -> None:
        temp_dir = tmp_path / "staging"
        temp_dir.mkdir()
        client = MagicMock()
        no_retry_client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"bytes"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 5,
        }
        no_retry_client.put_object.side_effect = _client_error("PreconditionFailed", status=412, op="PutObject")
        adapter = RGWObjectStorage(
            _config(tmp_path, temp_dir=str(temp_dir)),
            client=client,
            no_retry_client=no_retry_client,
        )

        with pytest.raises(ObjectPreconditionError):
            adapter.copy_object_conditional(
                "bucket-a",
                "src",
                "dst",
                expected_identity={"content_length": 5, "etag": "e1", "version_id": "v1"},
            )
        assert list(temp_dir.iterdir()) == []


class TestSignedUrls:
    def test_presigned_urls_use_signing_endpoint_and_exact_params(self, tmp_path: Path) -> None:
        cfg = _config(tmp_path)
        real_signing_client = boto3.Session(
            region_name=cfg.region,
            aws_access_key_id=cfg.access_key_id,
            aws_secret_access_key=cfg.secret_access_key,
        ).client(
            "s3",
            endpoint_url=cfg.signing_endpoint,
            config=boto3.session.Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
        )
        internal_client = MagicMock()
        stubber = Stubber(real_signing_client)
        adapter = RGWObjectStorage(cfg, client=internal_client, signing_client=real_signing_client)

        with stubber:
            put_url = adapter.generate_presigned_upload_url(
                "bucket-a", "upload/obj", "application/octet-stream", 300, content_length=42
            )
            get_url = adapter.generate_presigned_download_url(
                "bucket-a",
                "download/obj",
                300,
                object_version="ver-opaque-1",
                download_filename="installer.bin",
            )

        parsed_put = urlparse(put_url)
        parsed_get = urlparse(get_url)
        assert parsed_put.scheme == "https"
        assert parsed_put.netloc == "objects.example.invalid"
        assert parsed_put.path == "/bucket-a/upload/obj"
        put_query = parse_qs(parsed_put.query)
        signed_headers = put_query["X-Amz-SignedHeaders"][0].split(";")
        assert "content-type" in signed_headers
        assert "content-length" in signed_headers
        assert parsed_get.netloc == "objects.example.invalid"
        assert parsed_get.path == "/bucket-a/download/obj"
        get_query = parse_qs(parsed_get.query)
        assert get_query["versionId"] == ["ver-opaque-1"]
        assert "installer.bin" in get_query["response-content-disposition"][0]
        internal_client.generate_presigned_url.assert_not_called()

    def test_presigned_upload_rejects_content_length_over_max_copy_bytes(self, tmp_path: Path) -> None:
        signing_client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path, max_copy_bytes=100), signing_client=signing_client)
        with pytest.raises(CloudStorageError, match="max_copy_bytes"):
            adapter.generate_presigned_upload_url(
                "bucket-a", "upload/obj", "application/octet-stream", 60, content_length=101
            )
        signing_client.generate_presigned_url.assert_not_called()

    def test_presigned_download_resolves_version_when_omitted(self, tmp_path: Path) -> None:
        cfg = _config(tmp_path)
        internal_client = MagicMock()
        internal_client.head_object.return_value = {"ContentLength": 4, "ETag": '"e1"', "VersionId": "resolved-v7"}
        signing_client = MagicMock()
        signing_client.generate_presigned_url.return_value = "https://objects.example.invalid/signed"
        adapter = RGWObjectStorage(cfg, client=internal_client, signing_client=signing_client)

        adapter.generate_presigned_download_url("bucket-a", "download/obj", 60)
        assert signing_client.generate_presigned_url.call_args.kwargs["Params"]["VersionId"] == "resolved-v7"

    def test_presigned_download_refuses_when_resolved_version_missing(self, tmp_path: Path) -> None:
        internal_client = MagicMock()
        internal_client.head_object.return_value = {"ContentLength": 4, "ETag": '"e1"'}
        signing_client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path), client=internal_client, signing_client=signing_client)

        with pytest.raises(CloudStorageError, match="version"):
            adapter.generate_presigned_download_url("bucket-a", "download/obj", 60)
        signing_client.generate_presigned_url.assert_not_called()

    def test_presigned_download_rejects_sentinel_version_and_invalid_expiry(self, tmp_path: Path) -> None:
        adapter = RGWObjectStorage(_config(tmp_path), signing_client=MagicMock())
        with pytest.raises(CloudStorageError, match="version"):
            adapter.generate_presigned_download_url("bucket-a", "download/obj", 60, object_version="null")
        with pytest.raises(ValueError, match="expires_in"):
            adapter.generate_presigned_download_url("bucket-a", "download/obj", 0)
        with pytest.raises(ValueError, match="expires_in"):
            adapter.generate_presigned_upload_url("bucket-a", "upload/obj", "application/octet-stream", 604801)


class TestErrorClassificationAndRedaction:
    def test_distinguishes_quota_exceeded_from_access_denied(self, tmp_path: Path) -> None:
        client = MagicMock()
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        client.upload_fileobj.side_effect = _client_error("QuotaExceeded", status=403, op="PutObject")
        with pytest.raises(CloudStorageError, match="quota exceeded"):
            adapter.upload_file(BytesIO(b"x"), "bucket-a", "obj")

        client.upload_fileobj.side_effect = _client_error(
            "AccessDenied", status=403, message="Bucket quota exceeded", op="PutObject"
        )
        with pytest.raises(CloudStorageError, match="quota exceeded"):
            adapter.upload_file(BytesIO(b"x"), "bucket-a", "obj")

        client.upload_fileobj.side_effect = _client_error(
            "AccessDenied", status=403, message="sensitive-policy-reason", op="PutObject"
        )
        with pytest.raises(CloudStorageError, match="access denied") as exc:
            adapter.upload_file(BytesIO(b"x"), "bucket-a", "obj")
        assert "sensitive-policy-reason" not in str(exc.value)
        assert exc.value.__cause__ is None

    def test_suppresses_exception_chain_and_secrets_in_logs_and_errors(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = MagicMock()
        client.put_object_tagging.side_effect = BotoCoreError()
        adapter = RGWObjectStorage(_config(tmp_path), client=client)

        with (
            caplog.at_level(logging.DEBUG, logger="shared.contracts.cloud.onprem.storage"),
            pytest.raises(CloudStorageError) as exc,
        ):
            adapter.tag_object("bucket-a", "obj-sensitive-key-name", {"token": "super-secret-tag"})

        assert exc.value.__cause__ is None
        joined = " ".join(record.getMessage() for record in caplog.records)
        assert "obj-sensitive-key-name" not in joined
        assert "super-secret-tag" not in joined
        assert "synthetic-secret-key-value" not in joined
        assert "synthetic-access-key-value" not in joined
