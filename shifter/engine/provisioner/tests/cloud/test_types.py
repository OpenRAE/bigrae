"""Tests for provisioner cloud abstraction protocol definitions."""

from cloud.types import ConfigStore, DBAuth, EventBus, NetworkInventory, ObjectStorage, SecretsStore


class TestProtocolStructuralTyping:
    """Verify classes implementing the right methods satisfy isinstance() checks."""

    def test_event_bus_satisfied_by_conforming_class(self):
        class FakeBus:
            def publish(self, topic_id, message, attributes=None):
                pass

        assert isinstance(FakeBus(), EventBus)

    def test_config_store_satisfied_by_conforming_class(self):
        class FakeStore:
            def get_parameter(self, name):
                return ""

        assert isinstance(FakeStore(), ConfigStore)

    def test_db_auth_satisfied_by_conforming_class(self):
        class FakeAuth:
            def generate_auth_token(self, hostname, port, username):
                return ""

        assert isinstance(FakeAuth(), DBAuth)

    def test_object_storage_satisfied_by_conforming_class(self):
        class FakeStorage:
            def upload_file(self, file_obj, bucket, key, content_type=""):
                pass

            def upload_new_object(self, bucket, key, source_path):
                pass

            def delete_object(self, bucket, key):
                pass

            def copy_object(self, bucket, src_key, dst_key):
                pass

            def copy_object_conditional(self, bucket, src_key, dst_key, *, expected_identity):
                pass

            def object_exists(self, bucket, key):
                return True

            def head_object(self, bucket, key):
                return {"content_length": 0, "etag": ""}

            def read_object_header(self, bucket, key, max_bytes, *, expected_identity=None):
                return b""

            def download_object(self, bucket, key, dest_path, *, max_bytes, expected_identity=None):
                return {"content_length": 0, "etag": ""}

            def generate_presigned_upload_url(self, bucket, key, content_type, expires_in, content_length=None):
                return ""

            def generate_presigned_download_url(self, bucket, key, expires_in=3600, *, object_version=None):
                return ""

            def tag_object(self, bucket, key, tags):
                pass

        assert isinstance(FakeStorage(), ObjectStorage)

    def test_secrets_store_satisfied_by_conforming_class(self):
        class FakeSecrets:
            def get_secret(self, secret_id):
                return ""

            def read_or_create(self, context, factory):
                return "reference", factory()

            def delete_all(self, context):
                pass

        assert isinstance(FakeSecrets(), SecretsStore)

    def test_network_inventory_satisfied_by_conforming_class(self):
        class FakeNetworkInventory:
            def list_subnet_cidrs(self, network_id):
                return []

            def publish_subnet_exhaustion_alarm(self, network_id, cidr_prefix, subnet_size):
                pass

        assert isinstance(FakeNetworkInventory(), NetworkInventory)

    def test_non_conforming_class_does_not_satisfy(self):
        class NotAnEventBus:
            pass

        assert not isinstance(NotAnEventBus(), EventBus)
