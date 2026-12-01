"""Refresh rotated platform credentials and restart their consumers on AWS (#3032).

Platform pods read their secrets once at startup. Each rotation keeps the
previous value valid for one rotation period. This daily Job therefore copies
the current Guacamole database login and JSON-auth key into the
``guacamole-runtime`` Kubernetes Secret, then restarts the named Deployments.
Each restarted pod reads the current values of every rotated secret: the Django
keys, the Cognito client, the Redis AUTH token, and the Guacamole values.

Its Kubernetes Role allows only ``patch`` on that Secret and the named
Deployments, and an admission policy limits each Deployment patch to the
restart annotation. Its IAM role reads only the two Guacamole secrets. It never
logs or returns a credential.

Usage: ``python -m shared.cloud.platform_credential_refresh`` with
``GUACAMOLE_DB_SECRET_ARN``, ``GUACAMOLE_JSON_AUTH_SECRET_ARN``,
``PLATFORM_CREDENTIAL_REFRESH_DEPLOYMENTS`` (JSON list), and ``AWS_REGION``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

NAMESPACE = "shifter-platform"
# Kubernetes Secret object name, not a credential value (a Bandit B105 false positive).
RUNTIME_SECRET = "guacamole-runtime"  # nosec:B105
RESTART_ANNOTATION = "shifter.dev/platform-credentials-refreshed-at"
_LOGIN = re.compile(r"[a-z][a-z0-9_]{0,62}", flags=re.ASCII)
_HEX_KEY = re.compile(r"[0-9a-f]{32,128}", flags=re.ASCII)
_DEPLOYMENT = re.compile(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?", flags=re.ASCII)
_SECRET_ARN = re.compile(r"arn:aws:secretsmanager:[a-z0-9-]+:\d{12}:secret:[A-Za-z0-9/_+=.@-]+", flags=re.ASCII)


class RefreshError(RuntimeError):
    """A bounded refresh failure without credential or provider detail."""


class SecretReader(Protocol):
    """The Secrets Manager read that the refresh uses."""

    def get_secret_value(self, **request: str) -> Mapping[str, Any]:
        """Return one secret version; ``request`` holds the ``SecretId`` keyword."""


class SecretPatcher(Protocol):
    """The Kubernetes core operation that the refresh uses."""

    def patch_namespaced_secret(self, name: str, namespace: str, body: Mapping[str, object]) -> object:
        """Patch one named Secret."""


class DeploymentPatcher(Protocol):
    """The Kubernetes apps operation that the refresh uses."""

    def patch_namespaced_deployment(self, name: str, namespace: str, body: Mapping[str, object]) -> object:
        """Patch one named Deployment."""


def parse_arn(raw: str) -> str:
    """Return one validated Secrets Manager ARN."""
    if not isinstance(raw, str) or not _SECRET_ARN.fullmatch(raw):
        raise RefreshError("A secret reference is invalid")
    return raw


def parse_deployments(raw: str) -> list[str]:
    """Return the validated, non-empty list of Deployments to restart."""
    try:
        names = json.loads(raw)
    except (TypeError, ValueError):
        raise RefreshError("The Deployment list is invalid") from None
    if (
        not isinstance(names, list)
        or not names
        or not all(isinstance(name, str) and _DEPLOYMENT.fullmatch(name) for name in names)
        or len(set(names)) != len(names)
    ):
        raise RefreshError("The Deployment list is invalid")
    return names


def _secret_string(secrets: SecretReader, arn: str) -> str:
    """Read one current secret string; provider text never escapes."""
    try:
        return str(secrets.get_secret_value(SecretId=arn)["SecretString"])
    except (ClientError, BotoCoreError, KeyError, TypeError):
        raise RefreshError("A platform credential is unavailable") from None


def runtime_values(secrets: SecretReader, database_arn: str, json_auth_arn: str) -> dict[str, str]:
    """Read and validate the Guacamole login and the JSON-auth key."""
    try:
        login = json.loads(_secret_string(secrets, database_arn))
    except ValueError:
        raise RefreshError("The Guacamole login has an unexpected shape") from None
    username = login.get("username") if isinstance(login, dict) else None
    password = login.get("password") if isinstance(login, dict) else None
    if (
        not isinstance(username, str)
        or not _LOGIN.fullmatch(username)
        or not isinstance(password, str)
        or not password
        or any(character.isspace() for character in password)
    ):
        raise RefreshError("The Guacamole login has an unexpected shape")
    json_key = _secret_string(secrets, json_auth_arn)
    if not _HEX_KEY.fullmatch(json_key):
        raise RefreshError("The JSON-auth key has an unexpected shape")
    return {"POSTGRESQL_USER": username, "POSTGRESQL_PASSWORD": password, "JSON_SECRET_KEY": json_key}


@dataclass(frozen=True)
class RefreshTarget:
    """The two rotated secrets and the Deployments that read them at start."""

    database_arn: str
    json_auth_arn: str
    deployments: Sequence[str]


def refresh(
    secrets: SecretReader,
    core: SecretPatcher,
    apps: DeploymentPatcher,
    target: RefreshTarget,
    *,
    now: str,
    api_errors: tuple[type[Exception], ...],
) -> None:
    """Validate every value first, then patch the Secret and restart the Deployments.

    ``api_errors`` are the Kubernetes client's request and transport errors.
    """
    values = runtime_values(secrets, target.database_arn, target.json_auth_arn)
    restart = {"spec": {"template": {"metadata": {"annotations": {RESTART_ANNOTATION: now}}}}}
    failures: tuple[type[Exception], ...] = (*api_errors, OSError)
    try:
        core.patch_namespaced_secret(RUNTIME_SECRET, NAMESPACE, {"stringData": values})
        for name in target.deployments:
            apps.patch_namespaced_deployment(name, NAMESPACE, restart)
    except failures:
        raise RefreshError("Platform credential publication failed") from None


def main() -> int:
    """Run one refresh with the native SDK credential chain and in-cluster RBAC."""
    import boto3
    from kubernetes import client, config
    from kubernetes.client.exceptions import OpenApiException
    from kubernetes.config import ConfigException
    from urllib3.exceptions import HTTPError

    try:
        target = RefreshTarget(
            database_arn=parse_arn(os.environ.get("GUACAMOLE_DB_SECRET_ARN", "")),
            json_auth_arn=parse_arn(os.environ.get("GUACAMOLE_JSON_AUTH_SECRET_ARN", "")),
            deployments=parse_deployments(os.environ.get("PLATFORM_CREDENTIAL_REFRESH_DEPLOYMENTS", "")),
        )
        config.load_incluster_config()
        refresh(
            boto3.client("secretsmanager", region_name=os.environ["AWS_REGION"]),
            client.CoreV1Api(),
            client.AppsV1Api(),
            target,
            now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            api_errors=(OpenApiException, HTTPError),
        )
    except RefreshError:
        # The error holds only bounded messages; ``from None`` drops provider detail.
        logger.exception("platform credential refresh failed")
        return 1
    except (ConfigException, BotoCoreError, KeyError):
        logger.error("platform credential refresh failed")
        return 1
    logger.info("platform credentials refreshed; consumers restarting")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
