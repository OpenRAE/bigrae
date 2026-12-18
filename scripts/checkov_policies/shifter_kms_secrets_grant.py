"""Portal Secrets Manager CMK decrypt grants (ADR-004-R10, #52).

ECS resolves task secrets with the execution role before the container starts.
A role that reads a Secrets Manager value encrypted with the portal CMK must
also hold ``kms:Decrypt`` on that CMK through Secrets Manager. Without it, the
task fails with ``AccessDeniedException``. Separately, ``kms:Decrypt`` on
``Resource = "*"`` must carry a ``kms:ViaService`` condition.

A grant counts only from an ``aws_iam_role_policy`` in the same file that is
attached to the same role. One statement must hold the action, the resource,
and the condition together. The policies apply to the provisioner IAM module,
the scope of the replaced checker.
"""

from __future__ import annotations

import re
from typing import Any

from shifter_terraform_source import (
    ResourceSource,
    SourcePolicy,
    attribute,
    blocks,
    bounded_values,
    grants_action,
    policy_document,
    resolve_action_locals,
    statements,
    values,
)

PORTAL_CMK_VAR_NAMES = ("secrets_manager_kms_key_arn", "secrets_kms_key_arn")
PORTAL_CMK_RESOURCES = frozenset({"*", *(f"${{var.{name}}}" for name in PORTAL_CMK_VAR_NAMES)})
REQUIRED_VIA_SERVICE_PREFIX = "secretsmanager."
REQUIRED_VIA_SERVICE_SUFFIX = ".amazonaws.com"
VIA_SERVICE = "kms:ViaService"
MODULE_DIRECTORY = "platform/terraform/modules/provisioner-iam"

# Pattern over one reference expression, not over Terraform source.
_ROLE_REFERENCE = re.compile(r"^\$\{aws_iam_role\.([A-Za-z0-9_]+)\.(?:id|name)\}$")


def grants(statement: dict[str, Any], action: str) -> bool:
    """Return whether an allow statement grants an action under IAM semantics."""
    if statement.get("Effect", "Allow") != "Allow":
        return False
    return grants_action(statement, action)


def _via_services(statement: dict[str, Any]) -> list[str]:
    """Return the exact AWS service endpoints that bound ``kms:ViaService``, or an empty list."""
    found = bounded_values(statement, VIA_SERVICE)
    if not all(service.endswith(REQUIRED_VIA_SERVICE_SUFFIX) for service in found):
        return []
    return found


def satisfies_portal_cmk_grant(statement: dict[str, Any]) -> bool:
    """Return whether one statement grants decrypt on the portal CMK through Secrets Manager."""
    return (
        grants(statement, "kms:Decrypt")
        and any(resource in PORTAL_CMK_RESOURCES for resource in values(statement, "Resource"))
        and any(
            service.startswith(REQUIRED_VIA_SERVICE_PREFIX) and service.endswith(REQUIRED_VIA_SERVICE_SUFFIX)
            for service in _via_services(statement)
        )
    )


def attached_role(body: dict[str, Any]) -> str | None:
    match = _ROLE_REFERENCE.match(str(attribute(body, "role", "")))
    return match.group(1) if match else None


class SecretReaderHasCmkGrant(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_60",
            name="Ensure a role that reads Secrets Manager can decrypt the portal CMK through Secrets Manager",
            resources=("aws_iam_role",),
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_in(MODULE_DIRECTORY)

    def violations(self, source: ResourceSource) -> list[str]:
        policies = [
            (name, body)
            for kind, name, body in blocks(source.file_definitions(), "resource")
            if kind == "aws_iam_role_policy" and attached_role(body) == source.name
        ]
        local = source.module_locals()
        documents = [(name, policy_document(attribute(body, "policy"))) for name, body in policies]
        documents = [
            (name, None if document is None else resolve_action_locals(document, local)) for name, document in documents
        ]
        unreadable = [name for name, document in documents if document is None]
        if unreadable:
            return [
                f"aws_iam_role_policy.{name} attached to aws_iam_role.{source.name} could not be read "
                "as an IAM policy document"
                for name in unreadable
            ]
        attached = [statement for _, document in documents if document for statement in statements(document)]
        if not any(grants(statement, "secretsmanager:GetSecretValue") for statement in attached):
            return []
        if any(satisfies_portal_cmk_grant(statement) for statement in attached):
            return []
        return [
            f"role aws_iam_role.{source.name} has an attached "
            "secretsmanager:GetSecretValue grant but no attached "
            "aws_iam_role_policy satisfies the portal Secrets "
            "Manager kms:Decrypt grant. Add a policy with Action "
            "containing kms:Decrypt, Resource set to "
            f"var.{PORTAL_CMK_VAR_NAMES[0]} or "
            f'var.{PORTAL_CMK_VAR_NAMES[1]} (preferred) or "*", '
            "and Condition StringEquals (or StringLike) "
            f'kms:ViaService = "{REQUIRED_VIA_SERVICE_PREFIX}<region>{REQUIRED_VIA_SERVICE_SUFFIX}". '
            "Without this grant, ECS task secrets injection and runtime "
            "fetch_runtime_secret calls fail with "
            '"Access to KMS is not allowed".'
        ]


class WildcardDecryptHasViaService(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_61",
            name="Ensure kms:Decrypt on all keys requires a kms:ViaService condition",
            resources=("aws_iam_role_policy",),
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_in(MODULE_DIRECTORY)

    def violations(self, source: ResourceSource) -> list[str]:
        found = source.policy_statements()
        if found is None:
            return [f"aws_iam_role_policy.{source.name} policy could not be read as an IAM policy document"]
        if any(
            grants(statement, "kms:Decrypt") and "*" in values(statement, "Resource") and not _via_services(statement)
            for statement in found
        ):
            return [
                f"aws_iam_role_policy.{source.name} grants kms:Decrypt "
                'on Resource="*" but has no StringEquals/StringLike '
                '"kms:ViaService" condition — unconditioned wildcard '
                "kms:Decrypt is too broad"
            ]
        return []


secret_reader_has_cmk_grant = SecretReaderHasCmkGrant()
wildcard_decrypt_has_via_service = WildcardDecryptHasViaService()
