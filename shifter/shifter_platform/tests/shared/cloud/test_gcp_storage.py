"""Tests for the provisioner-side GCS storage adapter.

Per ADR-019-R1 these tests mock only true process/network/cloud boundaries:
the Google Cloud SDK is injected via ``sys.modules`` (the import boundary,
since it is an optional dependency absent from the base provisioner venv).
"""

from __future__ import annotations

import logging
import sys
import traceback
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

from shared.contracts.cloud.exceptions import CloudStorageError, ObjectPreconditionError
from shared.contracts.cloud.gcp.storage import GCPObjectStorage


def _install_fake_google(storage_client, auth_default):
    """Inject fake google SDK modules into sys.modules (the import boundary).

    Returns ``(patch_context, generate_signed_url_mock)``. The adapter resolves
    the SDK only through ``import_google_module`` -> ``importlib.import_module``,
    so populating sys.modules patches the real cloud boundary.
    """
    storage_module = ModuleType("google.cloud.storage")
    storage_module.Client = MagicMock(return_value=storage_client)

    auth_module = ModuleType("google.auth")
    auth_module.default = auth_default

    transport_module = ModuleType("google.auth.transport")
    requests_module = ModuleType("google.auth.transport.requests")
    requests_module.Request = MagicMock()

    fake_modules = {
        "google": ModuleType("google"),
        "google.cloud": ModuleType("google.cloud"),
        "google.cloud.storage": storage_module,
        "google.auth": auth_module,
        "google.auth.transport": transport_module,
        "google.auth.transport.requests": requests_module,
    }
    return patch.dict(sys.modules, fake_modules)


def _client_returning(url):
    fake_blob = MagicMock()
    fake_blob.generate_signed_url.return_value = url
    fake_client = MagicMock()
    fake_client.bucket.return_value.blob.return_value = fake_blob
    return fake_client, fake_blob


class _FakePreconditionFailed(Exception):
    """Stand-in for google.api_core.exceptions.PreconditionFailed."""


class _FakeNotFound(Exception):
    """Stand-in for google.api_core.exceptions.NotFound."""


class _FakeForbidden(Exception):
    """Stand-in for google.api_core.exceptions.Forbidden."""


def _install_fake_google_storage(storage_client):
    """Inject fake ``google.cloud.storage`` + ``google.api_core.exceptions`` modules.

    Used by head_object/download_object tests: the adapter resolves both SDK
    surfaces only through ``import_google_module`` -> ``importlib.import_module``,
    so populating sys.modules patches the real cloud boundary (google-cloud-storage
    and google-api-core are optional dependencies absent from the base provisioner
    venv, same as the presigned-URL tests above).
    """
    storage_module = ModuleType("google.cloud.storage")
    storage_module.Client = MagicMock(return_value=storage_client)

    api_core_module = ModuleType("google.api_core")
    exceptions_module = ModuleType("google.api_core.exceptions")
    exceptions_module.PreconditionFailed = _FakePreconditionFailed
    exceptions_module.NotFound = _FakeNotFound
    exceptions_module.Forbidden = _FakeForbidden

    fake_modules = {
        "google": ModuleType("google"),
        "google.cloud": ModuleType("google.cloud"),
        "google.cloud.storage": storage_module,
        "google.api_core": api_core_module,
        "google.api_core.exceptions": exceptions_module,
    }
    return patch.dict(sys.modules, fake_modules)


