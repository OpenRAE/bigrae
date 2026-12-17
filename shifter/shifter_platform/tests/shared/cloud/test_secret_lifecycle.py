"""Storage boundaries preserve publication races and exact deletion semantics."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from shared.contracts.cloud.aws import secrets as aws_secrets
from shared.contracts.cloud.gcp.secrets import GCPSecretsStore, SecretLocations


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


def test_aws_secrets_store_get_secret_string_binary_and_error_redaction():
    import base64

    from botocore.exceptions import ClientError

    from shared.contracts.cloud.exceptions import CloudSecretsError

    client = Mock()
    client.get_secret_value.side_effect = [
        {"SecretString": "plain-val"},
        {"SecretBinary": base64.b64encode(b"bin-val")},
        ClientError({"Error": {"Code": "AccessDeniedException", "Message": "SECRET_ARN"}}, "GetSecretValue"),
    ]
    aws_store = aws_secrets.AWSSecretsStore(client)
    assert aws_store.get_secret("ref-1") == "plain-val"
    assert aws_store.get_secret("ref-2") == "bin-val"
    with pytest.raises(CloudSecretsError) as exc:
        aws_store.get_secret("ref-3")
    assert "SECRET_ARN" not in str(exc.value)


def test_aws_owned_secrets_lifecycle_create_stage_promote_and_delete(monkeypatch):
    from botocore.exceptions import ClientError

    monkeypatch.setattr(aws_secrets.time, "sleep", lambda _s: None)
    name = "shifter-range-7-ssh"
    arn = f"arn:aws:secretsmanager:us-east-2:123456789012:secret:{name}-AbCd12"
    tags = {"shifter:range_id": "7"}
    desc = {
        "Name": name,
        "ARN": arn,
        "KmsKeyId": "kms-1",
        "Tags": [{"Key": "shifter:range_id", "Value": "7"}],
        "VersionIdsToStages": {"v-old": ["AWSCURRENT"]},
    }
    not_found = ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "DescribeSecret")
    client = Mock()
    client.describe_secret.side_effect = [
        not_found,
        not_found,
        desc,
        desc,
        desc,
        {**desc, "VersionIdsToStages": {"v-old": ["AWSCURRENT"], "tok-1": ["AWSPENDING"]}},
        desc,
    ]
    client.get_secret_value.side_effect = [
        {"SecretString": "initial-val"},
        {"SecretString": "initial-val"},
        {"SecretString": "staged-val"},
    ]

    aws_store = aws_secrets.AWSSecretsStore(client)
    ctx = aws_secrets.OwnedSecretContext(name=name, kms_key="kms-1", tags=tags, kind="ssh")
    assert aws_store.read_or_create(ctx, lambda: "initial-val") == (arn, "initial-val")
    client.create_secret.assert_called_once()

    owned = aws_store.owned(kms_key="kms-1", tags=tags)
    assert owned.existing(name) == arn
    assert owned.current(arn) == "initial-val"
    assert owned.stage(arn, "tok-1", lambda: "staged-val") == "staged-val"
    client.put_secret_value.assert_called_once()
    owned.promote(arn, "tok-1")
    assert client.update_secret_version_stage.call_count == 2

    aws_store.delete_all(ctx)
    client.delete_secret.assert_called_once_with(SecretId=arn, ForceDeleteWithoutRecovery=True)


def test_gcp_secret_lifecycle_create_retry_presence_and_pending_timeout(monkeypatch):
    from shared.contracts.cloud.gcp.secrets import DynamicSecretPublicationPending

    monkeypatch.setattr("shared.contracts.cloud.gcp.secrets.time.sleep", lambda _s: None)

    class ServiceUnavailable(Exception):
        pass

    excs = SimpleNamespace(NotFound=NotFound, AlreadyExists=AlreadyExists, ServiceUnavailable=ServiceUnavailable)
    ref = "projects/p/secrets/s1"
    legacy = "projects/p/secrets/s0"
    locs = SecretLocations((legacy, ref), ref, (legacy, ref))

    client = Mock()
    client.access_secret_version.side_effect = [
        NotFound(),
        NotFound(),
        NotFound(),
        SimpleNamespace(payload=SimpleNamespace(data=b"present-val")),
    ]
    client.get_secret.side_effect = [NotFound(), NotFound()]
    client.add_secret_version.side_effect = [ServiceUnavailable("transient"), object()]

    gcp_store = GCPSecretsStore(client=client, exceptions=excs, project_id="p", timeout=2.0)
    assert gcp_store.read_or_create(locs, lambda: "created-val") == (ref, "created-val")
    assert client.add_secret_version.call_count == 2
    assert gcp_store.secret_present((legacy, ref)) is True

    client.delete_secret.side_effect = [NotFound(), None]
    gcp_store.delete_all(locs)
    assert client.delete_secret.call_count == 2

    empty_client = Mock()
    empty_client.access_secret_version.side_effect = NotFound()
    empty_client.get_secret.return_value = object()
    pending_store = GCPSecretsStore(client=empty_client, exceptions=excs)
    with pytest.raises(DynamicSecretPublicationPending):
        pending_store.read_existing((ref,))


def test_gcp_base_path_builders_and_aws_owned_error_guards():
    from botocore.exceptions import BotoCoreError, ClientError

    from shared.contracts.cloud.gcp import base as gcp_base

    pub = SimpleNamespace(topic_path=lambda p, t: f"projects/{p}/topics/{t}")
    sub = SimpleNamespace(subscription_path=lambda p, s: f"projects/{p}/subscriptions/{s}")

    assert gcp_base.build_topic_path("projects/p/topics/t", pub) == "projects/p/topics/t"
    assert gcp_base.build_topic_path("t", pub, project_id="p") == "projects/p/topics/t"
    with pytest.raises(ValueError):
        gcp_base.build_topic_path("t", pub)

    assert gcp_base.build_subscription_path("projects/p/subscriptions/s", sub) == "projects/p/subscriptions/s"
    assert gcp_base.build_subscription_path("s", sub, project_id="p") == "projects/p/subscriptions/s"
    with pytest.raises(ValueError):
        gcp_base.build_subscription_path("s", sub)

    assert gcp_base.build_secret_version_name("projects/p/secrets/s") == "projects/p/secrets/s/versions/latest"
    assert gcp_base.build_secret_version_name("s", project_id="p") == "projects/p/secrets/s/versions/latest"
    with pytest.raises(ValueError):
        gcp_base.build_secret_version_name("s")

    not_found = ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "DescribeSecret")
    client = Mock()
    client.describe_secret.side_effect = not_found
    owned = aws_secrets.AWSOwnedSecretsStore(client, kms_key="k", tags={"shifter:range_id": "7"})
    with pytest.raises(aws_secrets.Ec2SecretError, match="unavailable"):
        owned.ensure("n", lambda: "v", create=False)
    with pytest.raises(aws_secrets.Ec2SecretError, match="invalid"):
        owned._create("n", lambda: "")

    client.describe_secret.side_effect = BotoCoreError()
    with pytest.raises(aws_secrets.Ec2SecretError):
        owned.existing("n")
    with pytest.raises(aws_secrets.Ec2SecretError):
        owned.delete("n")
