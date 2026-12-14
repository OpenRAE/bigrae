"""Behavior tests for ctf.s3 storage helpers."""

import hashlib
import io
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from ctf.s3 import CTFFileError, generate_download_url, upload_challenge_file


@pytest.fixture
def s3_client(settings):
    settings.AWS_S3_BUCKET_NAME = "test-bucket"
    settings.CLOUD_PROVIDER = "aws"
    client = MagicMock()
    client.generate_presigned_url.return_value = "https://test-bucket.s3.us-east-2.amazonaws.com/k?X-Amz-Signature=t"
    with patch("boto3.client", return_value=client):
        yield client


def _client_error(code: str, op: str, msg: str = "boom") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": msg}}, op)


class TestUploadChallengeFile:
    def test_streams_multi_chunk_upload(self, s3_client):
        payload = b"y" * 20_000
        s3_key, sha256_hash, file_size = upload_challenge_file(
            io.BytesIO(payload),
            event_id="evt-1",
            challenge_id="ch-1",
            filename="notes.txt",
        )

        assert s3_key.startswith("ctf-files/evt-1/ch-1/")
        assert file_size == len(payload)
        assert sha256_hash == hashlib.sha256(payload).hexdigest()
        s3_client.upload_fileobj.assert_called_once()
        call = s3_client.upload_fileobj.call_args
        assert call.args[1] == "test-bucket"
        assert call.kwargs["ExtraArgs"]["ContentType"] == "application/octet-stream"

    def test_raises_if_bucket_not_configured(self, settings):
        settings.AWS_S3_BUCKET_NAME = ""
        with pytest.raises(CTFFileError, match="not configured"):
            upload_challenge_file(io.BytesIO(b"x"), "e", "c", "f.txt")

    def test_raises_on_upload_failure(self, s3_client):
        s3_client.upload_fileobj.side_effect = _client_error("500", "PutObject")
        with pytest.raises(CTFFileError, match="Failed to upload"):
            upload_challenge_file(io.BytesIO(b"data"), "e", "c", "f.txt")


class TestGenerateDownloadUrl:
    def test_signs_an_attachment_download_with_the_sanitized_name(self, s3_client):
        url = generate_download_url("ctf-files/e/c/k", 'bad"name;\r\n.txt', expires_in=300)

        assert url.startswith("https://test-bucket.s3.us-east-2.amazonaws.com/")
        call = s3_client.generate_presigned_url.call_args
        assert call.kwargs["ExpiresIn"] == 300
        assert call.kwargs["Params"] == {
            "Bucket": "test-bucket",
            "Key": "ctf-files/e/c/k",
            "ResponseContentDisposition": 'attachment; filename="bad_name_.txt"',
        }

    def test_raises_on_signing_failure(self, s3_client):
        s3_client.generate_presigned_url.side_effect = _client_error("AccessDenied", "GetObject")
        with pytest.raises(CTFFileError, match="Failed to generate download URL"):
            generate_download_url("k", "f.txt")

    @pytest.mark.parametrize(
        "url", ["https://storage.example.invalid/k", "https://storage.googleapis.com/test-bucket/k"]
    )
    def test_rejects_a_host_outside_the_aws_backend(self, s3_client, url):
        s3_client.generate_presigned_url.return_value = url
        with pytest.raises(CTFFileError, match="unexpected host"):
            generate_download_url("k", "f.txt")


class TestGcsDownloadUrl:
    def test_accepts_the_gcs_signing_host_and_sets_the_disposition(self, settings, monkeypatch):
        import google.auth
        from google.cloud import storage

        settings.AWS_S3_BUCKET_NAME = "test-bucket"
        settings.CLOUD_PROVIDER = "gcp"
        client = MagicMock()
        blob = client.bucket.return_value.blob.return_value
        blob.generate_signed_url.return_value = "https://storage.googleapis.com/test-bucket/k?X-Goog-Signature=t"
        monkeypatch.setattr(storage, "Client", lambda: client)
        signing_credentials = SimpleNamespace(signer=object(), signer_email="portal@example.invalid")
        monkeypatch.setattr(google.auth, "default", lambda: (signing_credentials, "project"))

        url = generate_download_url("k", "notes.txt")

        assert url.startswith("https://storage.googleapis.com/")
        assert blob.generate_signed_url.call_args.kwargs["response_disposition"] == 'attachment; filename="notes.txt"'