class TestPresignedDownloadUrlIamSigning:
    """The provisioner signs each instance's XDR agent download URL. Under
    Workload Identity (token-only creds, no private key) it must sign via the
    IAM signBlob API, and locally when a service-account key is present.
    """

    @staticmethod
    def _wi_credentials():
        # Compute/Workload-Identity creds: token only, no local signer.
        creds = MagicMock()
        creds.signer = None
        creds.signer_email = None
        creds.service_account_email = "provisioner@example.iam.gserviceaccount.com"
        creds.token = "wi-access-token"
        return creds

    @staticmethod
    def _key_credentials():
        # Service-account JSON-key creds: can sign locally.
        creds = MagicMock()
        creds.signer = MagicMock()
        creds.signer_email = "key@example.iam.gserviceaccount.com"
        return creds

    def test_download_url_uses_iam_signblob_under_workload_identity(self):
        storage = GCPObjectStorage()
        fake_client, fake_blob = _client_returning("https://signed/get")
        creds = self._wi_credentials()

        with _install_fake_google(fake_client, MagicMock(return_value=(creds, "proj"))):
            url = storage.generate_presigned_download_url("b", "k", 600)

        assert url == "https://signed/get"
        creds.refresh.assert_called_once()
        kwargs = fake_blob.generate_signed_url.call_args.kwargs
        assert kwargs["service_account_email"] == "provisioner@example.iam.gserviceaccount.com"
        assert kwargs["access_token"] == "wi-access-token"
        assert kwargs["method"] == "GET"

    def test_local_key_credentials_sign_without_iam_kwargs(self):
        storage = GCPObjectStorage()
        fake_client, fake_blob = _client_returning("https://signed/get")
        creds = self._key_credentials()

        with _install_fake_google(fake_client, MagicMock(return_value=(creds, "proj"))):
            storage.generate_presigned_download_url("b", "k", 600)

        creds.refresh.assert_not_called()
        kwargs = fake_blob.generate_signed_url.call_args.kwargs
        assert "service_account_email" not in kwargs
        assert "access_token" not in kwargs

    def test_download_url_binds_generation_when_supplied(self):
        # #1644: the EXAMPLE tarball URL is bound to the exact immutable object
        # generation so a swap after signing fails closed. The neutral selector is
        # an opaque string; GCS parses its numeric generation from it.
        storage = GCPObjectStorage()
        fake_client, _fake_blob = _client_returning("https://signed/get")
        creds = self._wi_credentials()

        with _install_fake_google(fake_client, MagicMock(return_value=(creds, "proj"))):
            storage.generate_presigned_download_url("b", "k", 600, object_version="42")

        assert fake_client.bucket.return_value.blob.call_args.kwargs["generation"] == 42
        assert _fake_blob.generate_signed_url.call_args.kwargs["generation"] == 42

    def test_download_url_leaves_generation_unbound_by_default(self):
        storage = GCPObjectStorage()
        fake_client, _fake_blob = _client_returning("https://signed/get")
        creds = self._wi_credentials()

        with _install_fake_google(fake_client, MagicMock(return_value=(creds, "proj"))):
            storage.generate_presigned_download_url("b", "k", 600)

        assert fake_client.bucket.return_value.blob.call_args.kwargs["generation"] is None

    def test_signing_failure_maps_to_cloud_storage_error(self, caplog):
        storage = GCPObjectStorage()
        fake_client, fake_blob = _client_returning("https://signed/get")
        # Signing refreshes credentials, whose errors can carry proof material.
        fake_blob.generate_signed_url.side_effect = RuntimeError("synthetic-credential-proof")
        creds = self._wi_credentials()

        with (
            _install_fake_google(fake_client, MagicMock(return_value=(creds, "proj"))),
            caplog.at_level(logging.DEBUG),
            pytest.raises(CloudStorageError) as error,
        ):
            storage.generate_presigned_download_url("b", "k", 600)

        assert "synthetic-credential-proof" not in caplog.text
        assert "synthetic-credential-proof" not in "".join(traceback.format_exception(error.value))


class TestHeadObjectIdentity:
    def test_exposes_generation_alongside_size_and_etag(self):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_blob = MagicMock()
        fake_blob.size = 42
        fake_blob.etag = "etag-value"
        fake_blob.generation = 1720000000000001
        fake_client.bucket.return_value.get_blob.return_value = fake_blob

        with _install_fake_google_storage(fake_client):
            identity = storage.head_object("b", "k")

        assert identity == {
            "content_length": 42,
            "etag": "etag-value",
            "generation": 1720000000000001,
        }

    def test_missing_object_maps_to_cloud_storage_error(self):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_client.bucket.return_value.get_blob.return_value = None

        with _install_fake_google_storage(fake_client), pytest.raises(CloudStorageError):
            storage.head_object("b", "k")


