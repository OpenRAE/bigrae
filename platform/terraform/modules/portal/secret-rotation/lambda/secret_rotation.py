"""Secrets Manager rotation for generated platform secrets (#3032).

The function follows the four documented Secrets Manager rotation steps. Each
secret has a fixed strategy in ``SECRET_STRATEGIES`` (secret ARN to strategy),
so a principal that can start a rotation cannot choose another strategy:

* ``django-staged``: the Django signing key. The staged key becomes the
  signing key, a new key is staged, and the old signing key stays a fallback.
  Pods that start before and after a rotation accept each other's signatures.
  The field encryption key and every other field are kept unchanged.
* ``hex``: a random hex value with the length of the current value.
* ``password``: a random password from the Secrets Manager generator, limited
  to characters that are safe in PowerShell and shell strings.

The function never logs a secret value. It uses only boto3 and the standard
library.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from typing import Any

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_DJANGO_KEY_LENGTH = 64
_DJANGO_KEY_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_MAX_FALLBACKS = 5
_PASSWORD_LENGTH = 24
# Punctuation that a password must not hold: quotes, the escape and variable
# characters of PowerShell and POSIX shells, and path separators.
_PASSWORD_EXCLUDED = "\"'`$\\/|&;<>(){}[]:,.?~"
_STRATEGIES = frozenset({"django-staged", "hex", "password"})


class RotationError(RuntimeError):
    """A rotation step cannot complete."""


def _strategy(secret_arn: str) -> str:
    """Return the configured strategy for one secret, or refuse."""
    configured = json.loads(os.environ.get("SECRET_STRATEGIES", "{}"))
    strategy = configured.get(secret_arn)
    if strategy not in _STRATEGIES:
        raise RotationError("The secret has no configured rotation strategy")
    return strategy


def _django_key() -> str:
    """Return a new Django signing key."""
    return "".join(secrets.choice(_DJANGO_KEY_ALPHABET) for _ in range(_DJANGO_KEY_LENGTH))


def _next_django(current: dict[str, Any]) -> dict[str, Any]:
    """Promote the staged key, stage a new key, and keep the old signing key."""
    fallbacks = [key for key in current.get("django_secret_key_fallbacks", []) if isinstance(key, str) and key]
    if not fallbacks:
        raise RotationError("The Django secret has no staged key")
    staged, previous = fallbacks[0], fallbacks[1:]
    old_signing = current["django_secret_key"]
    retained = [key for key in [old_signing, *previous] if key != staged]
    return {
        **current,
        "django_secret_key": staged,
        "django_secret_key_fallbacks": [_django_key(), *retained][:_MAX_FALLBACKS],
    }


def _next_value(client: Any, strategy: str, current: str) -> str:
    """Return the pending secret string for one strategy."""
    if strategy == "django-staged":
        return json.dumps(_next_django(json.loads(current)))
    if strategy == "hex":
        if not current or len(current) % 2:
            raise RotationError("The current hex value has an invalid length")
        return secrets.token_hex(len(current) // 2)
    return client.get_random_password(
        PasswordLength=_PASSWORD_LENGTH,
        ExcludeCharacters=_PASSWORD_EXCLUDED,
        RequireEachIncludedType=True,
    )["RandomPassword"]


def _test_value(strategy: str, value: str) -> None:
    """Refuse a pending value with the wrong shape."""
    if strategy == "django-staged":
        payload = json.loads(value)
        fallbacks = payload.get("django_secret_key_fallbacks")
        if not payload.get("django_secret_key") or not payload.get("field_encryption_key"):
            raise RotationError("The pending Django secret misses a required key")
        if not isinstance(fallbacks, list) or not fallbacks or len(fallbacks) > _MAX_FALLBACKS:
            raise RotationError("The pending Django secret has an invalid fallback list")
    elif strategy == "hex":
        int(value, 16)
    elif len(value) < _PASSWORD_LENGTH:
        raise RotationError("The pending password is too short")


def _create(client: Any, arn: str, token: str, strategy: str) -> None:
    """Write the pending version once for this rotation token."""
    try:
        client.get_secret_value(SecretId=arn, VersionId=token, VersionStage="AWSPENDING")
        return
    except client.exceptions.ResourceNotFoundException:
        pass
    current = client.get_secret_value(SecretId=arn, VersionStage="AWSCURRENT")["SecretString"]
    client.put_secret_value(
        SecretId=arn,
        ClientRequestToken=token,
        SecretString=_next_value(client, strategy, current),
        VersionStages=["AWSPENDING"],
    )


def _finish(client: Any, arn: str, token: str, versions: dict[str, list[str]]) -> None:
    """Move AWSCURRENT to the pending version."""
    current_version = next((version for version, stages in versions.items() if "AWSCURRENT" in stages), None)
    if current_version == token:
        return
    client.update_secret_version_stage(
        SecretId=arn,
        VersionStage="AWSCURRENT",
        MoveToVersionId=token,
        RemoveFromVersionId=current_version,
    )


def handler(event: dict[str, str], context: object) -> None:  # noqa: ARG001 - Lambda signature
    """Run one Secrets Manager rotation step."""
    arn, token, step = event["SecretId"], event["ClientRequestToken"], event["Step"]
    strategy = _strategy(arn)
    client = boto3.client("secretsmanager")
    metadata = client.describe_secret(SecretId=arn)
    if not metadata.get("RotationEnabled"):
        raise RotationError("Rotation is not enabled for the secret")
    versions = metadata.get("VersionIdsToStages", {})
    if token not in versions:
        raise RotationError("The rotation token has no secret version")
    if "AWSCURRENT" in versions[token] and step != "finishSecret":
        return
    if step == "createSecret":
        _create(client, arn, token, strategy)
    elif step == "setSecret":
        return
    elif step == "testSecret":
        pending = client.get_secret_value(SecretId=arn, VersionId=token, VersionStage="AWSPENDING")["SecretString"]
        _test_value(strategy, pending)
    elif step == "finishSecret":
        _finish(client, arn, token, versions)
    else:
        raise RotationError("Unknown rotation step")
    logger.info("Rotation step %s completed with strategy %s", step, strategy)
