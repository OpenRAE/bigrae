"""AWS Secrets Manager adapter implementing SecretsStore protocol (Django-free)."""

from __future__ import annotations

import base64
import logging
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import boto3
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError

from shared.contracts.cloud.exceptions import CloudSecretsError
from shared.contracts.log_sanitize import safe_log_fingerprint

if TYPE_CHECKING:
    from boto3.session import Session
    from botocore.config import Config

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OwnedSecretContext:
    """Exact name and ownership supplied by the credential domain."""

    name: str
    kms_key: str
    tags: dict[str, str]
    create: bool = True
    kind: str = ""


class AWSSecretsStore:
    """Secrets Manager implementation of SecretsStore protocol."""

    def __init__(
        self,
        client: BaseClient | None = None,
        *,
        region: str = "us-east-2",
        endpoint_url: str | None = None,
        config: Config | None = None,
    ) -> None:
        self._client = client
        self._region = region or "us-east-2"
        self._endpoint_url = endpoint_url or None
        self._config = config

    def _get_client(self) -> BaseClient:
        if self._client is not None:
            return self._client
        kwargs: dict[str, Any] = {
            "region_name": self._region,
            "endpoint_url": self._endpoint_url,
        }
        if self._config is not None:
            kwargs["config"] = self._config
        return boto3.client("secretsmanager", **kwargs)

    @classmethod
    @contextmanager
    def open(cls, session: Session, *, region: str, config: Config) -> Iterator[AWSSecretsStore]:
        """Own the bounded native client's lifetime, including failure exits."""
        client = session.client("secretsmanager", region_name=region, config=config)
        try:
            yield cls(client)
        finally:
            client.close()

    def owned(self, *, kms_key: str, tags: dict[str, str]) -> AWSOwnedSecretsStore:
        """Bind exact domain-owned metadata before any mutable credential effect."""
        return AWSOwnedSecretsStore(self._get_client(), kms_key=kms_key, tags=tags)

    def read_or_create(self, context: OwnedSecretContext, factory: Callable[[], str]) -> tuple[str, str]:
        """Read an owned winner, retaining atomic AWS creation and visibility waits."""
        return self.owned(kms_key=context.kms_key, tags=context.tags).ensure(
            context.name, factory, create=context.create, kind=context.kind
        )

    def delete_all(self, context: OwnedSecretContext) -> None:
        """Delete only the exact credential after proving its domain ownership."""
        self.owned(kms_key=context.kms_key, tags=context.tags).delete(context.name)

    def get_secret(self, secret_id: str) -> str:
        """Retrieve one pinned reference without reflecting provider diagnostics."""
        logger.debug("get_secret: secret_id_fp=%s", safe_log_fingerprint(secret_id))
        try:
            client = self._get_client()
            response: dict[str, Any] = client.get_secret_value(SecretId=secret_id)
            if "SecretString" in response:
                return response["SecretString"]
            return base64.b64decode(response["SecretBinary"]).decode("utf-8")
        except (ClientError, BotoCoreError, ValueError, KeyError) as e:
            code = e.response.get("Error", {}).get("Code") if isinstance(e, ClientError) else None
            logger.error(
                "get_secret: failed secret_id_fp=%s exc_type=%s code=%s",
                safe_log_fingerprint(secret_id),
                type(e).__name__,
                code,
                exc_info=False,
            )
            raise CloudSecretsError("Failed to retrieve secret") from None


# Secrets Manager is eventually consistent: a DescribeSecret/GetSecretValue issued
# immediately after a successful CreateSecret can return ResourceNotFoundException.
# A just-created secret is read back within this bounded window (~11.5s) before the
# absence is treated as real.
_READBACK_ATTEMPTS = 8
_READBACK_INITIAL_DELAY_SECONDS = 0.5
_READBACK_MAX_DELAY_SECONDS = 2.0
_PAYLOAD_UNAVAILABLE = "EC2 credential payload is unavailable"