class TestDownloadObject:
    @staticmethod
    def _blob_writing(payload: bytes, *, size: int | None = None, generation: int = 777):
        blob = MagicMock()
        blob.etag = "e"
        blob.generation = generation
        # GCS reports the authoritative size; the resolver uses it (from the head
        # identity or a reload) to bound the transfer before writing.
        blob.size = len(payload) if size is None else size

        def _download(fh, **kwargs):
            fh.write(payload)

        blob.download_to_file.side_effect = _download
        return blob

    def test_downloads_with_head_identity_without_reload(self, tmp_path):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_blob = self._blob_writing(b"packbytes")
        fake_client.bucket.return_value.blob.return_value = fake_blob
        dest = tmp_path / "pkg.tar"

        with _install_fake_google_storage(fake_client):
            identity = storage.download_object(
                "b", "k", str(dest), max_bytes=1024, expected_identity={"generation": 777, "content_length": 9}
            )

        assert dest.read_bytes() == b"packbytes"
        assert identity == {"content_length": 9, "etag": "e", "generation": 777}
        # Head identity carried the size, so no extra metadata round-trip.
        fake_blob.reload.assert_not_called()
        # Bind the download to the validated generation (TOCTOU).
        assert fake_blob.download_to_file.call_args.kwargs["if_generation_match"] == 777

    def test_rejects_when_head_size_exceeds_max_bytes_without_leaving_oversize_file(self, tmp_path):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_blob = self._blob_writing(b"x" * 10)
        fake_client.bucket.return_value.blob.return_value = fake_blob
        dest = tmp_path / "big.tar"
        dest_str = str(dest)

        with _install_fake_google_storage(fake_client), pytest.raises(CloudStorageError):
            storage.download_object("b", "k", dest_str, max_bytes=1024, expected_identity={"content_length": 5000})

        # Fail closed before touching the network: no oversize file left behind.
        fake_blob.download_to_file.assert_not_called()
        assert not dest.exists()

    def test_reloads_for_size_and_downloads_without_identity(self, tmp_path):
        # No head identity: the resolver reloads to learn the authoritative size
        # and generation, then downloads bound to that generation.
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_blob = self._blob_writing(b"packbytes", size=9, generation=555)
        fake_client.bucket.return_value.blob.return_value = fake_blob
        dest = tmp_path / "pkg.tar"

        with _install_fake_google_storage(fake_client):
            storage.download_object("b", "k", str(dest), max_bytes=1024)

        fake_blob.reload.assert_called_once()
        assert dest.read_bytes() == b"packbytes"
        assert fake_blob.download_to_file.call_args.kwargs["if_generation_match"] == 555

    def test_precondition_failure_maps_to_object_precondition_error(self, tmp_path):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_blob = self._blob_writing(b"packbytes", size=9)
        fake_blob.download_to_file.side_effect = _FakePreconditionFailed("generation mismatch")
        fake_client.bucket.return_value.blob.return_value = fake_blob
        dest = str(tmp_path / "x.tar")

        with (
            _install_fake_google_storage(fake_client),
            pytest.raises(ObjectPreconditionError),
        ):
            storage.download_object("b", "k", dest, max_bytes=1024, expected_identity={"generation": 777})

    def test_other_failure_maps_to_cloud_storage_error(self, tmp_path):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_blob = self._blob_writing(b"packbytes", size=9)
        fake_blob.download_to_file.side_effect = RuntimeError("transport error")
        fake_client.bucket.return_value.blob.return_value = fake_blob
        dest = str(tmp_path / "x.tar")

        with (
            _install_fake_google_storage(fake_client),
            pytest.raises(CloudStorageError) as exc,
        ):
            storage.download_object("b", "k", dest, max_bytes=1024, expected_identity={"content_length": 9})
        assert not isinstance(exc.value, ObjectPreconditionError)

    def test_rejects_non_positive_max_bytes(self, tmp_path):
        storage = GCPObjectStorage()
        dest = str(tmp_path / "x")
        with pytest.raises(ValueError):
            storage.download_object("b", "k", dest, max_bytes=0)


