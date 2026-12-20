"""Behavior tests for RGW config, scopes, metadata, header reads, signing, and redaction."""

from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from botocore.exceptions import BotoCoreError, ReadTimeoutError
from botocore.stub import Stubber

from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError
from shared.contracts.cloud.onprem.storage import RGWObjectStorage, RGWScopeBinding
from shared.contracts.cloud.types import ObjectStorage
from tests.shared.cloud._rgw_helpers import FailingStream, make_client_error, make_config


class TestConfigAndClientConstruction:
    def test_satisfies_object_storage_protocol(self, tmp_path: Path) -> None:
        adapter = RGWObjectStorage(make_config(tmp_path))
        assert isinstance(adapter, ObjectStorage)

    def test_repr_redacts_credentials(self, tmp_path: Path) -> None:
        cfg = make_config(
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
            make_config(tmp_path, **override)

    def test_rejects_missing_ca_bundle_file(self, tmp_path: Path) -> None:
        with pytest.raises(CloudStorageError):
            make_config(tmp_path, ca_bundle_path=str(tmp_path / "missing.pem"))

    def test_builds_isolated_internal_no_retry_and_signing_clients(self, tmp_path: Path) -> None:
        cfg = make_config(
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
        adapter = RGWObjectStorage(make_config(tmp_path, max_attempts=3))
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
        adapter = RGWObjectStorage(make_config(tmp_path, scopes=(scope,)), client=client, signing_client=client)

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
        adapter = RGWObjectStorage(make_config(tmp_path), client=MagicMock())
        with pytest.raises(CloudStorageError, match="invalid"):
            adapter.head_object("bucket-a", bad_key)


class TestHeadAndObjectExists:
    def test_head_object_returns_normalized_identity(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.return_value = {"ContentLength": 12, "ETag": '"abc123"', "VersionId": "ver-1"}
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError, match="version"):
            adapter.head_object("bucket-a", "obj")

    def test_object_exists_false_only_on_definite_not_found(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.side_effect = make_client_error("NoSuchKey", status=404, op="HeadObject")
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)
        assert adapter.object_exists("bucket-a", "obj-missing") is False

        client.head_object.side_effect = make_client_error("AccessDenied", status=403, op="HeadObject")
        with pytest.raises(CloudStorageError, match="access denied"):
            adapter.object_exists("bucket-a", "obj-denied")

        client.head_object.side_effect = ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443")
        with pytest.raises(CloudStorageError):
            adapter.object_exists("bucket-a", "obj-timeout")


class TestReadObjectHeader:
    def test_binds_version_and_etag_and_caps_ignored_range(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        stream.read.side_effect = [b"abcdef0123456789", b""]
        client.get_object.return_value = {
            "Body": stream,
            "ETag": '"e1"',
            "VersionId": "v1",
            "ContentLength": 16,
        }
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_loops_until_prefix_satisfied_and_rejects_short(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        stream.read.side_effect = [b"ab", b"cdef", b""]
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1", "ContentLength": 6}
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_rejects_missing_length_and_bad_content_range(self, tmp_path: Path) -> None:
        client = MagicMock()
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_zero_length_verifies_identity_without_range_get(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.return_value = {
            "ContentLength": 0,
            "ETag": '"d41d8cd98f00b204e9800998ecf8427e"',
            "VersionId": "v0",
        }
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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

    def test_translates_mid_stream_sdk_error_and_closes(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = FailingStream(b"", ReadTimeoutError(endpoint_url="https://rgw.internal.svc:8443"))
        client.get_object.return_value = {"Body": stream, "ETag": '"e1"', "VersionId": "v1"}
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

        with pytest.raises(CloudStorageError) as exc:
            adapter.read_object_header(
                "bucket-a",
                "obj",
                max_bytes=8,
                expected_identity={"content_length": 8, "etag": "e1", "version_id": "v1"},
            )
        assert exc.value.__cause__ is None
        assert stream.closed

    def test_rejects_identity_mismatch_and_closes_stream(self, tmp_path: Path) -> None:
        client = MagicMock()
        stream = MagicMock()
        client.get_object.return_value = {"Body": stream, "ETag": '"other"', "VersionId": "v1"}
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

        with pytest.raises(ObjectPreconditionError):
            adapter.read_object_header(
                "bucket-a",
                "obj",
                max_bytes=8,
                expected_identity={"content_length": 8, "etag": "e1", "version_id": "v1"},
            )
        stream.close.assert_called_once()


class TestSignedUrls:
    def test_presigned_urls_use_signing_endpoint_and_exact_params(self, tmp_path: Path) -> None:
        cfg = make_config(tmp_path)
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
        adapter = RGWObjectStorage(make_config(tmp_path, max_copy_bytes=100), signing_client=signing_client)
        with pytest.raises(CloudStorageError, match="max_copy_bytes"):
            adapter.generate_presigned_upload_url(
                "bucket-a", "upload/obj", "application/octet-stream", 60, content_length=101
            )
        signing_client.generate_presigned_url.assert_not_called()

    def test_presigned_download_resolves_version_when_omitted(self, tmp_path: Path) -> None:
        cfg = make_config(tmp_path)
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
        adapter = RGWObjectStorage(make_config(tmp_path), client=internal_client, signing_client=signing_client)

        with pytest.raises(CloudStorageError, match="version"):
            adapter.generate_presigned_download_url("bucket-a", "download/obj", 60)
        signing_client.generate_presigned_url.assert_not_called()

    def test_presigned_download_rejects_sentinel_version_and_invalid_expiry(self, tmp_path: Path) -> None:
        adapter = RGWObjectStorage(make_config(tmp_path), signing_client=MagicMock())
        with pytest.raises(CloudStorageError, match="version"):
            adapter.generate_presigned_download_url("bucket-a", "download/obj", 60, object_version="null")
        with pytest.raises(ValueError, match="expires_in"):
            adapter.generate_presigned_download_url("bucket-a", "download/obj", 0)
        with pytest.raises(ValueError, match="expires_in"):
            adapter.generate_presigned_upload_url("bucket-a", "upload/obj", "application/octet-stream", 604801)


class TestErrorClassificationAndRedaction:
    def test_distinguishes_quota_exceeded_from_access_denied(self, tmp_path: Path) -> None:
        client = MagicMock()
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

        client.upload_fileobj.side_effect = make_client_error("QuotaExceeded", status=403, op="PutObject")
        with pytest.raises(CloudStorageError, match="quota exceeded"):
            adapter.upload_file(BytesIO(b"x"), "bucket-a", "obj")

        client.upload_fileobj.side_effect = make_client_error(
            "AccessDenied", status=403, message="Bucket quota exceeded", op="PutObject"
        )
        with pytest.raises(CloudStorageError, match="quota exceeded"):
            adapter.upload_file(BytesIO(b"x"), "bucket-a", "obj")

        client.upload_fileobj.side_effect = make_client_error(
            "AccessDenied", status=403, message="sensitive-policy-reason", op="PutObject"
        )
        with pytest.raises(CloudStorageError, match="access denied") as exc:
            adapter.upload_file(BytesIO(b"x"), "bucket-a", "obj")
        assert "sensitive-policy-reason" not in str(exc.value)
        assert exc.value.__cause__ is None

    def test_expected_bucket_owner_binds_s3_calls_when_configured(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.head_object.return_value = {"ContentLength": 4, "ETag": '"e1"', "VersionId": "v1"}
        adapter = RGWObjectStorage(make_config(tmp_path, expected_bucket_owner="rgw-tenant-1"), client=client)

        adapter.head_object("bucket-a", "obj")
        adapter.delete_object("bucket-a", "obj")
        adapter.copy_object("bucket-a", "src", "dst")
        adapter.tag_object("bucket-a", "obj", {"k": "v"})

        assert client.head_object.call_args.kwargs["ExpectedBucketOwner"] == "rgw-tenant-1"
        assert client.delete_object.call_args.kwargs["ExpectedBucketOwner"] == "rgw-tenant-1"
        assert client.copy_object.call_args.kwargs["ExpectedBucketOwner"] == "rgw-tenant-1"
        assert client.copy_object.call_args.kwargs["ExpectedSourceBucketOwner"] == "rgw-tenant-1"
        assert client.put_object_tagging.call_args.kwargs["ExpectedBucketOwner"] == "rgw-tenant-1"

    def test_suppresses_exception_chain_and_secrets_in_logs_and_errors(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = MagicMock()
        client.put_object_tagging.side_effect = BotoCoreError()
        adapter = RGWObjectStorage(make_config(tmp_path), client=client)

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
