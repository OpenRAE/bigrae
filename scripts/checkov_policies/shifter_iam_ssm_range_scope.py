"""SSM Parameter Store scope on range guest instance roles (#1178).

Every range guest shares the range instance role. An SSM parameter grant on that
role with a Resource that wildcards the environment or range segment lets one
guest read or change the credential namespace of every other range. Each
Resource of the grant must have the exact structure
``arn:aws:ssm:<region>:<account>:parameter/shifter/<env>/range/${var.range_id}/...``.
Any other text fails closed, so an expression that names ``range_id`` but does
not put it in the range segment fails. Policies of other roles are not in scope.
"""

from __future__ import annotations

import re
from typing import Any

from shifter_terraform_source import ResourceSource, SourcePolicy, action_matches, action_patterns, strings, values

# Text that identifies a policy of the range guest instance role.
ROLE_SUBSTRING = "range_instance"

_SSM_PARAMETER_ACTIONS: frozenset[str] = frozenset(
    {
        "ssm:putparameter",
        "ssm:getparameter",
        "ssm:getparameters",
        "ssm:getparametersbypath",
        "ssm:getparameterhistory",
        "ssm:deleteparameter",
        "ssm:deleteparameters",
        "ssm:labelparameterversion",
    }
)
# Patterns over IAM ARN text, not over Terraform source.
_ENV_WILDCARD = re.compile(r"parameter/shifter/\*/range")
_RANGE_SEGMENT = re.compile(r"parameter/shifter/[^/\"]+/range/([^\"]*)")
# A region or account segment is a literal or one plain reference, such as
# ${data.aws_region.current.name}. The environment segment is a literal name or
# ${var.environment}. The range segment is exactly ${var.range_id}, followed by
# an optional literal path that may end in one wildcard.
_REFERENCE = r"\$\{[A-Za-z_][\w.]*\}"
_RANGE_BOUND_ARN = re.compile(
    rf"arn:aws:ssm:(?:{_REFERENCE}|[a-z0-9-]+):(?:{_REFERENCE}|\d+):"
    r"parameter/shifter/(?:\$\{var\.environment\}|[A-Za-z0-9_-]+)/range/\$\{var\.range_id\}"
    r"(?:/[A-Za-z0-9_./-]*\*?)?"
)


def grants_ssm_parameter(action: str) -> bool:
    """Return whether an action, or an action pattern, grants a parameter action.

    The match follows IAM: it ignores case, and ``*`` and ``?`` are wildcards.
    """
    return any(action_matches(action, param) for param in _SSM_PARAMETER_ACTIONS)


def resource_violations(arn: str) -> list[str]:
    """Return why a parameter Resource crosses the range boundary."""
    if arn == "*":
        return [
            "SSM parameter grant on the range instance role must not "
            "use Resource=*; it covers every environment and range"
        ]
    found = []
    if _ENV_WILDCARD.search(arn):
        found.append(
            "SSM parameter grant on the range instance role must not "
            "wildcard the environment segment (parameter/shifter/*/range/...)"
        )
    segment = _RANGE_SEGMENT.search(arn)
    if segment is not None and "range_id" not in arn:
        after_range = segment.group(1)
        if after_range == "" or after_range.startswith("*"):
            found.append(
                "SSM parameter grant on the range instance role must be "
                "bound to a concrete range id (${var.range_id}); "
                "parameter/shifter/<env>/range/* crosses every range"
            )
    if not _RANGE_BOUND_ARN.fullmatch(arn):
        found.append(
            "SSM parameter grant on the range instance role must use the exact ARN "
            "arn:aws:ssm:<region>:<account>:parameter/shifter/<env>/range/${var.range_id}/..."
        )
    return found


def _statement_violations(statement: dict[str, Any]) -> list[str]:
    if not any(grants_ssm_parameter(action) for action in action_patterns(statement)):
        return []
    return [reason for resource in values(statement, "Resource") for reason in resource_violations(resource)]


class RangeInstanceSsmParameterScope(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_50",
            name="Ensure range guest role SSM parameter grants stay inside one range",
            resources=("aws_iam_policy", "aws_iam_role_policy"),
        )

    def applies(self, source: ResourceSource) -> bool:
        return ROLE_SUBSTRING in source.name or any(ROLE_SUBSTRING in text for text in strings(source.body))

    def violations(self, source: ResourceSource) -> list[str]:
        found = source.policy_statements()
        if found is None:
            return [f"aws_iam_*policy.{source.name} policy could not be read as an IAM policy document"]
        return [reason for statement in found for reason in _statement_violations(statement)]


range_instance_ssm_parameter_scope = RangeInstanceSsmParameterScope()