class Ec2SecretError(RuntimeError):
    """Value-free credential error safe to report through the lifecycle boundary."""


def _until_visible[T](read: Callable[[], T]) -> T:
    """Read a just-created secret, tolerating Secrets Manager's read-after-write lag.

    Only ResourceNotFoundException is retried, and only within the bounded window;
    every other error (and a secret still absent after the window) propagates.
    """
    delay = _READBACK_INITIAL_DELAY_SECONDS
    for _ in range(_READBACK_ATTEMPTS - 1):
        try:
            return read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
        time.sleep(delay)
        delay = min(delay * 2, _READBACK_MAX_DELAY_SECONDS)
    return read()


class AWSOwnedSecretsStore:
    """Storage operations that require exact tags and deployment KMS ownership."""

    def __init__(self, client: BaseClient, *, kms_key: str, tags: dict[str, str]) -> None:
        self.client = client
        self.kms_key = kms_key
        self.tags = tags

    def _owned(self, name: str) -> str:
        row = self.client.describe_secret(SecretId=name)
        tags = {item["Key"]: item["Value"] for item in row.get("Tags", [])}
        arn = row.get("ARN")
        if (
            row.get("Name") != name
            or row.get("DeletedDate")
            or row.get("KmsKeyId") != self.kms_key
            or any(tags.get(key) != value for key, value in self.tags.items())
            or not isinstance(arn, str)
            or not re.fullmatch(
                r"arn:aws(?:-us-gov|-cn)?:secretsmanager:[a-z0-9-]+:\d{12}:secret:"
                + re.escape(name)
                + r"-[A-Za-z0-9]{6}",
                arn,
                flags=re.ASCII,
            )
        ):
            raise Ec2SecretError("EC2 credential ownership is unavailable")
        return arn

    def ensure(self, name: str, factory: Callable[[], str], *, create: bool = True, kind: str = "") -> tuple[str, str]:
        """Return the committed winner, including when concurrent creation wins."""
        try:
            try:
                arn = self._owned(name)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                    raise
                if not create:
                    raise Ec2SecretError("Existing EC2 guest management identity is unavailable") from None
                self._create(name, factory)
                created = True
                arn = _until_visible(lambda: self._owned(name))
            else:
                created = False
            value = _until_visible(lambda: self._current_value(arn)) if created else self._current_value(arn)
            if not isinstance(value, str) or not 1 <= len(value.encode()) <= 65536:
                raise Ec2SecretError(_PAYLOAD_UNAVAILABLE)
            return arn, value
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            logger.warning(
                "EC2 credential operation failed range_id=%s kind=%s code=%s",
                self.tags.get("shifter:range_id"),
                kind,
                code,
            )
            raise Ec2SecretError(f"EC2 credential operation failed ({code})") from None
        except BotoCoreError as exc:
            logger.warning(
                "EC2 credential operation failed range_id=%s kind=%s error_type=%s",
                self.tags.get("shifter:range_id"),
                kind,
                type(exc).__name__,
            )
            raise Ec2SecretError(f"EC2 credential operation failed ({type(exc).__name__})") from None

    def _current_value(self, arn: str) -> object:
        """Return the AWSCURRENT payload of an owned secret (validated by the caller)."""
        return self.client.get_secret_value(SecretId=arn, VersionStage="AWSCURRENT").get("SecretString")

    def _create(self, name: str, factory: Callable[[], str]) -> None:
        """Atomically create bounded credential bytes, accepting a concurrent winner."""
        value = factory()
        if not isinstance(value, str) or not 1 <= len(value.encode()) <= 65536:
            raise Ec2SecretError("EC2 credential payload is invalid") from None
        try:
            self.client.create_secret(
                Name=name,
                SecretString=value,
                KmsKeyId=self.kms_key,
                Tags=[{"Key": key, "Value": value} for key, value in self.tags.items()],
            )
        except ClientError as collision:
            if collision.response.get("Error", {}).get("Code") != "ResourceExistsException":
                raise

    def existing(self, name: str) -> str:
        """Return the ARN of one proven range-owned credential; rotation never creates one."""
        try:
            return self._owned(name)
        except ClientError as exc:
            raise Ec2SecretError(
                f"EC2 credential lookup failed ({exc.response.get('Error', {}).get('Code')})"
            ) from None
        except BotoCoreError as exc:
            raise Ec2SecretError(f"EC2 credential lookup failed ({type(exc).__name__})") from None

    def current(self, arn: str) -> str:
        """Return the AWSCURRENT value of one owned secret."""
        try:
            value = self._current_value(arn)
        except ClientError as exc:
            raise Ec2SecretError(f"EC2 credential read failed ({exc.response.get('Error', {}).get('Code')})") from None
        except BotoCoreError as exc:
            raise Ec2SecretError(f"EC2 credential read failed ({type(exc).__name__})") from None
        if not isinstance(value, str) or not 1 <= len(value.encode()) <= 65536:
            raise Ec2SecretError(_PAYLOAD_UNAVAILABLE)
        return value

    def stage(self, arn: str, token: str, factory: Callable[[], str]) -> str:
        """Return the pending value of one rotation, creating it once per token.

        A retry of the same rotation reads back the version that it staged, so
        the guest and the secret converge on one value.
        """
        try:
            versions = self.client.describe_secret(SecretId=arn).get("VersionIdsToStages", {})
            if token not in versions:
                value = factory()
                if not isinstance(value, str) or not 1 <= len(value.encode()) <= 65536:
                    raise Ec2SecretError("EC2 credential payload is invalid")
                self.client.put_secret_value(
                    SecretId=arn, ClientRequestToken=token, SecretString=value, VersionStages=["AWSPENDING"]
                )
            staged = _until_visible(
                lambda: self.client.get_secret_value(SecretId=arn, VersionId=token).get("SecretString")
            )
        except ClientError as exc:
            raise Ec2SecretError(
                f"EC2 credential staging failed ({exc.response.get('Error', {}).get('Code')})"
            ) from None
        except BotoCoreError as exc:
            raise Ec2SecretError(f"EC2 credential staging failed ({type(exc).__name__})") from None
        if not isinstance(staged, str) or not 1 <= len(staged.encode()) <= 65536:
            raise Ec2SecretError(_PAYLOAD_UNAVAILABLE)
        return staged

    def promote(self, arn: str, token: str) -> None:
        """Make the staged version current after the guest accepts it; idempotent."""
        try:
            versions = self.client.describe_secret(SecretId=arn).get("VersionIdsToStages", {})
            if token not in versions:
                raise Ec2SecretError("EC2 staged credential is unavailable")
            current = next((version for version, stages in versions.items() if "AWSCURRENT" in stages), None)
            if current != token:
                self.client.update_secret_version_stage(
                    SecretId=arn, VersionStage="AWSCURRENT", MoveToVersionId=token, RemoveFromVersionId=current
                )
            if "AWSPENDING" in versions[token]:
                self.client.update_secret_version_stage(
                    SecretId=arn, VersionStage="AWSPENDING", RemoveFromVersionId=token
                )
        except ClientError as exc:
            raise Ec2SecretError(
                f"EC2 credential promotion failed ({exc.response.get('Error', {}).get('Code')})"
            ) from None
        except BotoCoreError as exc:
            raise Ec2SecretError(f"EC2 credential promotion failed ({type(exc).__name__})") from None

    def delete(self, name: str) -> None:
        """Delete only a proven range-owned credential; absence is idempotent."""
        try:
            arn = self._owned(name)
            self.client.delete_secret(SecretId=arn, ForceDeleteWithoutRecovery=True)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code != "ResourceNotFoundException":
                raise Ec2SecretError(f"EC2 credential deletion failed ({code})") from None
        except BotoCoreError as exc:
            raise Ec2SecretError(f"EC2 credential deletion failed ({type(exc).__name__})") from None