class TestReadObjectHeader:
    def test_conditional_header_checks_the_observed_generation(self):
        storage = GCPObjectStorage()
        client = MagicMock()
        blob = client.bucket.return_value.blob.return_value
        blob.download_as_bytes.return_value = b"validated-header"
        with _install_fake_google_storage(client):
            assert (
                storage.read_object_header("b", "k", 64, expected_identity={"generation": "42"}) == b"validated-header"
            )
        blob.download_as_bytes.assert_called_once_with(start=0, end=63, if_generation_match=42)

    @pytest.mark.parametrize("generation", [True, 1.5, "1.5", "", 0, -1])
    def test_invalid_generation_never_downloads_header(self, generation):
        client = MagicMock()
        with _install_fake_google_storage(client), pytest.raises(CloudStorageError):
            GCPObjectStorage().read_object_header("b", "k", 64, expected_identity={"generation": generation})
        client.bucket.assert_not_called()

    def test_calls_download_with_inclusive_range_and_returns_bytes(self):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_blob = MagicMock()
        fake_blob.download_as_bytes.return_value = b"\x50\x4b\x03\x04rest"
        fake_client.bucket.return_value.blob.return_value = fake_blob

        with _install_fake_google_storage(fake_client):
            result = storage.read_object_header("my-bucket", "my-key", max_bytes=512)

        assert result == b"\x50\x4b\x03\x04rest"
        fake_blob.download_as_bytes.assert_called_once_with(start=0, end=511)

    def test_rejects_non_positive_max_bytes(self):
        storage = GCPObjectStorage()
        with pytest.raises(ValueError):
            storage.read_object_header("b", "k", max_bytes=0)
        with pytest.raises(ValueError):
            storage.read_object_header("b", "k", max_bytes=-1)


class TestCopyObjectConditional:
    def test_passes_source_and_destination_generation_preconditions(self):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        source_bucket = fake_client.bucket.return_value

        with _install_fake_google_storage(fake_client):
            storage.copy_object_conditional("b", "src", "dst", expected_identity={"etag": "e", "generation": 777})

        kwargs = source_bucket.copy_blob.call_args.kwargs
        assert kwargs["if_source_generation_match"] == 777
        assert kwargs["if_generation_match"] == 0
        assert source_bucket.copy_blob.call_args.args[2] == "dst"

    def test_precondition_failure_maps_to_object_precondition_error(self):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_client.bucket.return_value.copy_blob.side_effect = _FakePreconditionFailed("generation mismatch")

        with _install_fake_google_storage(fake_client), pytest.raises(ObjectPreconditionError):
            storage.copy_object_conditional("b", "src", "dst", expected_identity={"generation": 777})

    def test_missing_source_generation_fails_closed(self):
        storage = GCPObjectStorage()
        with pytest.raises(CloudStorageError):
            storage.copy_object_conditional("b", "src", "dst", expected_identity={"etag": "e"})


class TestDeleteObject:
    def test_missing_object_is_already_absent(self):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_client.bucket.return_value.blob.return_value.delete.side_effect = _FakeNotFound("gone")

        with _install_fake_google_storage(fake_client):
            storage.delete_object("b", "k")

        fake_client.bucket.return_value.blob.assert_called_once_with("k")

    @pytest.mark.parametrize("failure", [_FakeForbidden("denied"), RuntimeError("transport error")])
    def test_permission_and_transient_failures_are_not_absence(self, failure):
        storage = GCPObjectStorage()
        fake_client = MagicMock()
        fake_client.bucket.return_value.blob.return_value.delete.side_effect = failure

        with _install_fake_google_storage(fake_client), pytest.raises(CloudStorageError):
            storage.delete_object("b", "k")


