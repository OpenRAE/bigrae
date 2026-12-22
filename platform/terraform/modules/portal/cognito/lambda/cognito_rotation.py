"""Secrets Manager rotation of the Cognito portal client secret (#159, #3032).

The function follows the four documented Secrets Manager rotation steps. A
Cognito app client holds up to two client secrets at a time
(``AddUserPoolClientSecret``). Each rotation removes the secret that is neither
current nor new, adds a new secret, and stages it in the OIDC bundle. The
previous secret stays valid until the next rotation, so pods that started
before the rotation keep signing in. The client ID does not change.

The bundle keeps ``client_secret_id`` after the first rotation. Before it, the
client has one secret, which is the current one.

No secret value is logged. Pure boto3 and the standard library.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_REQUIRED_FIELDS = ("client_id", "client_secret", "user_pool_id", "domain", "issuer_url")


class RotationError(RuntimeError):
    """A rotation step cannot complete."""


def _bundle(sm: Any, arn: str, stage: str, token: str | None = None) -> dict[str, Any]:
    """Read and validate one version of the OIDC bundle."""
    arguments: dict[str, Any] = {"SecretId": arn, "VersionStage": stage}
    if token is not None:
        arguments["VersionId"] = token
    bundle = json.loads(sm.get_secret_value(**arguments)["SecretString"])
    if not isinstance(bundle, dict) or any(not bundle.get(field) for field in _REQUIRED_FIELDS):
        raise RotationError("The OIDC bundle has an unexpected structure")
    return bundle


def _retire_unused_secret(cognito: Any, current: dict[str, Any]) -> None:
    """Delete a client secret that is not the current one, so a new one fits."""
    secrets = cognito.list_user_pool_client_secrets(UserPoolId=current["user_pool_id"], ClientId=current["client_id"])[
        "ClientSecrets"
    ]
    if len(secrets) < 2:
        return
    current_id = current.get("client_secret_id")
    if not current_id:
        raise RotationError("Two client secrets exist, but the bundle does not name the current one")
    secret_ids = {descriptor["ClientSecretId"] for descriptor in secrets}
    if current_id not in secret_ids:
        raise RotationError("The current client secret is not present in Cognito")
    for descriptor in secrets:
        if descriptor["ClientSecretId"] != current_id:
            cognito.delete_user_pool_client_secret(
                UserPoolId=current["user_pool_id"],
                ClientId=current["client_id"],
                ClientSecretId=descriptor["ClientSecretId"],
            )


def create_secret(sm: Any, cognito: Any, arn: str, token: str) -> None:
    """Add a new client secret and stage it once for this rotation token."""
    try:
        _bundle(sm, arn, "AWSPENDING", token)
        return
    except sm.exceptions.ResourceNotFoundException:
        pass
    current = _bundle(sm, arn, "AWSCURRENT")
    _retire_unused_secret(cognito, current)
    added = cognito.add_user_pool_client_secret(UserPoolId=current["user_pool_id"], ClientId=current["client_id"])[
        "ClientSecretDescriptor"
    ]
    pending = {
        **current,
        "client_secret": added["ClientSecretValue"],
        "client_secret_id": added["ClientSecretId"],
    }
    sm.put_secret_value(
        SecretId=arn, ClientRequestToken=token, SecretString=json.dumps(pending), VersionStages=["AWSPENDING"]
    )


def check_secret(sm: Any, cognito: Any, arn: str, token: str) -> None:
    """Confirm that the client holds the staged secret."""
    pending = _bundle(sm, arn, "AWSPENDING", token)
    current = _bundle(sm, arn, "AWSCURRENT")
    if (pending["client_id"], pending["user_pool_id"]) != (current["client_id"], current["user_pool_id"]):
        raise RotationError("The staged bundle changes the client")
    secrets = cognito.list_user_pool_client_secrets(UserPoolId=pending["user_pool_id"], ClientId=pending["client_id"])[
        "ClientSecrets"
    ]
    if pending.get("client_secret_id") not in {descriptor["ClientSecretId"] for descriptor in secrets}:
        raise RotationError("The client does not hold the staged secret")


def finish_secret(sm: Any, arn: str, token: str, versions: dict[str, list[str]]) -> None:
    """Move AWSCURRENT to the staged version."""
    current_version = next((version for version, stages in versions.items() if "AWSCURRENT" in stages), None)
    if current_version == token:
        return
    sm.update_secret_version_stage(
        SecretId=arn, VersionStage="AWSCURRENT", MoveToVersionId=token, RemoveFromVersionId=current_version
    )


def handler(event: dict[str, str], context: object) -> None:  # noqa: ARG001 - Lambda signature
    """Run one Secrets Manager rotation step."""
    arn, token, step = event["SecretId"], event["ClientRequestToken"], event["Step"]
    sm = boto3.client("secretsmanager")
    cognito = boto3.client("cognito-idp")
    metadata = sm.describe_secret(SecretId=arn)
    versions = metadata.get("VersionIdsToStages", {})
    if token not in versions:
        raise RotationError("The rotation token has no secret version")
    if "AWSCURRENT" in versions[token] and step != "finishSecret":
        return
    if step == "createSecret":
        create_secret(sm, cognito, arn, token)
    elif step == "setSecret":
        return
    elif step == "testSecret":
        check_secret(sm, cognito, arn, token)
    elif step == "finishSecret":
        finish_secret(sm, arn, token, versions)
    else:
        raise RotationError("Unknown rotation step")
    logger.info("Rotation step %s completed", step)
