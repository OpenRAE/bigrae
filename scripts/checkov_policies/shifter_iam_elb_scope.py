"""ELBv2 IAM scope of the provisioner GWLB policy and the EKS Load Balancer Controller.

These policies replace the retired ``check_tf_iam_elb_scope`` checker.

The engine provisioner creates and manages Gateway Load Balancer resources for
NGFW traffic steering. Mutable ELBv2 APIs must not stay on statements that can
target every load balancer, target group, or listener in the account:

- Existing-resource mutations are scoped to GWLB ARNs and require Shifter
  ownership resource tags.
- Create actions use the resource type that AWS authorizes and require Shifter
  ownership request tags.
- AddTags requires an ``elasticloadbalancing:CreateAction`` condition and the
  Shifter ownership request tags.
- The Describe APIs stay in one wildcard read-only statement.

The Load Balancer Controller policy keeps its VPC, cluster tag, security-group,
and exact WAF ACL scopes.

Action patterns match without case, and only ``*`` and ``?`` are wildcards, as
in IAM. A known action in any letter case counts as its canonical spelling. A
``NotAction`` element counts as the wildcard action ``*`` and a ``NotResource``
element counts as the wildcard resource ``*``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from shifter_terraform_source import (
    ResourceSource,
    SourcePolicy,
    action_matches,
    as_list,
    attribute,
    blocks,
    condition_values,
    is_expression,
    policy_document,
    requires_key,
    resolve_action_locals,
    statements,
    values,
)

POLICY_TYPES = ("aws_iam_policy", "aws_iam_role_policy")
ALL_RESOURCES = ("*",)
PROVISIONER_DIR = "platform/terraform/modules/provisioner-iam"
PROVISIONER_FILE = f"{PROVISIONER_DIR}/main.tf"
GWLB_POLICY = "gwlb"
LBC_FILE = "platform/terraform/modules/portal/eks/load_balancer_controller_iam.tf"
LBC_POLICY = "load_balancer_controller"

ELB = "elasticloadbalancing"
DESCRIBE_PREFIX = f"{ELB}:Describe"
MUTABLE_EXISTING_ELB_ACTIONS = frozenset(
    f"{ELB}:{action}"
    for action in (
        "DeleteLoadBalancer",
        "DeleteTargetGroup",
        "DeleteListener",
        "ModifyLoadBalancerAttributes",
        "ModifyTargetGroup",
        "ModifyTargetGroupAttributes",
        "SetSecurityGroups",
        "RegisterTargets",
        "DeregisterTargets",
        "RemoveTags",
    )
)
CREATE_LOAD_BALANCER = f"{ELB}:CreateLoadBalancer"
CREATE_TARGET_GROUP = f"{ELB}:CreateTargetGroup"
CREATE_LISTENER = f"{ELB}:CreateListener"
CREATE_ELB_ACTIONS = frozenset({CREATE_LOAD_BALANCER, CREATE_TARGET_GROUP, CREATE_LISTENER})
TAG_ON_CREATE_ELB_ACTIONS = frozenset({f"{ELB}:AddTags"})
ALL_MUTABLE_ELB_ACTIONS = MUTABLE_EXISTING_ELB_ACTIONS | CREATE_ELB_ACTIONS | TAG_ON_CREATE_ELB_ACTIONS
REQUIRED_DESCRIBE_ELB_ACTIONS = frozenset(
    f"{DESCRIBE_PREFIX}{name}"
    for name in (
        "LoadBalancers",
        "LoadBalancerAttributes",
        "TargetGroups",
        "TargetGroupAttributes",
        "TargetHealth",
        "Listeners",
        "ListenerAttributes",
        "Tags",
    )
)

GWLB_RESOURCE_SNIPPETS = ("loadbalancer/gwy/", "listener/gwy/", "targetgroup/")
EXISTING_RESOURCE_TAG_KEYS = (
    f"{ELB}:ResourceTag/shifter:system",
    f"{ELB}:ResourceTag/shifter:environment",
    f"{ELB}:ResourceTag/ManagedBy",
)
REQUEST_TAG_KEYS = (
    "aws:RequestTag/shifter:system",
    "aws:RequestTag/shifter:environment",
    "aws:RequestTag/ManagedBy",
)
CREATE_ACTION_CONDITION_KEY = f"{ELB}:CreateAction"


_LBC_ACCOUNT = "${var.aws_region}:${data.aws_caller_identity.current.account_id}"
LBC_ELB_ARN_PREFIX = f"arn:aws:elasticloadbalancing:{_LBC_ACCOUNT}"
LBC_SECURITY_GROUP_ARN = f"arn:aws:ec2:{_LBC_ACCOUNT}:security-group/*"
LBC_CLUSTER_VPC = "aws_vpc.this.arn"
LBC_CLUSTER_NAME = "var.cluster_name"
LBC_RESOURCE_CLUSTER_TAG = "aws:ResourceTag/elbv2.k8s.aws/cluster"
LBC_ROLE = 'aws_iam_role.workload["ingress"].id'
LBC_WAF_ACL = frozenset({"aws_wafv2_web_acl.ingress.arn"})
LBC_OWNED_ALB = frozenset({f"{LBC_ELB_ARN_PREFIX}:loadbalancer/app/${{var.cluster_name}}-platform/*"})
LBC_REQUIRED_ACTIONS = frozenset(
    {
        "ec2:CreateSecurityGroup",
        "ec2:DeleteSecurityGroup",
        CREATE_LOAD_BALANCER,
        CREATE_TARGET_GROUP,
        f"{ELB}:DeleteLoadBalancer",
        f"{ELB}:DeleteTargetGroup",
        f"{ELB}:ModifyListener",
        f"{ELB}:ModifyLoadBalancerAttributes",
        f"{ELB}:RegisterTargets",
        f"{ELB}:DeregisterTargets",
        f"{ELB}:SetWebAcl",
    }
)
# The complete reviewed Allow-action inventory of the controller policy. A
# grant of any other action, or a NotAction grant, fails (#2878).
LBC_ALLOWED_ACTIONS = frozenset(
    {
        # acm
        "acm:DescribeCertificate",
        "acm:ListCertificates",
        # ec2
        "ec2:AuthorizeSecurityGroupIngress",
        "ec2:CreateSecurityGroup",
        "ec2:CreateTags",
        "ec2:DeleteSecurityGroup",
        "ec2:DeleteTags",
        "ec2:DescribeAccountAttributes",
        "ec2:DescribeAddresses",
        "ec2:DescribeAvailabilityZones",
        "ec2:DescribeCoipPools",
        "ec2:DescribeInstances",
        "ec2:DescribeInternetGateways",
        "ec2:DescribeIpamPools",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DescribeRouteTables",
        "ec2:DescribeSecurityGroups",
        "ec2:DescribeSubnets",
        "ec2:DescribeTags",
        "ec2:DescribeVpcPeeringConnections",
        "ec2:DescribeVpcs",
        "ec2:GetCoipPoolUsage",
        "ec2:GetSecurityGroupsForVpc",
        "ec2:RevokeSecurityGroupIngress",
        # elasticloadbalancing
        f"{ELB}:AddListenerCertificates",
        f"{ELB}:AddTags",
        f"{ELB}:CreateListener",
        f"{ELB}:CreateLoadBalancer",
        f"{ELB}:CreateRule",
        f"{ELB}:CreateTargetGroup",
        f"{ELB}:DeleteListener",
        f"{ELB}:DeleteLoadBalancer",
        f"{ELB}:DeleteRule",
        f"{ELB}:DeleteTargetGroup",
        f"{ELB}:DeregisterTargets",
        f"{ELB}:DescribeCapacityReservation",
        f"{ELB}:DescribeListenerAttributes",
        f"{ELB}:DescribeListenerCertificates",
        f"{ELB}:DescribeListeners",
        f"{ELB}:DescribeLoadBalancerAttributes",
        f"{ELB}:DescribeLoadBalancers",
        f"{ELB}:DescribeRules",
        f"{ELB}:DescribeSSLPolicies",
        f"{ELB}:DescribeTags",
        f"{ELB}:DescribeTargetGroupAttributes",
        f"{ELB}:DescribeTargetGroups",
        f"{ELB}:DescribeTargetHealth",
        f"{ELB}:DescribeTrustStores",
        f"{ELB}:ModifyCapacityReservation",
        f"{ELB}:ModifyIpPools",
        f"{ELB}:ModifyListener",
        f"{ELB}:ModifyListenerAttributes",
        f"{ELB}:ModifyLoadBalancerAttributes",
        f"{ELB}:ModifyRule",
        f"{ELB}:ModifyTargetGroup",
        f"{ELB}:ModifyTargetGroupAttributes",
        f"{ELB}:RegisterTargets",
        f"{ELB}:RemoveListenerCertificates",
        f"{ELB}:RemoveTags",
        f"{ELB}:SetIpAddressType",
        f"{ELB}:SetRulePriorities",
        f"{ELB}:SetSecurityGroups",
        f"{ELB}:SetSubnets",
        f"{ELB}:SetWebAcl",
        # wafv2
        "wafv2:AssociateWebACL",
        "wafv2:DisassociateWebACL",
        "wafv2:GetWebACL",
        "wafv2:GetWebACLForResource",
    }
)
LBC_CREATE_SECURITY_GROUP = "ec2:CreateSecurityGroup"
LBC_SECURITY_GROUP_MUTATIONS = frozenset(
    {"ec2:AuthorizeSecurityGroupIngress", "ec2:DeleteSecurityGroup", "ec2:RevokeSecurityGroupIngress"}
)
LBC_WAF_MUTATIONS = frozenset({"wafv2:AssociateWebACL", "wafv2:DisassociateWebACL"})
# Each known action, keyed by its lower-case form, so that a grant in any letter
# case compares as the canonical spelling.
_KNOWN_ACTIONS = {
    action.lower(): action
    for action in (
        *ALL_MUTABLE_ELB_ACTIONS,
        *REQUIRED_DESCRIBE_ELB_ACTIONS,
        *LBC_REQUIRED_ACTIONS,
        *LBC_ALLOWED_ACTIONS,
        *LBC_SECURITY_GROUP_MUTATIONS,
        *LBC_WAF_MUTATIONS,
    )
}
# (reason snippet, condition key, exact value, accepted operators)
LBC_CONDITION_SCOPES = (
    (
        '"aws:RequestTag/elbv2.k8s.aws/cluster"=var.cluster_name',
        "aws:RequestTag/elbv2.k8s.aws/cluster",
        LBC_CLUSTER_NAME,
        ("StringEquals",),
    ),
    (
        '"aws:ResourceTag/elbv2.k8s.aws/cluster"=var.cluster_name',
        LBC_RESOURCE_CLUSTER_TAG,
        LBC_CLUSTER_NAME,
        ("StringEquals",),
    ),
    ('"ec2:Vpc"=aws_vpc.this.arn', "ec2:Vpc", LBC_CLUSTER_VPC, ("ArnEquals", "StringEquals")),
)


# Statement reading -----------------------------------------------------------


def _unwrap(text: str) -> str:
    """Return ``var.x`` for the whole-expression source text ``${var.x}``."""
    if text.startswith("${") and text.endswith("}") and "${" not in text[2:]:
        return text[2:-1]
    return text


def _canonical(action: str) -> str:
    return _KNOWN_ACTIONS.get(action.lower(), action)


def _is_describe(action: str) -> bool:
    return action.lower().startswith(DESCRIBE_PREFIX.lower())


def _granted_actions(statement: dict[str, Any]) -> set[str]:
    # An action that stays an expression can be any action, so it counts as ``*``.
    actions = {"*" if is_expression(item) else _canonical(item) for item in as_list(statement.get("Action"))}
    if "NotAction" in statement:
        actions.add("*")
    return actions


def _resources(statement: dict[str, Any]) -> set[str]:
    resources = {_unwrap(resource) for resource in values(statement, "Resource")}
    if "NotResource" in statement:
        resources.add("*")
    return resources


def _conditions(statement: dict[str, Any], key: str, operators: tuple[str, ...] = ("StringEquals",)) -> set[str]:
    return {_unwrap(value) for value in condition_values(statement, operators, key)}


def _matches(actions: Iterable[str], family: Iterable[str]) -> list[str]:
    """Return the action patterns that grant at least one member of the family."""
    members = tuple(family)
    return sorted({action for action in actions if any(action_matches(action, member) for member in members)})


def _service(action: str) -> str:
    return action.split(":", 1)[0]


def _document(source: ResourceSource) -> tuple[list[dict[str, Any]], list[str]]:
    """Return the readable statements and the fail-closed reasons of the policy."""
    label = f"{source.resource_type}.{source.name}"
    document = policy_document(attribute(source.body, "policy"))
    if document is None:
        return [], [f"{label} policy could not be read as a structured IAM document"]
    document = resolve_action_locals(document, source.module_locals())
    raw = as_list(document.get("Statement"))
    if any(not isinstance(item, dict) for item in raw):
        return statements(document), [f"{label} policy statement could not be read as a structured IAM statement"]
    return statements(document), []


def _has_resource(definitions: dict[str, Any], types: tuple[str, ...], name: str) -> dict[str, Any] | None:
    for block_type, block_name, body in blocks(definitions, "resource"):
        if block_type in types and block_name == name:
            return body
    return None


class _StatementPolicy(SourcePolicy):
    """A policy over the statements of one readable IAM policy document."""

    def violations(self, source: ResourceSource) -> list[str]:
        found, reasons = _document(source)
        return reasons + self.statement_violations(found)

    def statement_violations(self, found: list[dict[str, Any]]) -> list[str]:
        raise NotImplementedError


class _ProvisionerPolicy(_StatementPolicy):
    def applies(self, source: ResourceSource) -> bool:
        return source.is_in(PROVISIONER_DIR)


class _GwlbPolicy(_StatementPolicy):
    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(PROVISIONER_FILE) and source.name == GWLB_POLICY


class _ControllerPolicy(_StatementPolicy):
    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(LBC_FILE) and source.name == LBC_POLICY


def _mutable_actions(statement: dict[str, Any]) -> list[str]:
    return _matches(_granted_actions(statement), ALL_MUTABLE_ELB_ACTIONS)


def _describe_mixing(statement: dict[str, Any]) -> list[str]:
    if any(_is_describe(action) for action in _granted_actions(statement)):
        return ["Describe APIs must stay separate from mutable ELBv2 actions"]
    return []


# CKV_SHIFTER_100: GWLB mutable statements -------------------------------------


def _literal_action_violations(statement: dict[str, Any]) -> list[str]:
    entries = as_list(statement.get("Action")) + as_list(statement.get("NotAction"))
    if any(not isinstance(entry, str) or entry.startswith("${") for entry in entries):
        return ["IAM statement actions must be literal strings"]
    return []


def _gwlb_scope_violations(statement: dict[str, Any], mutable: list[str]) -> list[str]:
    reasons: list[str] = []
    wildcards = [action for action in mutable if any(char in action for char in "*?")]
    if wildcards:
        reasons.append(
            "mutable ELBv2 actions must be enumerated, "
            f"not granted through wildcard action patterns ({', '.join(wildcards)})"
        )
    resources = _resources(statement)
    if "*" in resources:
        reasons.append(f"mutable ELBv2 actions must not use Resource=* ({', '.join(mutable)})")
    covered = all(any(snippet in resource for resource in resources) for snippet in GWLB_RESOURCE_SNIPPETS)
    scoped = all(any(snippet in resource for snippet in GWLB_RESOURCE_SNIPPETS) for resource in resources - {"*"})
    if not (covered and scoped):
        reasons.append(
            "mutable ELBv2 actions must be scoped to GWLB ELBv2 ARNs (loadbalancer/gwy/, listener/gwy/, targetgroup/)"
        )
    return reasons


def _gwlb_condition_violations(statement: dict[str, Any]) -> list[str]:
    actions = _granted_actions(statement)
    families = (
        (MUTABLE_EXISTING_ELB_ACTIONS, EXISTING_RESOURCE_TAG_KEYS, "mutable ELBv2 actions on existing resources"),
        (CREATE_ELB_ACTIONS, REQUEST_TAG_KEYS, "ELBv2 create actions"),
        (TAG_ON_CREATE_ELB_ACTIONS, REQUEST_TAG_KEYS, "ELBv2 AddTags"),
    )
    reasons = [
        f"{context} must require {key}"
        for family, keys, context in families
        if _matches(actions, family)
        for key in keys
        if not requires_key(statement, key)
    ]
    if _matches(actions, TAG_ON_CREATE_ELB_ACTIONS) and not requires_key(statement, CREATE_ACTION_CONDITION_KEY):
        reasons.append(f"ELBv2 AddTags must require {CREATE_ACTION_CONDITION_KEY} (creation-time-only tagging)")
    return reasons


def _gwlb_statement_violations(statement: dict[str, Any]) -> list[str]:
    reasons = _literal_action_violations(statement)
    mutable = _mutable_actions(statement)
    if not mutable:
        return reasons
    return (
        reasons
        + _gwlb_scope_violations(statement, mutable)
        + _describe_mixing(statement)
        + _gwlb_condition_violations(statement)
    )


class GwlbMutableStatementScope(_ProvisionerPolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_100",
            name="Ensure provisioner GWLB mutable ELBv2 statements are enumerated, ARN-scoped, and tag-conditioned",
            resources=POLICY_TYPES,
        )

    def statement_violations(self, found: list[dict[str, Any]]) -> list[str]:
        return [reason for statement in found for reason in _gwlb_statement_violations(statement)]


# CKV_SHIFTER_102: Describe contract --------------------------------------------


class GwlbDescribeContract(_GwlbPolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_102",
            name="Ensure the provisioner GWLB policy keeps exactly one wildcard ELBv2 Describe statement",
            resources=POLICY_TYPES,
        )

    def statement_violations(self, found: list[dict[str, Any]]) -> list[str]:
        candidates = [
            statement for statement in found if any(_is_describe(action) for action in _granted_actions(statement))
        ]
        if len(candidates) != 1:
            return ["ELBv2 describe policy contract requires exactly one explicit read-only statement"]
        actions = _granted_actions(candidates[0])
        reasons = []
        missing = sorted(REQUIRED_DESCRIBE_ELB_ACTIONS - actions)
        if missing:
            reasons.append("ELBv2 describe policy contract is missing required actions: " + ", ".join(missing))
        unexpected = sorted(actions - REQUIRED_DESCRIBE_ELB_ACTIONS)
        if unexpected:
            reasons.append("ELBv2 describe policy contract contains unapproved actions: " + ", ".join(unexpected))
        if _resources(candidates[0]) != {"*"}:
            reasons.append("ELBv2 describe policy contract must use Resource=*")
        return reasons


# CKV_SHIFTER_104: GWLB policy presence -----------------------------------------


class GwlbPolicyPresent(SourcePolicy):
    file_contract = True

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_104",
            name="Ensure the provisioner IAM module defines the GWLB ELBv2 policy",
            resources=ALL_RESOURCES,
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(PROVISIONER_FILE)

    def violations(self, source: ResourceSource) -> list[str]:
        if _has_resource(source.file_definitions(), POLICY_TYPES, GWLB_POLICY) is None:
            return [f"aws_iam_policy.{GWLB_POLICY} is required"]
        return []


# CKV_SHIFTER_106: Load Balancer Controller policy presence ---------------------


class ControllerPolicyPresent(SourcePolicy):
    file_contract = True

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_106",
            name="Ensure the EKS module defines the Load Balancer Controller IAM policy",
            resources=ALL_RESOURCES,
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(LBC_FILE)

    def violations(self, source: ResourceSource) -> list[str]:
        if _has_resource(source.file_definitions(), POLICY_TYPES, LBC_POLICY) is None:
            return [f"Load Balancer Controller requires aws_iam_role_policy.{LBC_POLICY}"]
        return []


# CKV_SHIFTER_107: Load Balancer Controller reviewed inventory and scope --------


def _condition_scope_holds(found: list[dict[str, Any]], key: str, value: str, operators: tuple[str, ...]) -> bool:
    """Return whether the key occurs and every occurrence is the exact value under an accepted operator."""
    occurrences = [
        (operator, block[key])
        for statement in found
        if isinstance(statement.get("Condition"), dict)
        for operator, block in statement["Condition"].items()
        if isinstance(block, dict) and key in block
    ]
    return bool(occurrences) and all(
        operator in operators and {_unwrap(str(item)) for item in as_list(raw)} == {value}
        for operator, raw in occurrences
    )


def _elb_arns_scoped(found: list[dict[str, Any]]) -> bool:
    arns = [resource for statement in found for resource in _resources(statement) if f":{ELB}:" in resource]
    return bool(arns) and all(arn.startswith(LBC_ELB_ARN_PREFIX + ":") for arn in arns)


def _forbidden_action(action: str) -> bool:
    service = _service(action)
    elb_wildcard = any(char in action for char in "*?") and action_matches(service, ELB)
    return elb_wildcard or action_matches(service, "iam")


def _controller_scope_violations(source: ResourceSource, found: list[dict[str, Any]]) -> list[str]:
    snippets = [
        snippet
        for snippet, key, value, ops in LBC_CONDITION_SCOPES
        if not _condition_scope_holds(found, key, value, ops)
    ]
    if _unwrap(str(attribute(source.body, "role", ""))) != LBC_ROLE:
        snippets.insert(0, f"role={LBC_ROLE}")
    if not _elb_arns_scoped(found):
        snippets.append(LBC_ELB_ARN_PREFIX)
    return [f"Load Balancer Controller policy must retain exact scope: {snippet}" for snippet in snippets]


class ControllerReviewedScope(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_107",
            name="Ensure the Load Balancer Controller policy keeps its reviewed actions and exact scope",
            resources=POLICY_TYPES,
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(LBC_FILE) and source.name == LBC_POLICY

    def violations(self, source: ResourceSource) -> list[str]:
        found, reasons = _document(source)
        allowed = {
            action
            for statement in found
            if statement.get("Effect") == "Allow"
            for action in _granted_actions(statement)
        }
        missing = sorted(LBC_REQUIRED_ACTIONS - allowed)
        if missing:
            reasons.append("Load Balancer Controller policy is missing reviewed actions: " + ", ".join(missing))
        extra = sorted(allowed - LBC_ALLOWED_ACTIONS)
        if extra:
            reasons.append(
                "Load Balancer Controller policy grants actions outside its reviewed inventory: " + ", ".join(extra)
            )
        reasons += _controller_scope_violations(source, found)
        if any(_forbidden_action(action) for statement in found for action in _granted_actions(statement)):
            reasons.append("Load Balancer Controller policy must not grant ELB wildcards or IAM actions")
        return reasons


# CKV_SHIFTER_108: Load Balancer Controller security-group creation -------------


class ControllerSecurityGroupCreation(_ControllerPolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_108",
            name="Ensure Load Balancer Controller security-group creation is isolated and scoped to the cluster VPC",
            resources=POLICY_TYPES,
        )

    def statement_violations(self, found: list[dict[str, Any]]) -> list[str]:
        create = [s for s in found if _matches(_granted_actions(s), (LBC_CREATE_SECURITY_GROUP,))]
        if len(create) != 1:
            return ["Load Balancer Controller must isolate security-group creation"]
        statement = create[0]
        reasons = []
        if _granted_actions(statement) != {LBC_CREATE_SECURITY_GROUP}:
            reasons.append("security-group creation must not share a statement with rule mutation")
        resources = _resources(statement)
        if LBC_CLUSTER_VPC not in resources or resources - {LBC_CLUSTER_VPC, LBC_SECURITY_GROUP_ARN, "*"}:
            reasons.append("security-group creation must be scoped to the exact cluster VPC ARN")
        if LBC_SECURITY_GROUP_ARN not in resources:
            reasons.append("security-group creation must be scoped to account/region security-group ARNs")
        if "*" in resources:
            reasons.append("security-group creation must not use Resource=*")
        return reasons


# CKV_SHIFTER_109: Load Balancer Controller security-group mutations ------------


def _security_group_mutation_violations(statement: dict[str, Any]) -> list[str]:
    reasons = []
    if _resources(statement) != {LBC_SECURITY_GROUP_ARN}:
        reasons.append("security-group mutations must target only account-and-region security-group ARNs")
    if _conditions(statement, "ec2:Vpc", ("ArnEquals", "StringEquals")) != {LBC_CLUSTER_VPC}:
        reasons.append("security-group mutations must require the exact cluster VPC")
    if _conditions(statement, LBC_RESOURCE_CLUSTER_TAG) != {LBC_CLUSTER_NAME}:
        reasons.append("security-group mutations must require the exact cluster resource tag")
    return reasons


class ControllerSecurityGroupMutations(_ControllerPolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_109",
            name="Ensure Load Balancer Controller security-group mutations require the cluster VPC and owner tag",
            resources=POLICY_TYPES,
        )

    def statement_violations(self, found: list[dict[str, Any]]) -> list[str]:
        mutations = [s for s in found if _matches(_granted_actions(s), LBC_SECURITY_GROUP_MUTATIONS)]
        covered = set().union(*(_granted_actions(s) for s in mutations))
        reasons = []
        if not covered >= LBC_SECURITY_GROUP_MUTATIONS:
            reasons.append("Load Balancer Controller is missing owned security-group mutations")
        return reasons + [reason for s in mutations for reason in _security_group_mutation_violations(s)]


# CKV_SHIFTER_110: Load Balancer Controller WAF association ---------------------


class ControllerWafAssociation(_ControllerPolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_110",
            name="Ensure Load Balancer Controller WAF mutations target only the module ACL and cluster-owned ALBs",
            resources=POLICY_TYPES,
        )

    def statement_violations(self, found: list[dict[str, Any]]) -> list[str]:
        allowed = (LBC_WAF_ACL, LBC_OWNED_ALB)
        reasons = []
        for action in sorted(LBC_WAF_MUTATIONS):
            granting = [frozenset(_resources(s)) for s in found if _matches(_granted_actions(s), (action,))]
            if not all(scope in allowed for scope in granting) or not all(scope in granting for scope in allowed):
                reasons.append(f"{action} must be split across the exact module WAF ACL and cluster-owned ALBs")
        return reasons


# CKV_SHIFTER_111: Load Balancer Controller ELBv2 mutation resources ------------


def _mutable_controller_action(action: str) -> bool:
    if action in (CREATE_LOAD_BALANCER, CREATE_TARGET_GROUP) or _is_describe(action):
        return False
    return action_matches(_service(action), ELB)


class ControllerMutationResources(_ControllerPolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_111",
            name="Ensure Load Balancer Controller ELBv2 mutations do not use Resource=*",
            resources=POLICY_TYPES,
        )

    def statement_violations(self, found: list[dict[str, Any]]) -> list[str]:
        for statement in found:
            mutable = any(_mutable_controller_action(action) for action in _granted_actions(statement))
            if mutable and "*" in _resources(statement):
                return ["Load Balancer Controller mutations must not use Resource=*"]
        return []


gwlb_mutable_statement_scope = GwlbMutableStatementScope()
gwlb_describe_contract = GwlbDescribeContract()
gwlb_policy_present = GwlbPolicyPresent()
controller_policy_present = ControllerPolicyPresent()
controller_reviewed_scope = ControllerReviewedScope()
controller_security_group_creation = ControllerSecurityGroupCreation()
controller_security_group_mutations = ControllerSecurityGroupMutations()
controller_waf_association = ControllerWafAssociation()
controller_mutation_resources = ControllerMutationResources()