class TestUploadNewObject:
    def test_uploads_with_generation_zero_and_maps_precondition(self, tmp_path):
        src = tmp_path / "artifact.bin"
        src.write_bytes(b"payload")
        storage = GCPObjectStorage()
        fake_client = MagicMock()

        with _install_fake_google_storage(fake_client):
            storage.upload_new_object("b", "k", str(src))
        fake_client.bucket.return_value.blob.return_value.upload_from_filename.assert_called_once_with(
            str(src), if_generation_match=0
        )

        fake_client.bucket.return_value.blob.return_value.upload_from_filename.side_effect = _FakePreconditionFailed(
            "exists"
        )
        with _install_fake_google_storage(fake_client), pytest.raises(ObjectPreconditionError):
            storage.upload_new_object("b", "k", str(src))


def test_download_can_inspect_a_version_bound_stream_without_disk():
    import io

    client = MagicMock()
    blob = client.bucket.return_value.blob.return_value
    blob.etag = "synthetic-etag"
    blob.generation = 42
    blob.download_to_file.side_effect = lambda stream, **kwargs: stream.write(b"installer")
    destination = io.BytesIO()
    with _install_fake_google_storage(client):
        identity = GCPObjectStorage().download_object(
            "bucket",
            "object",
            destination,
            max_bytes=9,
            expected_identity={"content_length": 9, "generation": 42},
        )
    assert destination.getvalue() == b"installer"
    assert identity["content_length"] == 9
    assert not destination.closed
    assert blob.download_to_file.call_args.kwargs == {"if_generation_match": 42}


class TestPresignedUploadUrlIamSigning:
    def test_upload_url_uses_iam_signblob_and_binds_content_length(self):
        fake_client, fake_blob = _client_returning("https://storage.googleapis.com/signed-put")
        fake_creds = MagicMock(spec=["refresh", "service_account_email", "token"])
        fake_creds.service_account_email = "portal@proj.iam.gserviceaccount.com"
        fake_creds.token = "ya29.access"

        with _install_fake_google(fake_client, lambda: (fake_creds, "proj")):
            url = GCPObjectStorage().generate_presigned_upload_url(
                "b", "k", "application/octet-stream", 600, content_length=1500
            )

        assert url == "https://storage.googleapis.com/signed-put"
        kwargs = fake_blob.generate_signed_url.call_args.kwargs
        assert kwargs["method"] == "PUT"
        assert kwargs["content_type"] == "application/octet-stream"
        assert kwargs["headers"] == {"Content-Length": "1500"}
        assert kwargs["service_account_email"] == "portal@proj.iam.gserviceaccount.com"
        assert kwargs["access_token"] == "ya29.access"


class TestGcsUploadCopyExistsAndTag:
    def test_upload_copy_exists_and_tag_operations(self):
        import io

        fake_client = MagicMock()
        fake_bucket = fake_client.bucket.return_value
        fake_blob = MagicMock()
        fake_blob.metadata = {"existing": "1"}
        fake_bucket.blob.return_value = fake_blob
        fake_bucket.get_blob.side_effect = [fake_blob, None, fake_blob, None]

        storage = GCPObjectStorage(client=fake_client)
        storage.upload_file(io.BytesIO(b"abc"), "b", "k", content_type="text/plain")
        fake_blob.upload_from_file.assert_called_once()

        storage.copy_object("b", "src", "dst")
        fake_bucket.copy_blob.assert_called_once_with(fake_blob, fake_bucket, "dst")

        assert storage.object_exists("b", "k") is True
        assert storage.object_exists("b", "missing") is False

        storage.tag_object("b", "k", {"env": "test"})
        assert fake_blob.metadata == {"existing": "1", "env": "test"}
        fake_blob.patch.assert_called_once()

        with pytest.raises(CloudStorageError, match="not found"):
            storage.tag_object("b", "missing", {"env": "test"})
