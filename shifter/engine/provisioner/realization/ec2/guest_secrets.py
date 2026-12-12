"""Range-owned EC2 management and participant credentials in Secrets Manager.

No guest receives a provider identity. Credentials converge under deterministic,
opaque names and the provisioner supplies them over the pinned management channel.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from cloud.aws.secrets import AWSOwnedSecretsStore, AWSSecretsStore, OwnedSecretContext
from cloud.aws.secrets import Ec2SecretError as Ec2SecretError
from utils.crypto import derive_ssh_public_key, generate_rdp_password, generate_ssh_host_keypair, generate_ssh_keypair

if TYPE_CHECKING:
    from realization.guest.account_credentials import RaesAccountCredentialOps
    from realization.guest.active_directory import RaesDirectorySecretOps

_KINDS = frozenset(
    {
        "host-ssh",
        "host-identity",
        "account-password",
        "account-key",
        "domain-dsrm",
        "domain-authority",
        "domain-account",
    }
)
_LENGTHS = {"weak": 12, "medium": 18, "strong": 24}


def new_password(strength: str) -> str:
    """Generate one password of the authored strength's length."""
    if strength not in _LENGTHS:
        raise Ec2SecretError("EC2 credential strength is invalid")
    return generate_rdp_password(_LENGTHS[strength])


class Ec2GuestSecrets:
    """Exact ownership checks, atomic first creation, and explicit staged rotation."""

    def __init__(self, store: AWSSecretsStore, *, environment: str, kms_key: str) -> None:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", environment):
            raise Ec2SecretError("EC2 credential deployment namespace is invalid")
        if not re.fullmatch(
            r"arn:aws(?:-us-gov|-cn)?:kms:[a-z0-9-]+:\d{12}:key/[A-Za-z0-9-]+", kms_key, flags=re.ASCII
        ):
            raise Ec2SecretError("EC2 credentials require an exact deployment KMS key")
        self.store = store
        self.environment = environment
        self.kms_key = kms_key

    def name(self, range_id: int, kind: str, *subjects: str) -> str:
        """Use unambiguous subject encoding; names never reveal authored identities."""
        if type(range_id) is not int or range_id <= 0 or kind not in _KINDS:
            raise Ec2SecretError("EC2 credential scope is invalid")
        if not subjects or any(not isinstance(part, str) or not 1 <= len(part) <= 2048 for part in subjects):
            raise Ec2SecretError("EC2 credential subject is invalid")
        digest = hashlib.sha256(json.dumps(subjects, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
        return f"shifter/{self.environment}/range/{range_id}/raes/{kind}/{digest}"

    @staticmethod
    def _tags(range_id: int) -> dict[str, str]:
        return {"shifter:system": "shifter", "shifter:range_id": str(range_id), "shifter:credential": "raes"}

    def _owned_store(self, range_id: int) -> AWSOwnedSecretsStore:
        return self.store.owned(kms_key=self.kms_key, tags=self._tags(range_id))

    def ensure(
        self, range_id: int, kind: str, subjects: tuple[str, ...], factory: Callable[[], str], *, create: bool = True
    ) -> tuple[str, str]:
        return self.store.read_or_create(
            OwnedSecretContext(self.name(range_id, kind, *subjects), self.kms_key, self._tags(range_id), create, kind),
            factory,
        )

    def existing(self, range_id: int, kind: str, subjects: tuple[str, ...]) -> str:
        return self._owned_store(range_id).existing(self.name(range_id, kind, *subjects))

    def current(self, arn: str) -> str:
        return self.store.owned(kms_key=self.kms_key, tags={}).current(arn)

    def stage(self, arn: str, token: str, factory: Callable[[], str]) -> str:
        return self.store.owned(kms_key=self.kms_key, tags={}).stage(arn, token, factory)

    def promote(self, arn: str, token: str) -> None:
        self.store.owned(kms_key=self.kms_key, tags={}).promote(arn, token)

    def delete(self, range_id: int, kind: str, subjects: tuple[str, ...]) -> None:
        self.store.delete_all(
            OwnedSecretContext(self.name(range_id, kind, *subjects), self.kms_key, self._tags(range_id))
        )

    def host_ssh(self, range_id: int, instance_key: str, *, create: bool = True) -> tuple[str, str]:
        ref, value = self.ensure(
            range_id, "host-ssh", (instance_key,), lambda: generate_ssh_keypair()[0], create=create
        )
        return ref, derive_ssh_public_key(value)

    def host_identity(self, range_id: int, instance_key: str, *, create: bool = True) -> tuple[str, str]:
        """Persist the issued host key across create retries; it never leaves provisioning."""
        _, value = self.ensure(
            range_id, "host-identity", (instance_key,), lambda: json.dumps(generate_ssh_host_keypair()), create=create
        )
        keys = json.loads(value)
        if not isinstance(keys, list) or len(keys) != 2 or not all(isinstance(key, str) and key for key in keys):
            raise Ec2SecretError("EC2 host identity is invalid")
        return keys[0], keys[1]

    def _password(self, range_id: int, kind: str, subjects: tuple[str, ...], strength: str) -> tuple[str, str]:
        if strength not in _LENGTHS:
            raise Ec2SecretError("EC2 credential strength is invalid")
        return self.ensure(range_id, kind, subjects, lambda: new_password(strength))

    def account_password(self, range_id: int, instance_key: str, username: str, strength: str) -> tuple[str, str]:
        return self._password(range_id, "account-password", (instance_key, username), strength)

    def account_key(self, range_id: int, instance_key: str, username: str) -> tuple[str, str]:
        ref, value = self.ensure(range_id, "account-key", (instance_key, username), lambda: generate_ssh_keypair()[0])
        return ref, derive_ssh_public_key(value)

    def delete_account(self, range_id: int, instance_key: str, username: str, auth_method: str) -> None:
        if auth_method not in {"password", "key"}:
            raise Ec2SecretError("EC2 account authentication method is invalid")
        self.delete(range_id, f"account-{auth_method}", (instance_key, username))

    def domain_dsrm(self, range_id: int, domain_id: str) -> tuple[str, str]:
        return self._password(range_id, "domain-dsrm", (domain_id,), "strong")

    def domain_authority(self, range_id: int, domain_id: str, strength: str) -> tuple[str, str]:
        return self._password(range_id, "domain-authority", (domain_id,), strength)

    def domain_account(self, range_id: int, domain_id: str, account: str, strength: str) -> tuple[str, str]:
        return self._password(range_id, "domain-account", (domain_id, account), strength)

    def account_ops(self) -> RaesAccountCredentialOps:
        """Bind the existing provider-neutral account realizer to AWS storage."""
        from realization.guest.account_credentials import RaesAccountCredentialOps

        return RaesAccountCredentialOps(self.account_password, self.account_key, self.delete_account)

    def directory_ops(self) -> RaesDirectorySecretOps:
        """Bind the existing provider-neutral directory realizer to AWS storage."""
        from realization.guest.active_directory import RaesDirectorySecretOps

        return RaesDirectorySecretOps(
            self.domain_dsrm,
            self.domain_authority,
            self.domain_account,
            lambda rid, domain: self.delete(rid, "domain-dsrm", (domain,)),
            lambda rid, domain: self.delete(rid, "domain-authority", (domain,)),
            lambda rid, domain, account: self.delete(rid, "domain-account", (domain, account)),
        )
