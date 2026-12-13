"""Behavior tests for the provisioner-side AWSObjectStorage head_object/download_object.

Drives the real ``AWSObjectStorage`` (including its real ``_get_client`` region/
endpoint resolution) and mocks only the boto3 boundary: ``boto3.client`` is
patched to return a fake S3 client, instead of patching the first-party
``_get_client`` method directly. Mirrors
``shifter_platform/tests/shared/cloud/test_aws_storage.py``.
"""

from __future__ import annotations

import logging
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from shared.contracts.cloud.aws.storage import AWSObjectStorage
from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError


def _make_client_error(code: str, op: str = "HeadObject") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "boom"}}, op)


def _precondition_error(op: str = "GetObject") -> ClientError:
    return ClientError(
        {
            "Error": {"Code": "PreconditionFailed", "Message": "At least one of the pre-conditions failed"},
            "ResponseMetadata": {"HTTPStatusCode": 412},
        },
        op,
    )


class TestPresignedDownloadUrl:
    def test_binds_opaque_version_id_when_supplied(self):
        # S3 VersionId values are opaque strings; the neutral object_version
        # selector must carry them through verbatim (not coerce to/from int).
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.generate_presigned_url.return_value = "https://s3.example/get"
        opaque = "3HL4kqtJvjVBH40Nrjfkd.MdT5.rEjx"
        with patch("boto3.client", return_value=fake_client):
            url = storage.generate_presigned_download_url("b", "k", 600, object_version=opaque)
        assert url == "https://s3.example/get"
        params = fake_client.generate_presigned_url.call_args.kwargs["Params"]
        assert params["VersionId"] == opaque

    def test_no_version_id_without_object_version(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.generate_presigned_url.return_value = "https://s3.example/get"
        with patch("boto3.client", return_value=fake_client):
            storage.generate_presigned_download_url("b", "k", 600)
        params = fake_client.generate_presigned_url.call_args.kwargs["Params"]
        assert "VersionId" not in params


class TestHeadObjectIdentity:
    def test_returns_content_length_and_unquoted_etag(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.head_object.return_value = {"ContentLength": 42, "ETag": '"deadbeef"'}

        with patch("boto3.client", return_value=fake_client):
            identity = storage.head_object("my-bucket", "my-key")

        assert identity == {"content_length": 42, "etag": "deadbeef"}
        fake_client.head_object.assert_called_once_with(Bucket="my-bucket", Key="my-key")

    def test_client_error_maps_to_cloud_storage_error(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.head_object.side_effect = _make_client_error("404")

        with patch("boto3.client", return_value=fake_client), pytest.raises(CloudStorageError):
            storage.head_object("b", "k")

    def test_botocore_error_maps_to_cloud_storage_error(self):
        from botocore.exceptions import BotoCoreError

        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.head_object.side_effect = BotoCoreError()

        with patch("boto3.client", return_value=fake_client), pytest.raises(CloudStorageError):
            storage.head_object("b", "k")


class TestDownloadObject:
    def test_streams_full_object_to_dest_and_returns_identity(self, tmp_path):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.get_object.return_value = {"Body": BytesIO(b"packbytes"), "ETag": '"abc123"'}
        dest = tmp_path / "pkg.tar"

        with patch("boto3.client", return_value=fake_client):
            identity = storage.download_object(
                "my-bucket", "my-key", str(dest), max_bytes=1024, expected_identity={"etag": "abc123"}
            )

        assert dest.read_bytes() == b"packbytes"
        assert identity == {"content_length": len(b"packbytes"), "etag": "abc123"}
        kwargs = fake_client.get_object.call_args.kwargs
        assert kwargs["Bucket"] == "my-bucket"
        assert kwargs["Key"] == "my-key"
        # Bind the download to the validated object version (TOCTOU: an overwrite
        # after validation makes IfMatch fail).
        assert kwargs["IfMatch"] == "abc123"

    def test_no_expected_identity_omits_if_match(self, tmp_path):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.get_object.return_value = {"Body": BytesIO(b"data"), "ETag": '"e"'}
        dest = tmp_path / "pkg.tar"

        with patch("boto3.client", return_value=fake_client):
            storage.download_object("b", "k", str(dest), max_bytes=1024)

        assert "IfMatch" not in fake_client.get_object.call_args.kwargs

    def test_aborts_when_object_exceeds_max_bytes_without_leaving_oversize_file(self, tmp_path):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.get_object.return_value = {"Body": BytesIO(b"x" * 5000), "ETag": '"e"'}
        dest_path = tmp_path / "big.tar"
        dest = str(dest_path)

        with patch("boto3.client", return_value=fake_client), pytest.raises(CloudStorageError):
            storage.download_object("b", "k", dest, max_bytes=1024)

        # Fail closed BEFORE writing an over-size body: no oversize file left behind.
        assert not dest_path.exists() or dest_path.stat().st_size < 5000

    def test_precondition_failure_maps_to_object_precondition_error(self, tmp_path):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.get_object.side_effect = _precondition_error()
        dest = str(tmp_path / "x.tar")

        with patch("boto3.client", return_value=fake_client), pytest.raises(ObjectPreconditionError):
            storage.download_object("b", "k", dest, max_bytes=1024, expected_identity={"etag": "abc123"})

    def test_other_client_error_maps_to_cloud_storage_error(self, tmp_path):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.get_object.side_effect = _make_client_error("AccessDenied", "GetObject")
        dest = str(tmp_path / "x.tar")

        with patch("boto3.client", return_value=fake_client), pytest.raises(CloudStorageError) as exc:
            storage.download_object("b", "k", dest, max_bytes=1024)
        assert not isinstance(exc.value, ObjectPreconditionError)

    def test_rejects_non_positive_max_bytes(self, tmp_path):
        storage = AWSObjectStorage()
        dest = str(tmp_path / "x")
        with pytest.raises(ValueError):
            storage.download_object("b", "k", dest, max_bytes=0)
        with pytest.raises(ValueError):
            storage.download_object("b", "k", dest, max_bytes=-1)


class TestExpectedBucketOwner:
    """ExpectedBucketOwner binds every S3 Get/Head/Delete to the owning account.

    Defends against bucket-name collision in a foreign account (python:S7608).
    Gated on ``AWS_S3_EXPECTED_BUCKET_OWNER`` so dev/test without a fixed account
    id keeps working; wired from the provisioner module's caller-identity account
    id at deploy time.
    """

    _OWNER = "123456789012"

    def test_head_and_delete_and_get_bind_owner_when_configured(self, tmp_path, settings):
        from shared.cloud import get_object_storage

        settings.CLOUD_PROVIDER = "aws"
        settings.AWS_ACCOUNT_ID = self._OWNER
        storage = get_object_storage()
        fake_client = MagicMock()
        fake_client.head_object.return_value = {"ContentLength": 1, "ETag": '"e"'}
        fake_client.get_object.return_value = {"Body": BytesIO(b"d"), "ETag": '"e"'}
        dest = str(tmp_path / "pkg.tar")

        with patch("boto3.client", return_value=fake_client):
            storage.object_exists("b", "k")
            storage.head_object("b", "k")
            storage.delete_object("b", "k")
            storage.download_object("b", "k", dest, max_bytes=1024)

        # object_exists + head_object both HEAD; each must carry the owner guard.
        for call in fake_client.head_object.call_args_list:
            assert call.kwargs["ExpectedBucketOwner"] == self._OWNER
        assert fake_client.delete_object.call_args.kwargs["ExpectedBucketOwner"] == self._OWNER
        assert fake_client.get_object.call_args.kwargs["ExpectedBucketOwner"] == self._OWNER

    def test_owner_omitted_when_unset(self, tmp_path, monkeypatch):
        monkeypatch.delenv("AWS_S3_EXPECTED_BUCKET_OWNER", raising=False)
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.head_object.return_value = {"ContentLength": 1, "ETag": '"e"'}
        fake_client.get_object.return_value = {"Body": BytesIO(b"d"), "ETag": '"e"'}
        dest = str(tmp_path / "pkg.tar")

        with patch("boto3.client", return_value=fake_client):
            storage.head_object("b", "k")
            storage.delete_object("b", "k")
            storage.download_object("b", "k", dest, max_bytes=1024)

        assert "ExpectedBucketOwner" not in fake_client.head_object.call_args.kwargs
        assert "ExpectedBucketOwner" not in fake_client.delete_object.call_args.kwargs
        assert "ExpectedBucketOwner" not in fake_client.get_object.call_args.kwargs


class TestReadObjectHeader:
    def test_passes_correct_range_and_returns_body(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.get_object.return_value = {"Body": BytesIO(b"\x50\x4b\x03\x04rest")}

        with patch("boto3.client", return_value=fake_client):
            result = storage.read_object_header("my-bucket", "my-key", max_bytes=512)

        assert result == b"\x50\x4b\x03\x04rest"
        fake_client.get_object.assert_called_once_with(
            Bucket="my-bucket",
            Key="my-key",
            Range="bytes=0-511",
        )

    def test_truncates_to_max_bytes_when_body_is_longer(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.get_object.return_value = {"Body": BytesIO(b"x" * 2048)}

        with patch("boto3.client", return_value=fake_client):
            result = storage.read_object_header("b", "k", max_bytes=128)

        assert len(result) <= 128

    def test_rejects_non_positive_max_bytes(self):
        storage = AWSObjectStorage()
        with pytest.raises(ValueError):
            storage.read_object_header("b", "k", max_bytes=0)
        with pytest.raises(ValueError):
            storage.read_object_header("b", "k", max_bytes=-1)

    def test_404_and_other_client_errors_map_to_cloud_storage_error(self):
        storage = AWSObjectStorage()
        for code in ("NoSuchKey", "AccessDenied"):
            fake_client = MagicMock()
            fake_client.get_object.side_effect = _make_client_error(code, "GetObject")
            with patch("boto3.client", return_value=fake_client), pytest.raises(CloudStorageError):
                storage.read_object_header("b", "k", max_bytes=512)


class TestCopyObjectConditional:
    def test_passes_source_etag_precondition(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()

        with patch("boto3.client", return_value=fake_client):
            storage.copy_object_conditional(
                "my-bucket", "src", "dst", expected_identity={"content_length": 10, "etag": "abc123"}
            )

        kwargs = fake_client.copy_object.call_args.kwargs
        assert kwargs["Bucket"] == "my-bucket"
        assert kwargs["CopySource"] == {"Bucket": "my-bucket", "Key": "src"}
        assert kwargs["Key"] == "dst"
        assert kwargs["CopySourceIfMatch"] == "abc123"
        assert "IfNoneMatch" not in kwargs

    def test_params_pass_real_botocore_validation(self):
        import boto3
        from botocore.stub import Stubber

        client = boto3.Session(region_name="us-east-2", aws_access_key_id="x", aws_secret_access_key="y").client("s3")
        stubber = Stubber(client)
        stubber.add_response(
            "copy_object",
            {},
            {
                "Bucket": "b",
                "CopySource": {"Bucket": "b", "Key": "src"},
                "Key": "dst",
                "CopySourceIfMatch": "abc123",
            },
        )
        storage = AWSObjectStorage()
        with stubber, patch("boto3.client", return_value=client):
            storage.copy_object_conditional("b", "src", "dst", expected_identity={"etag": "abc123"})
        stubber.assert_no_pending_responses()

    def test_precondition_and_conflict_map_to_object_precondition_error(self):
        storage = AWSObjectStorage()
        for err in (
            _precondition_error("CopyObject"),
            ClientError(
                {"Error": {"Code": "ConditionalRequestConflict"}, "ResponseMetadata": {"HTTPStatusCode": 409}},
                "CopyObject",
            ),
        ):
            fake_client = MagicMock()
            fake_client.copy_object.side_effect = err
            with patch("boto3.client", return_value=fake_client), pytest.raises(ObjectPreconditionError):
                storage.copy_object_conditional("b", "src", "dst", expected_identity={"etag": "abc123"})

    def test_other_client_error_maps_to_cloud_storage_error(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.copy_object.side_effect = _make_client_error("AccessDenied", "CopyObject")

        with patch("boto3.client", return_value=fake_client), pytest.raises(CloudStorageError) as exc:
            storage.copy_object_conditional("b", "src", "dst", expected_identity={"etag": "abc123"})
        assert not isinstance(exc.value, ObjectPreconditionError)

    def test_missing_source_etag_fails_closed(self):
        storage = AWSObjectStorage()
        with pytest.raises(CloudStorageError):
            storage.copy_object_conditional("b", "src", "dst", expected_identity={"content_length": 10})


class TestHeadObjectLogging:
    def test_missing_object_raises_without_an_error_traceback(self, caplog):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.head_object.side_effect = ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
            "HeadObject",
        )

        with (
            patch("boto3.client", return_value=fake_client),
            caplog.at_level(logging.ERROR, logger="shared.contracts.cloud.aws.storage"),
            pytest.raises(CloudStorageError, match="S3 object not found"),
        ):
            storage.head_object("b", "k")

        assert not caplog.records

    @pytest.mark.parametrize(
        "failure",
        [
            _make_client_error("AccessDenied", "HeadObject"),
            EndpointConnectionError(endpoint_url="https://storage.example.test"),
        ],
    )
    def test_provider_failures_remain_errors_instead_of_missing_objects(self, failure, caplog):
        client = MagicMock()
        client.head_object.side_effect = failure
        with (
            patch("boto3.client", return_value=client),
            caplog.at_level(logging.ERROR, logger="shared.contracts.cloud.aws.storage"),
            pytest.raises(CloudStorageError, match="Failed to head S3 object") as raised,
        ):
            AWSObjectStorage().head_object("synthetic-bucket", "synthetic-object")

        assert raised.value.__cause__ is failure
        [record] = [record for record in caplog.records if record.name == "shared.contracts.cloud.aws.storage"]
        assert record.levelno == logging.ERROR
        assert record.exc_info[1] is failure


class TestGeneratePresignedUploadUrl:
    def test_binds_content_length_into_signed_params_when_provided(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.generate_presigned_url.return_value = "https://s3.example/put"

        with patch("boto3.client", return_value=fake_client):
            url = storage.generate_presigned_upload_url("b", "k", "application/octet-stream", 600, content_length=1500)

        assert url == "https://s3.example/put"
        params = fake_client.generate_presigned_url.call_args.kwargs["Params"]
        assert params["ContentLength"] == 1500
        assert params["ContentType"] == "application/octet-stream"

    def test_omits_content_length_when_absent(self):
        storage = AWSObjectStorage()
        fake_client = MagicMock()
        fake_client.generate_presigned_url.return_value = "https://s3.example/put"

        with patch("boto3.client", return_value=fake_client):
            storage.generate_presigned_upload_url("b", "k", "application/octet-stream", 600)

        params = fake_client.generate_presigned_url.call_args.kwargs["Params"]
        assert "ContentLength" not in params


class TestUploadNewObject:
    def test_uploads_with_if_none_match_and_maps_precondition(self, tmp_path):
        src = tmp_path / "artifact.bin"
        src.write_bytes(b"payload")
        storage = AWSObjectStorage()
        fake_client = MagicMock()

        with patch("boto3.client", return_value=fake_client):
            storage.upload_new_object("b", "k", str(src))
        assert fake_client.put_object.call_args.kwargs["IfNoneMatch"] == "*"

        fake_client.put_object.side_effect = _make_client_error("PreconditionFailed", "PutObject")
        with patch("boto3.client", return_value=fake_client), pytest.raises(ObjectPreconditionError):
            storage.upload_new_object("b", "k", str(src))


class TestExhaustiveBucketOwnerBinding:
    _OWNER = "123456789012"

    def test_every_s3_operation_binds_expected_bucket_owner(self, tmp_path):
        src = tmp_path / "src.bin"
        src.write_bytes(b"payload")
        dest = tmp_path / "dest.bin"
        storage = AWSObjectStorage(expected_bucket_owner=self._OWNER)

        fake_client = MagicMock()
        fake_client.head_object.return_value = {"ContentLength": 7, "ETag": '"etag-1"'}
        fake_client.get_object.side_effect = lambda **_kw: {"Body": BytesIO(b"payload"), "ETag": '"etag-1"'}
        fake_client.generate_presigned_url.return_value = "https://s3.example/signed"

        with patch("boto3.client", return_value=fake_client):
            storage.upload_file(BytesIO(b"payload"), "b", "k", content_type="application/octet-stream")
            storage.upload_new_object("b", "k", str(src))
            storage.delete_object("b", "k")
            storage.copy_object("b", "src", "dst")
            storage.copy_object_conditional("b", "src", "dst", expected_identity={"etag": "etag-1"})
            storage.object_exists("b", "k")
            storage.head_object("b", "k")
            storage.read_object_header("b", "k", max_bytes=4)
            storage.download_object("b", "k", str(dest), max_bytes=16)
            storage.generate_presigned_upload_url("b", "k", "application/octet-stream", 60, content_length=7)
            storage.generate_presigned_download_url("b", "k", 60, object_version="v1")
            storage.tag_object("b", "k", {"env": "prod"})

        assert fake_client.upload_fileobj.call_args.kwargs["ExtraArgs"]["ExpectedBucketOwner"] == self._OWNER
        assert fake_client.put_object.call_args.kwargs["ExpectedBucketOwner"] == self._OWNER
        assert fake_client.delete_object.call_args.kwargs["ExpectedBucketOwner"] == self._OWNER
        assert len(fake_client.copy_object.call_args_list) == 2
        for call in fake_client.copy_object.call_args_list:
            assert call.kwargs["ExpectedBucketOwner"] == self._OWNER
            assert call.kwargs["ExpectedSourceBucketOwner"] == self._OWNER
        assert len(fake_client.head_object.call_args_list) == 2
        for call in fake_client.head_object.call_args_list:
            assert call.kwargs["ExpectedBucketOwner"] == self._OWNER
        assert len(fake_client.get_object.call_args_list) == 2
        for call in fake_client.get_object.call_args_list:
            assert call.kwargs["ExpectedBucketOwner"] == self._OWNER
        assert len(fake_client.head_bucket.call_args_list) == 2
        for call in fake_client.head_bucket.call_args_list:
            assert call.kwargs["ExpectedBucketOwner"] == self._OWNER
        assert fake_client.put_object_tagging.call_args.kwargs["ExpectedBucketOwner"] == self._OWNER

    def test_presigned_urls_do_not_require_unpassed_owner_header_in_signed_headers(self):
        from urllib.parse import parse_qs, urlparse

        import boto3
        from botocore.config import Config
        from botocore.stub import Stubber

        real_client = boto3.Session(
            region_name="us-east-2",
            aws_access_key_id="test-key",
            aws_secret_access_key="test-secret",
        ).client(
            "s3",
            config=Config(s3={"addressing_style": "virtual"}, signature_version="s3v4"),
        )
        stubber = Stubber(real_client)
        stubber.add_response("head_bucket", {}, {"Bucket": "b", "ExpectedBucketOwner": self._OWNER})
        stubber.add_response("head_bucket", {}, {"Bucket": "b", "ExpectedBucketOwner": self._OWNER})
        storage = AWSObjectStorage(expected_bucket_owner=self._OWNER, client=real_client)

        with stubber:
            put_url = storage.generate_presigned_upload_url("b", "k", "application/octet-stream", 60, content_length=7)
            get_url = storage.generate_presigned_download_url("b", "k", 60, object_version="v1")
        stubber.assert_no_pending_responses()

        for url in (put_url, get_url):
            signed_headers = parse_qs(urlparse(url).query).get("X-Amz-SignedHeaders", [""])[0]
            assert signed_headers
            assert "x-amz-expected-bucket-owner" not in signed_headers

    def test_presigning_fails_closed_when_bucket_owner_check_fails(self):
        fake_client = MagicMock()
        fake_client.head_bucket.side_effect = _make_client_error("AccessDenied", "HeadBucket")
        storage = AWSObjectStorage(expected_bucket_owner=self._OWNER, client=fake_client)

        with pytest.raises(CloudStorageError):
            storage.generate_presigned_upload_url("b", "k", "application/octet-stream", 60)
        with pytest.raises(CloudStorageError):
            storage.generate_presigned_download_url("b", "k", 60)
        fake_client.generate_presigned_url.assert_not_called()

    def test_factory_fails_closed_without_aws_account_id_or_endpoint_override(self, settings, monkeypatch):
        from shared.cloud import get_object_storage

        settings.CLOUD_PROVIDER = "aws"
        settings.AWS_ACCOUNT_ID = ""
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        monkeypatch.delenv("AWS_ACCOUNT_ID", raising=False)
        monkeypatch.delenv("AWS_S3_EXPECTED_BUCKET_OWNER", raising=False)
        monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)

        with pytest.raises(CloudStorageError, match="AWS_ACCOUNT_ID"):
            get_object_storage()
