"""EC2 instance lifecycle IAM scope of the engine provisioner (#1749, #1846).

The provisioner creates and manages range instances. Mutable instance lifecycle
actions must not stay in wildcard statements that can target every EC2 instance
in the account. The policies apply to the ``ec2_provisioning`` inline or
managed policy.

Action patterns match without case, and an ``Allow`` statement with
``NotAction`` counts as the action pattern ``*``, as IAM evaluates them.
"""

from __future__ import annotations

from typing import Any

from shifter_terraform_source import (
    ResourceSource,
    SourcePolicy,
    action_matches,
    action_patterns,
    requires_key,
    values,
)

POLICY_NAME = "ec2_provisioning"

MUTABLE_INSTANCE_ACTIONS: frozenset[str] = frozenset(
    {
        "ec2:ModifyInstanceAttribute",
        "ec2:ModifyInstanceMetadataOptions",
        "ec2:StartInstances",
        "ec2:StopInstances",
        "ec2:TerminateInstances",
    }
)
REQUIRED_RESOURCE = "arn:aws:ec2:${local.region}:${local.account_id}:instance/*"
REQUIRED_TAG_KEYS: tuple[str, ...] = (
    "ec2:ResourceTag/shifter:system",
    "ec2:ResourceTag/shifter:environment",
    "ec2:ResourceTag/ManagedBy",
)
UNREADABLE = f"aws_iam_*policy.{POLICY_NAME} policy could not be read as an IAM policy document"


def mutable_actions(statement: dict[str, Any]) -> list[str]:
    """Return the statement actions that grant a mutable lifecycle action."""
    return sorted(
        action
        for action in action_patterns(statement)
        if any(action_matches(action, mutable) for mutable in MUTABLE_INSTANCE_ACTIONS)
    )


class _LifecyclePolicy(SourcePolicy):
    def __init__(self, check_id: str, name: str) -> None:
        super().__init__(check_id=check_id, name=name, resources=("aws_iam_policy", "aws_iam_role_policy"))

    def applies(self, source: ResourceSource) -> bool:
        return source.name == POLICY_NAME

    def violations(self, source: ResourceSource) -> list[str]:
        found = source.policy_statements()
        if found is None:
            return [UNREADABLE]
        return [
            reason
            for statement in found
            if (actions := mutable_actions(statement))
            for reason in self.statement_violations(statement, actions)
        ]

    def statement_violations(self, statement: dict[str, Any], actions: list[str]) -> list[str]:
        raise NotImplementedError


class LifecycleActionsEnumerated(_LifecyclePolicy):
    def __init__(self) -> None:
        super().__init__("CKV_SHIFTER_30", "Ensure EC2 lifecycle IAM actions are enumerated, not wildcards")

    def statement_violations(self, statement: dict[str, Any], actions: list[str]) -> list[str]:
        wildcards = [action for action in actions if any(char in action for char in "*?")]
        if not wildcards:
            return []
        return [
            "mutable EC2 instance lifecycle actions must be enumerated, "
            f"not granted through wildcard action patterns ({', '.join(wildcards)})"
        ]


class LifecycleResourceScope(_LifecyclePolicy):
    def __init__(self) -> None:
        super().__init__("CKV_SHIFTER_31", "Ensure EC2 lifecycle IAM actions are scoped to instance ARNs")

    def statement_violations(self, statement: dict[str, Any], actions: list[str]) -> list[str]:
        resources = values(statement, "Resource")
        found = []
        if "*" in resources:
            found.append(f"mutable EC2 instance lifecycle actions must not use Resource=* ({', '.join(actions)})")
        if REQUIRED_RESOURCE not in resources:
            found.append("mutable EC2 instance lifecycle actions must be scoped to EC2 instance ARNs")
        return found


class LifecycleOwnershipTags(_LifecyclePolicy):
    def __init__(self) -> None:
        super().__init__("CKV_SHIFTER_32", "Ensure EC2 lifecycle IAM actions require Shifter ownership tags")

    def statement_violations(self, statement: dict[str, Any], actions: list[str]) -> list[str]:
        return [
            f"mutable EC2 instance lifecycle actions must require {tag_key} with the exact Shifter value"
            for tag_key in REQUIRED_TAG_KEYS
            if not requires_key(statement, tag_key)
        ]


class LifecycleSeparateFromDescribe(_LifecyclePolicy):
    def __init__(self) -> None:
        super().__init__("CKV_SHIFTER_33", "Ensure EC2 Describe actions stay out of lifecycle statements")

    def statement_violations(self, statement: dict[str, Any], actions: list[str]) -> list[str]:
        if not any(action.lower().startswith("ec2:describe") for action in action_patterns(statement)):
            return []
        return ["Describe APIs must stay separate from mutable lifecycle actions"]


actions_enumerated = LifecycleActionsEnumerated()
resource_scope = LifecycleResourceScope()
ownership_tags = LifecycleOwnershipTags()
separate_from_describe = LifecycleSeparateFromDescribe()
