"""Behavior tests for bounded RGW downloads, atomic creation, and overwrite races."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import IncompleteReadError, ReadTimeoutError

from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError
from shared.contracts.cloud.onprem.storage import RGWObjectStorage
from tests.shared.cloud._rgw_helpers import FailingStream, make_client_error, make_config


class TestDownloadObject:
    def test_verifies_identity_before_writing_to_sink(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        stream.read.side_effect = [b"secret", b""]
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v2", "ContentLength": 6}
        sink = BytesIO()
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_translates_mid_stream_incomplete_read_and_cleans_file(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = FailingStream(b"first-chunk", IncompleteReadError(actual_bytes=11, expected_bytes=100))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 100}
        dest = tmp_path / "partial.bin"
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_handles_short_writes_and_rejects_zero_progress(self, tmp_path: Path) -> None:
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

        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"hello-world"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 11,
        }
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_leaves_caller_sink_open_and_returns_identity(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"hello"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 5,
        }
        sink = BytesIO()
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_preserves_existing_file_on_stream_failure(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = FailingStream(b"partial", IncompleteReadError(actual_bytes=7, expected_bytes=100))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 100}
        dest = tmp_path / "existing.bin"
        dest.write_bytes(b"original-content")
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_removes_partial_file_on_oversize_stream(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"x" * 2048),
            "ETag": '"e1"',
            "VersionId": "v1",
        }
        dest = tmp_path / "out.bin"
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="max_bytes"):
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=64,
                expected_identity={"content_length": 32, "etag": "e1", "version_id": "v1"},
            )

        assert not dest.exists()

    def test_rejects_response_length_mismatch_against_identity(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = FailingStream(b"hello", ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443"))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 5}
        dest = tmp_path / "mismatch.bin"
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_rejects_truncated_body(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.get_object.return_value = {
            "Body": BytesIO(b"short"),
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 100,
        }
        dest = tmp_path / "trunc.bin"
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="truncated"):
            adapter.download_object(
                "bucket-a",
                "obj",
                str(dest),
                max_bytes=1024,
                expected_identity={"content_length": 100, "etag": "e1", "version_id": "v1"},
            )

        assert not dest.exists()

    def test_resolves_identity_when_omitted(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.return_value = {"ContentLength": 4, "ETag": '"e9"', "VersionId": "v9"}
        client.get_object.return_value = {
            "Body": BytesIO(b"data"),
            "ETag": '"e9"',
            "VersionId": "v9",
            "ContentLength": 4,
        }
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)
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
        adapter = RGWObjectStorage(make_config(tmp_path), client=retrying_client, no_retry_client=no_retry_client)

        adapter.upload_new_object("bucket-a", "dst", str(src))
        retrying_client.put_object.assert_not_called()
        assert no_retry_client.put_object.call_args.kwargs["IfNoneMatch"] == "*"

    def test_upload_new_object_classifies_post_retry_412_as_ambiguous(self, tmp_path: Path) -> None:
        src = tmp_path / "src.bin"
        src.write_bytes(b"payload")
        no_retry_client = MagicMock()
        adapter = RGWObjectStorage(make_config(tmp_path), no_retry_client=no_retry_client)

        no_retry_client.put_object.side_effect = make_client_error("PreconditionFailed", status=412, op="PutObject")
        with pytest.raises(ObjectPreconditionError):
            adapter.upload_new_object("bucket-a", "dst", str(src))

        no_retry_client.put_object.side_effect = make_client_error(
            "PreconditionFailed", status=412, op="PutObject", retry_attempts=1
        )
        with pytest.raises(CloudStorageError, match="ambiguous_precondition") as exc_retry_412:
            adapter.upload_new_object("bucket-a", "dst", str(src))
        assert not isinstance(exc_retry_412.value, ObjectPreconditionError)

        no_retry_client.put_object.side_effect = make_client_error(
            "ConditionalRequestConflict", status=409, op="PutObject"
        )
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
            make_config(tmp_path, temp_dir=str(temp_dir)),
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
        adapter = RGWObjectStorage(make_config(tmp_path, max_copy_bytes=10), client=client)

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
        client.get_object.side_effect = make_client_error(
            "PreconditionFailed", status=412, op="GetObject", retry_attempts=2
        )
        adapter = RGWObjectStorage(
            make_config(tmp_path, temp_dir=str(temp_dir)),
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
        adapter = RGWObjectStorage(make_config(tmp_path), no_retry_client=no_retry_client)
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
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)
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
        no_retry_client.put_object.side_effect = make_client_error("PreconditionFailed", status=412, op="PutObject")
        adapter = RGWObjectStorage(
            make_config(tmp_path, temp_dir=str(temp_dir)),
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
