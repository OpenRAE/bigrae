"""Behavior tests for the single-provider cloud integrations (#2871).

Each test drives the real adapter and replaces only the provider SDK boundary:
a botocore ``Stubber`` validates S3 request parameters, and Firebase Admin is
patched at its own module.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.stub import Stubber

from shared.cloud.s3_audit_archive import ArchiveWrite, S3AuditArchive
from shared.contracts.cloud.aws.artifact_store import S3ArtifactStore
from shared.contracts.cloud.aws_session import bounded_aws_session
from shared.contracts.cloud.types import attachment_disposition

_KEY = "audit-archive/v1/scope/00000000000000000001-00000000000000000001-digest.jsonl.gz"
_CHECKSUM = "n4bQgYhMfWWaL+qgxVrQFaO/TxsrC4Is0V1sFbDwCgg="
_OWNER = "123456789012"


@pytest.fixture
def s3_stub():
    client = boto3.Session(region_name="us-east-2", aws_access_key_id="x", aws_secret_access_key="y").client("s3")
    with Stubber(client) as stubber, patch("boto3.client", return_value=client):
        yield stubber
    stubber.assert_no_pending_responses()


def _put_params(owner: str = _OWNER) -> dict[str, object]:
    params: dict[str, object] = {
        "Bucket": "audit-bucket",
        "Key": _KEY,
        "Body": b"archive",
        "ContentType": "application/x-ndjson",
        "ContentEncoding": "gzip",
        "ChecksumAlgorithm": "SHA256",
        "ChecksumSHA256": _CHECKSUM,
        "IfNoneMatch": "*",
    }
    if owner:
        params["ExpectedBucketOwner"] = owner
    return params


class TestS3AuditArchive:
    def test_creates_a_checksummed_object_only_once(self, s3_stub):
        s3_stub.add_response("put_object", {}, _put_params())
        archive = S3AuditArchive("audit-bucket")

        assert archive.put_new(_KEY, b"archive", _CHECKSUM, expected_bucket_owner=_OWNER) is ArchiveWrite.CREATED

    def test_omits_the_owner_check_when_no_owner_is_known(self, s3_stub):
        s3_stub.add_response("put_object", {}, _put_params(owner=""))
        archive = S3AuditArchive("audit-bucket")

        assert archive.put_new(_KEY, b"archive", _CHECKSUM, expected_bucket_owner="") is ArchiveWrite.CREATED

    @pytest.mark.parametrize(
        ("code", "status", "expected"),
        [
            ("PreconditionFailed", 412, ArchiveWrite.EXISTS),
            ("412", 412, ArchiveWrite.EXISTS),
            ("AccessDenied", 403, ArchiveWrite.FAILED),
        ],
    )
    def test_maps_a_refused_write(self, s3_stub, code, status, expected):
        s3_stub.add_client_error(
            "put_object", service_error_code=code, http_status_code=status, expected_params=_put_params()
        )
        archive = S3AuditArchive("audit-bucket")

        assert archive.put_new(_KEY, b"archive", _CHECKSUM, expected_bucket_owner=_OWNER) is expected

    def test_reads_the_stored_checksum_of_an_existing_object(self, s3_stub):
        head = {"Bucket": "audit-bucket", "Key": _KEY, "ChecksumMode": "ENABLED", "ExpectedBucketOwner": _OWNER}
        s3_stub.add_response("head_object", {"ChecksumSHA256": _CHECKSUM}, head)
        s3_stub.add_response("head_object", {}, head)
        s3_stub.add_client_error("head_object", service_error_code="403", http_status_code=403, expected_params=head)
        archive = S3AuditArchive("audit-bucket")

        assert archive.stored_checksum(_KEY, expected_bucket_owner=_OWNER) == _CHECKSUM
        assert archive.stored_checksum(_KEY, expected_bucket_owner=_OWNER) == ""
        assert archive.stored_checksum(_KEY, expected_bucket_owner=_OWNER) is None


def test_s3_artifact_store_puts_the_file_with_a_binary_content_type(tmp_path: Path):
    artifact = tmp_path / "artifact.bin"
    artifact.write_bytes(b"payload")
    client = MagicMock()

    S3ArtifactStore("assets", "us-east-2", client=client).put(artifact, "prefix/ab/abc")

    (handle, bucket, key, extra_args), kwargs = client.upload_fileobj.call_args
    assert (bucket, key, kwargs) == ("assets", "prefix/ab/abc", {})
    assert extra_args == {"ContentType": "application/octet-stream"}
    assert handle.closed


@pytest.mark.parametrize("tenant_id", ["", "tenant-a"])
def test_firebase_user_state_copies_only_the_lifecycle_fields(monkeypatch, tenant_id):
    from firebase_admin import auth, tenant_mgt

    from shared.cloud.firebase_identity import FirebaseUserState, firebase_user_state

    record = SimpleNamespace(disabled=False, email_verified=True, tokens_valid_after_timestamp=161000, email="x")
    tenant_client = SimpleNamespace(get_user=lambda subject: record)
    monkeypatch.setattr(auth, "get_user", lambda subject: record)
    monkeypatch.setattr(tenant_mgt, "auth_for_tenant", lambda tenant: tenant_client)

    assert firebase_user_state("subject", tenant_id=tenant_id) == FirebaseUserState(False, True, 161000)


@pytest.mark.parametrize("filename", ['a"b.txt', "a\\b.txt", "a\r\nb.txt", "", "x" * 256])
def test_attachment_disposition_refuses_an_unsafe_header_value(filename):
    with pytest.raises(ValueError):
        attachment_disposition(filename)


@pytest.mark.parametrize(("proxy", "proxies"), [(None, {}), ("http://proxy.example.invalid:3128", None)])
def test_bounded_aws_session_bounds_credential_and_client_transport(proxy, proxies):
    session = bounded_aws_session("eu-north-1", proxy=proxy)
    client = session.client("sts", aws_access_key_id="x", aws_secret_access_key="y")

    assert client.meta.region_name == "eu-north-1"
    assert client.meta.endpoint_url == "https://sts.eu-north-1.amazonaws.com"
    assert (client.meta.config.connect_timeout, client.meta.config.read_timeout) == (2, 2)
    assert client.meta.config.retries["total_max_attempts"] == 1
    assert client.meta.config.proxies == (proxies if proxy is None else {"https": proxy})
    botocore_session = session._session
    assert botocore_session.get_config_variable("metadata_service_timeout") == 2
    assert botocore_session.get_config_variable("metadata_service_num_attempts") == 1


def test_gcp_metric_publisher_requires_a_project(settings):
    from shared.cloud import get_metric_publisher

    settings.CLOUD_PROVIDER = "gcp"
    settings.GCP_PROJECT_ID = ""
    settings.GOOGLE_CLOUD_PROJECT = ""
    settings.CLOUD_PROJECT_ID = ""

    with pytest.raises(ValueError, match="project ID is required"):
        get_metric_publisher()
