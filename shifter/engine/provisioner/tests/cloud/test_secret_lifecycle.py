"""Storage boundaries preserve publication races and exact deletion semantics."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cloud.aws import secrets as aws_secrets
from cloud.gcp.secrets import GCPSecretsStore
from gcp.dynamic_secrets import SecretLocations


class NotFound(Exception):
    pass


class AlreadyExists(Exception):
    pass


def store(client):
    return GCPSecretsStore(client=client, exceptions=SimpleNamespace(NotFound=NotFound, AlreadyExists=AlreadyExists))


def test_conditional_creation_reuses_the_concurrent_winner():
    client = Mock()
    client.access_secret_version.side_effect = [
        NotFound(),
        SimpleNamespace(payload=SimpleNamespace(data=b"winner")),
    ]
    client.get_secret.side_effect = NotFound()
    client.create_secret.side_effect = AlreadyExists()
    factory = Mock(return_value="loser")
    ref = "projects/synthetic/secrets/credential"

    assert store(client).read_or_create(SecretLocations((ref,), ref, (ref,)), factory) == (ref, "winner")
    factory.assert_not_called()
    client.add_secret_version.assert_not_called()


@pytest.mark.parametrize("missing", [False, True])
def test_delete_is_exact_and_ignores_only_absence(missing):
    client = Mock()
    if missing:
        client.delete_secret.side_effect = NotFound()

    store(client).delete_secret("projects/synthetic/secrets/credential")

    client.delete_secret.assert_called_once_with(request={"name": "projects/synthetic/secrets/credential"})
    client.access_secret_version.assert_not_called()


def test_delete_denial_propagates():
    client = Mock()
    client.delete_secret.side_effect = PermissionError("synthetic denial")

    with pytest.raises(PermissionError):
        store(client).delete_secret("projects/synthetic/secrets/credential")


def test_direct_payload_read_preserves_an_explicit_version():
    client = Mock()
    client.access_secret_version.return_value = SimpleNamespace(payload=SimpleNamespace(data=b"synthetic"))

    assert store(client).read_secret("projects/synthetic/secrets/credential/versions/3") == "synthetic"
    client.access_secret_version.assert_called_once_with(
        request={"name": "projects/synthetic/secrets/credential/versions/3"}
    )


def test_aws_conditional_creation_refuses_a_foreign_secret():
    client = Mock()
    client.describe_secret.return_value = {"Name": "credential", "Tags": []}
    factory = Mock(return_value="must-not-be-generated")
    context = aws_secrets.OwnedSecretContext(name="credential", kms_key="expected-key", tags={"shifter:range_id": "7"})

    with pytest.raises(aws_secrets.Ec2SecretError):
        aws_secrets.AWSSecretsStore(client).read_or_create(context, factory)

    factory.assert_not_called()
    client.create_secret.assert_not_called()
    client.get_secret_value.assert_not_called()


def test_native_aws_store_retains_client_options_and_closes_on_failure():
    session = Mock()
    config = object()

    with (
        pytest.raises(RuntimeError, match="operation failed"),
        aws_secrets.AWSSecretsStore.open(session, region="us-east-2", config=config),
    ):
        raise RuntimeError("operation failed")

    session.client.assert_called_once_with("secretsmanager", region_name="us-east-2", config=config)
    session.client.return_value.close.assert_called_once_with()
