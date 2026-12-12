"""Range credential rotation replaces each credential without losing the management channel."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from cloud.aws.secrets import AWSSecretsStore
from plans.management_key import SetManagementKeysPlan
from plans.raes.active_directory import RaesDomainAccountPlan, RaesDomainControllerVerificationPlan, RaesDomainDsrmPlan
from plans.set_authorized_key import SetAuthorizedKeyPlan
from plans.set_local_password import SetLocalPasswordPlan
from realization.ec2.cleanup import Ec2CleanupScope
from realization.ec2.guest_secrets import Ec2GuestSecrets
from realization.ec2.image import Ec2ImageProfile
from realization.ec2.rotation import Ec2RotationError, Ec2RotationOptions, rotate_ec2_range_credentials
from realization.plan import RaesPlan, RaesPlanAccount, RaesPlanDomain, RaesPlanNetwork, RaesPlanNode
from utils.crypto import derive_ssh_public_key

_KMS = "arn:aws:kms:us-east-2:123456789012:key/test"
_RANGE = 7
_OPERATION = "11111111-1111-1111-1111-111111111111"


def _error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "private"}}, "SecretOperation")


def _small_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


@dataclass
class FakeSecretsManager:
    """In-memory Secrets Manager with staging labels, at the AWS API boundary."""

    secrets: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add(self, name: str, value: str) -> str:
        arn = f"arn:aws:secretsmanager:us-east-2:123456789012:secret:{name}-abcdef"
        self.secrets[arn] = {"name": name, "versions": {"v0": value}, "stages": {"v0": {"AWSCURRENT"}}}
        return arn

    def _row(self, secret_id: str) -> tuple[str, dict[str, Any]]:
        for arn, row in self.secrets.items():
            if secret_id in (arn, row["name"]):
                return arn, row
        raise _error("ResourceNotFoundException")

    def current(self, arn: str) -> str:
        row = self.secrets[arn]
        return next(row["versions"][v] for v, s in row["stages"].items() if "AWSCURRENT" in s)

    def describe_secret(self, SecretId: str) -> dict[str, Any]:
        arn, row = self._row(SecretId)
        return {
            "Name": row["name"],
            "ARN": arn,
            "KmsKeyId": _KMS,
            "Tags": [
                {"Key": "shifter:system", "Value": "shifter"},
                {"Key": "shifter:range_id", "Value": str(_RANGE)},
                {"Key": "shifter:credential", "Value": "raes"},
            ],
            "VersionIdsToStages": {v: sorted(s) for v, s in row["stages"].items()},
        }

    def get_secret_value(self, SecretId: str, VersionStage: str | None = None, VersionId: str | None = None):
        _arn, row = self._row(SecretId)
        if VersionId is not None:
            if VersionId not in row["versions"]:
                raise _error("ResourceNotFoundException")
            return {"SecretString": row["versions"][VersionId]}
        version = next(v for v, s in row["stages"].items() if (VersionStage or "AWSCURRENT") in s)
        return {"SecretString": row["versions"][version]}

    def put_secret_value(self, SecretId: str, ClientRequestToken: str, SecretString: str, VersionStages: list[str]):
        _arn, row = self._row(SecretId)
        for stages in row["stages"].values():
            stages.difference_update(VersionStages)
        row["versions"][ClientRequestToken] = SecretString
        row["stages"][ClientRequestToken] = set(VersionStages)

    def update_secret_version_stage(self, SecretId, VersionStage, MoveToVersionId=None, RemoveFromVersionId=None):
        _arn, row = self._row(SecretId)
        if RemoveFromVersionId is not None:
            row["stages"][RemoveFromVersionId].discard(VersionStage)
        if MoveToVersionId is not None:
            row["stages"][MoveToVersionId].add(VersionStage)


@dataclass
class Guests:
    """Records each management connection and each plan, as the guests would see them."""

    store: Ec2GuestSecrets
    fail_password_once: bool = False
    plans: list[tuple[str, str, object]] = field(default_factory=list)
    authorized: dict[str, set[str]] = field(default_factory=dict)

    def builder(self, output: dict[str, Any], *, os_type: str, role: str, secret_reader=None):
        del os_type, role
        private = (secret_reader or self.store.current)(output["host_ssh_key_secret_ref"])
        host = output["uuid"]
        if derive_ssh_public_key(private) not in self.authorized[host]:
            raise ConnectionError("management key rejected")
        return SimpleNamespace(
            executor=SimpleNamespace(host=host, username=output["host_ssh_username"]),
            target=output["private_ip"],
            document_name="",
            wait_for_ready=lambda _seconds=None, **_kwargs: True,
            close=lambda: None,
        )

    def orchestrator(self, executor):
        guests = self

        class Orchestrator:
            def orchestrate(self, _target, plan, context, _document_name=None):
                if isinstance(plan, SetLocalPasswordPlan) and guests.fail_password_once:
                    guests.fail_password_once = False
                    return SimpleNamespace(success=False, verification_result=None)
                if isinstance(plan, SetManagementKeysPlan):
                    keys = plan.get_context({})["management_authorized_keys"].splitlines()
                    guests.authorized[executor.host] = {key for key in keys if key.startswith("ssh-rsa")}
                guests.plans.append((executor.host, executor.username, (plan, context)))
                return SimpleNamespace(success=True, verification_result=SimpleNamespace(success=True))

        return Orchestrator()


def _plan() -> RaesPlan:
    domain = RaesPlanDomain(
        domain_id="corp",
        profile="active-directory",
        dns_name="corp.example",
        netbios_name="CORP",
        authority_account_address="acct.admin",
        controller_addresses=("node.dc",),
        member_addresses=(),
    )
    return RaesPlan(
        raes_version="10.6.0",
        networks=(RaesPlanNetwork(address="net.lan", name="lan"),),
        nodes=(
            RaesPlanNode(address="node.host", name="host", os_family="linux", count=1, network_addresses=("net.lan",)),
            RaesPlanNode(address="node.dc", name="dc", os_family="windows", count=1, network_addresses=("net.lan",)),
        ),
        accounts=(
            RaesPlanAccount(username="student", target_address="node.host", address="acct.student"),
            RaesPlanAccount(username="keyuser", target_address="node.host", address="acct.key", auth_method="key"),
            RaesPlanAccount(username="Administrator", target_address="node.dc", address="acct.admin", domain_id="corp"),
            RaesPlanAccount(
                username="svc",
                target_address="node.dc",
                address="acct.svc",
                domain_ref="corp",
                password_strength="weak",
            ),
        ),
        domains=(domain,),
    )


@pytest.fixture
def world():
    api = FakeSecretsManager()
    store = Ec2GuestSecrets(AWSSecretsStore(api), environment="test", kms_key=_KMS)
    arns: dict[str, str] = {}
    guests = Guests(store)
    for key in ("node.host#0", "node.dc#0"):
        private = _small_key()
        arns[f"host-ssh:{key}"] = api.add(store.name(_RANGE, "host-ssh", key), private)
        api.add(store.name(_RANGE, "host-identity", key), json.dumps(["private", "ssh-ed25519 AAAAC3Nza"]))
        guests.authorized[key] = {derive_ssh_public_key(private)}
    arns["student"] = api.add(store.name(_RANGE, "account-password", "node.host#0", "student"), "old-student")
    arns["keyuser"] = api.add(store.name(_RANGE, "account-key", "node.host#0", "keyuser"), _small_key())
    arns["svc"] = api.add(store.name(_RANGE, "domain-account", "corp", "acct.svc"), "old-svc")
    arns["authority"] = api.add(store.name(_RANGE, "domain-authority", "corp"), "old-authority")
    arns["dsrm"] = api.add(store.name(_RANGE, "domain-dsrm", "corp"), "old-dsrm")
    rows = [
        {
            "InstanceId": f"i-{index:017d}",
            "PrivateIpAddress": f"10.50.1.{index + 4}",
            "Tags": [{"Key": "shifter:subject", "Value": hashlib.sha256(key.encode()).hexdigest()}],
        }
        for index, key in enumerate(("node.host#0", "node.dc#0"))
    ]
    ec2 = SimpleNamespace(describe_instances=lambda **_kwargs: {"Reservations": [{"Instances": rows}]})
    options = Ec2RotationOptions(
        ec2=ec2, secrets=store, execution_builder=guests.builder, orchestrator_factory=guests.orchestrator
    )
    return SimpleNamespace(api=api, store=store, arns=arns, guests=guests, options=options)


def _rotate(world, operation_id: str = _OPERATION) -> int:
    scope = Ec2CleanupScope("test", "us-east-2", "vpc-" + "0" * 17, UUID(int=1), UUID(int=2), _RANGE)
    return rotate_ec2_range_credentials(
        _plan(),
        scope,
        operation_id,
        world.options,
        lambda _node: Ec2ImageProfile(image_id="ami-" + "0" * 17, instance_type="m7i.large"),
    )


def _plans_of(world, kind: type) -> list[tuple[str, str, Any]]:
    return [(host, user, item) for host, user, item in world.guests.plans if isinstance(item[0], kind)]


def test_rotation_replaces_every_credential_and_keeps_the_management_channel(world):
    before = {name: world.api.current(arn) for name, arn in world.arns.items()}
    assert _rotate(world) == len(world.arns)
    after = {name: world.api.current(arn) for name, arn in world.arns.items()}
    assert all(after[name] != before[name] for name in world.arns)
    # Each guest authorizes exactly its new management key.
    for key in ("node.host#0", "node.dc#0"):
        assert world.guests.authorized[key] == {derive_ssh_public_key(after[f"host-ssh:{key}"])}
    # The new key is added beside the old one before the old one is retired.
    host_key_plans = [item[0] for host, _user, item in _plans_of(world, SetManagementKeysPlan) if host == "node.host#0"]
    assert [len(plan.get_context({})["management_authorized_keys"].splitlines()) for plan in host_key_plans] == [2, 1]
    # A promoted controller is managed only as its domain authority.
    assert {user for host, user, _item in world.guests.plans if host == "node.dc#0"} == {"Administrator"}
    assert _plans_of(world, SetLocalPasswordPlan)[0][2][1]["rdp_password"] == after["student"]
    assert _plans_of(world, SetAuthorizedKeyPlan)[0][2][1]["account_public_key"] == derive_ssh_public_key(
        after["keyuser"]
    )
    assert _plans_of(world, RaesDomainAccountPlan)[0][2][1]["password"] == after["svc"]
    assert _plans_of(world, RaesDomainControllerVerificationPlan)[0][2][1]["authority_password"] == after["authority"]
    assert _plans_of(world, RaesDomainDsrmPlan)[0][2][1]["dsrm_password"] == after["dsrm"]
    # The authored strength survives rotation.
    assert len(after["svc"]) == 12


def test_a_failed_guest_step_keeps_the_current_value_and_a_retry_applies_the_staged_one(world):
    world.guests.fail_password_once = True
    with pytest.raises(Exception):  # noqa: B017 - the installer raises its own bounded error
        _rotate(world)
    assert world.api.current(world.arns["student"]) == "old-student"
    staged = world.api.secrets[world.arns["student"]]
    pending = next(staged["versions"][v] for v, s in staged["stages"].items() if "AWSPENDING" in s)
    _rotate(world)
    assert world.api.current(world.arns["student"]) == pending


def test_a_guest_that_is_not_running_stops_rotation_before_any_staging(world):
    world.options = Ec2RotationOptions(
        ec2=SimpleNamespace(describe_instances=lambda **_kwargs: {"Reservations": []}),
        secrets=world.store,
        execution_builder=world.guests.builder,
        orchestrator_factory=world.guests.orchestrator,
    )
    with pytest.raises(Ec2RotationError, match="not running"):
        _rotate(world)
    assert all(len(row["versions"]) == 1 for row in world.api.secrets.values())


def test_dsrm_rotation_never_places_the_password_on_a_command_line():
    plan = RaesDomainDsrmPlan(dns_name="corp.example", dsrm_password="secret-value")
    step = plan.steps[0]
    assert "secret-value" not in step.script
    assert "{{ dsrm_password_b64 }}" in step.stdin_input
    assert "sync from domain account" in step.script
