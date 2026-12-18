"""IAM naming seam, PassRole scope, and deploy-role guards.

These policies replace the retired ``check_tf_iam_role_naming`` checker. They
read the parsed Terraform source, never the rendered values.

- CKV_SHIFTER_200: IAM role and instance-profile names use ``iam_name_prefix``.
- CKV_SHIFTER_201: each ``iam:PassRole`` grant names a role namespace and a
  target service (ADR-004-R22, #2566).
- CKV_SHIFTER_203 to 207: deploy-role guards. They cover the attach allowlist
  and namespace, the attachment cap and policy size (#254), the EKS
  authorization boundary (#1826), and the CI role permissions boundary, which
  denies IAM on every resource with no carve-out (#253).

Action patterns match without case and through ``*`` or ``?``, and a
``NotAction`` grant names every action that it does not exclude, as in IAM.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shifter_terraform_source import (
    POSITIVE_STRING_OPERATORS,
    ResourceSource,
    SourcePolicy,
    action_matches,
    as_list,
    attribute,
    blocks,
    directory_locals,
    has_wildcard,
    is_expression,
    resolve_action_locals,
    strings,
)

IAM_MODULE_DIRS: tuple[str, ...] = (
    "platform/terraform/modules/portal/vpc",
    "platform/terraform/modules/portal/cognito",
    "platform/terraform/modules/portal/rds",
    "platform/terraform/modules/range/vpc",
    "platform/terraform/modules/provisioner-iam",
    "platform/terraform/modules/log-aggregation",
)
DEPLOY_ROLE_PATH = "platform/terraform/global/iam/deploy-role.tf"
ALL_RESOURCES = ("*",)

STATEMENT_KEYS = ("Action", "actions", "NotAction", "not_actions")
NAME_KEYS = ("name", "name_prefix")
LEGACY_PREFIX = "var.name_prefix"

# RDS does not set iam:PassedToService when it validates an enhanced-monitoring
# role. That grant is the only exception, and it names only those roles.
PASSROLE_NO_SERVICE_SUFFIX = "-rds-enhanced-monitoring"
SERVICE_PRINCIPAL_SUFFIX = ".amazonaws.com"

LEGACY_OIDC_PATTERNS = ("role/dev-portal-*", "role/prod-portal-*", "role/dev-range-*", "role/prod-range-*")
ATTACH_ALLOWLIST_POLICIES: tuple[str, ...] = (
    "AmazonSSMManagedInstanceCore",
    "AmazonECSTaskExecutionRolePolicy",
    "AWSLambdaBasicExecutionRole",
    "AmazonRDSEnhancedMonitoringRole",
    "AmazonEC2ContainerRegistryReadOnly",
    "AmazonEKSClusterPolicy",
    "AmazonEKSWorkerNodePolicy",
    "AmazonEKS_CNI_Policy",
    "AmazonEBSCSIDriverPolicy",
    "AmazonEFSCSIDriverPolicy",
)
_ACCOUNT_IAM = "arn:aws:iam::${data.aws_caller_identity.current.account_id}"
# The role namespaces that an iam:AttachRolePolicy grant may target.
ATTACH_ROLE_RESOURCES = frozenset(
    {
        f"{_ACCOUNT_IAM}:role/shifter-*",
        f"{_ACCOUNT_IAM}:role/${{var.environment}}-*",
        f"{_ACCOUNT_IAM}:role/shifter-${{var.environment}}-eks-*",
    }
)
# The closed set of AWS-managed policies, and the customer-managed policy
# namespaces, that an iam:AttachRolePolicy grant may attach.
ATTACH_AWS_MANAGED_ARNS = frozenset(
    f"arn:aws:iam::aws:policy/{path}"
    for path in (
        "AmazonSSMManagedInstanceCore",
        "service-role/AmazonECSTaskExecutionRolePolicy",
        "service-role/AWSLambdaBasicExecutionRole",
        "service-role/AmazonRDSEnhancedMonitoringRole",
        "AmazonEC2ContainerRegistryReadOnly",
        "AmazonEKSClusterPolicy",
        "AmazonEKSWorkerNodePolicy",
        "AmazonEKS_CNI_Policy",
        "service-role/AmazonEBSCSIDriverPolicy",
        "service-role/AmazonEFSCSIDriverPolicy",
    )
)
ATTACH_CUSTOMER_POLICY_ARNS = frozenset(
    {f"{_ACCOUNT_IAM}:policy/shifter-*", f"{_ACCOUNT_IAM}:policy/${{var.environment}}-*"}
)
# The closed set of role resources that an iam:PassRole grant may name: the
# Shifter and environment role namespaces, the RDS monitoring roles in them,
# the EKS roles of the environment, and the NGFW instance role input.
PASSROLE_RESOURCES = frozenset(
    {
        f"{_ACCOUNT_IAM}:role/shifter-*",
        f"{_ACCOUNT_IAM}:role/${{var.environment}}-*",
        f"{_ACCOUNT_IAM}:role/shifter-*-rds-enhanced-monitoring",
        f"{_ACCOUNT_IAM}:role/${{var.environment}}-*-rds-enhanced-monitoring",
        f"{_ACCOUNT_IAM}:role/shifter-${{var.environment}}-eks-*",
        "${compact(['${var.ngfw_instance_role_arn}'])}",
    }
)
POLICY_ARN_OPERATORS = frozenset({"ArnEquals", "ArnLike", "StringEquals", "StringLike"})
# AWS caps a role at 10 managed-policy attachments. The cap keeps headroom (#254).
OIDC_ATTACHMENT_CAP = 6
# AWS caps a customer-managed policy at 6,144 characters without whitespace.
# The guard measures the whitespace-stripped source text of the whole block,
# comments included. That is a conservative over-estimate of the rendered JSON.
OIDC_POLICY_DOC_LIMIT = 6144

# (token, where the token must occur in the EKS deploy policy)
EKS_DEPLOY_REQUIRED_TOKENS: tuple[tuple[str, str], ...] = (
    ("eks:CreateCluster", "scoped_action"),
    ("eks:CreateNodegroup", "scoped_action"),
    ("eks:CreateAddon", "scoped_action"),
    ("eks:CreateAccessEntry", "scoped_action"),
    ("eks:AssociateAccessPolicy", "scoped_action"),
    ("iam:CreateOpenIDConnectProvider", "scoped_action"),
    ("iam:UpdateOpenIDConnectProviderThumbprint", "scoped_action"),
    ("role/shifter-${var.environment}-eks-*", "resource"),
    ("oidc-provider/oidc.eks.${var.aws_region}.amazonaws.com/id/*", "resource"),
    ("iam:PassedToService", "condition_key"),
    ("eks.amazonaws.com", "passed_service"),
)
ADMINISTRATOR_ACCESS = "arn:aws:iam::aws:policy/AdministratorAccess"


# --- Target scope -------------------------------------------------------------


def _in_iam_module(source: ResourceSource) -> bool:
    return any(source.is_in(directory) for directory in IAM_MODULE_DIRS)


def _in_scope(source: ResourceSource) -> bool:
    """Return whether the retired checker scanned the source file."""
    return source.is_file(DEPLOY_ROLE_PATH) or _in_iam_module(source)


def _scope_files(source: ResourceSource) -> list[tuple[Path, dict[str, Any]]]:
    """Return the scanned files that share the source directory."""
    if source.is_file(DEPLOY_ROLE_PATH):
        return [(source.path, source.file_definitions())]
    return source.module_files() if _in_iam_module(source) else []


def _is_module_anchor(source: ResourceSource, files: list[tuple[Path, dict[str, Any]]]) -> bool:
    """Return whether the source is the first resource of the first file that has one."""
    for path, definitions in files:
        starts = [body.get("__start_line__", 0) for _, _, body in blocks(definitions, "resource")]
        if starts:
            return path == source.path and source.body.get("__start_line__") == min(starts)
    return False


# --- Policy statements --------------------------------------------------------


def _flat(value: Any) -> list[Any]:
    """Return the items of a value. HCL block attributes add one list level."""
    if isinstance(value, list):
        return [item for entry in value for item in _flat(entry)]
    return [] if value is None else [value]


def _is_literal(value: Any) -> bool:
    return isinstance(value, str) and "${" not in value


@dataclass(frozen=True)
class _Statement:
    """A policy statement in ``jsonencode`` form or ``aws_iam_policy_document`` block form."""

    body: dict[str, Any]

    def field(self, *keys: str) -> list[Any]:
        for key in keys:
            if key in self.body:
                return _flat(self.body[key])
        return []

    @property
    def sid(self) -> str:
        sids = self.field("Sid", "sid")
        return str(sids[0]) if sids else ""

    @property
    def actions(self) -> list[Any]:
        return self.field("Action", "actions")

    @property
    def resources(self) -> list[Any]:
        return self.field("Resource", "resources")

    def is_grant(self) -> bool:
        """Return whether the statement can allow. Only a literal Deny cannot."""
        return self.field("Effect", "effect") != ["Deny"]

    def has_action(self, action: str) -> bool:
        """Return whether the statement names an action under IAM semantics.

        An action pattern matches without case and through ``*`` or ``?``. A
        ``NotAction`` statement names every action that no literal ``NotAction``
        pattern excludes.
        """
        # An action that stays an expression can be any action.
        if any(is_expression(item) or action_matches(item, action) for item in self.actions):
            return True
        not_actions = self.field("NotAction", "not_actions")
        if not not_actions:
            return False
        return not any(_is_literal(item) and action_matches(item, action) for item in not_actions)

    def opaque_actions(self) -> list[str]:
        """Return the action values that are expressions, not literal actions."""
        return [str(item) for item in self.actions if not _is_literal(item)]

    def conditions(self) -> list[tuple[str, str, list[Any]]]:
        """Return ``(operator, key, values)`` for each condition of either form."""
        found: list[tuple[str, str, list[Any]]] = []
        block = self.body.get("Condition")
        if isinstance(block, dict):
            for operator, entries in block.items():
                if isinstance(entries, dict):
                    found += [(operator, key, _flat(value)) for key, value in entries.items()]
        for entry in _flat(self.body.get("condition")):
            if isinstance(entry, dict):
                test, variable = attribute(entry, "test"), attribute(entry, "variable")
                found.append((str(test), str(variable), _flat(entry.get("values"))))
        return found

    def condition_keys(self) -> set[str]:
        return {key for _, key, _ in self.conditions()}

    def condition_values(self, key: str) -> list[Any]:
        return [value for _, found, values in self.conditions() if found == key for value in values]

    def bounded_values(self, key: str) -> list[str]:
        """Return the values that bound a condition key, or an empty list.

        Only a positive string operator bounds a key, and only with literal
        values that have no wildcard. ``Null`` proves only that the key is
        present.
        """
        found = [
            value
            for operator, name, values in self.conditions()
            if name == key and operator in POSITIVE_STRING_OPERATORS
            for value in values
        ]
        if not found or any(not isinstance(value, str) or has_wildcard(value) for value in found):
            return []
        return found


@dataclass
class _Content:
    """Statements found in parsed definitions, and strings outside any statement."""

    statements: list[_Statement] = field(default_factory=list)
    loose: list[str] = field(default_factory=list)


def _json(text: str) -> Any:
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _collect(node: Any, content: _Content) -> None:
    """Find every statement in a parsed value, including JSON policy strings."""
    if isinstance(node, dict):
        if any(key in node for key in STATEMENT_KEYS):
            statement = _Statement(node)
            content.statements.append(statement)
            content.loose += statement.opaque_actions()
            return
        for value in node.values():
            _collect(value, content)
    elif isinstance(node, list):
        for item in node:
            _collect(item, content)
    elif isinstance(node, str):
        document = _json(node)
        if isinstance(document, dict | list):
            _collect(document, content)
        else:
            content.loose.append(node)


def _content(definitions: Any) -> _Content:
    content = _Content()
    _collect(definitions, content)
    return content


# The CI role permissions boundary caps the roles that it bounds and grants
# nothing. Its ``Action = "*"`` ceiling is not an identity grant, and
# CKV_SHIFTER_207 checks the boundary itself.
BOUNDARY_POLICY = ("aws_iam_policy", "ci_role_permissions_boundary")


def _grant_content(path: Path, definitions: dict[str, Any]) -> _Content:
    """Return the statements of a file that can grant, without the CI role boundary.

    Local references in actions resolve through the locals of the directory.
    """
    definitions = resolve_action_locals(definitions, directory_locals(path.parent))
    if not path.as_posix().endswith("/" + DEPLOY_ROLE_PATH):
        return _content(definitions)
    kept = [
        {kind: {name: body for name, body in named.items() if (kind, name) != BOUNDARY_POLICY}}
        for entry in as_list(definitions.get("resource"))
        if isinstance(entry, dict)
        for kind, named in entry.items()
        if isinstance(named, dict)
    ]
    return _content({**definitions, "resource": kept})


def _mentions(texts: list[str], token: str) -> bool:
    return any(token.lower() in text.lower() for text in texts)


# --- CKV_SHIFTER_200: IAM name seam -------------------------------------------


def _is_name_char(character: str) -> bool:
    return character.isalnum() or character in "_-"


def _references(expression: str, reference: str) -> bool:
    """Return whether an expression names a reference as a whole token."""
    start = expression.find(reference)
    while start >= 0:
        before = expression[start - 1] if start else ""
        end = start + len(reference)
        after = expression[end] if end < len(expression) else ""
        if not (_is_name_char(before) or before == ".") and not _is_name_char(after):
            return True
        start = expression.find(reference, start + 1)
    return False


def _names(node: Any) -> list[str]:
    """Return every name value of a block, nested blocks included."""
    if isinstance(node, list):
        return [name for item in node for name in _names(item)]
    if not isinstance(node, dict):
        return []
    found: list[str] = []
    for key, value in node.items():
        if key in NAME_KEYS:
            found += strings(value)
        found += _names(value)
    return found


def _uses_legacy_prefix(name: str) -> bool:
    return "${" in name and _references(name, LEGACY_PREFIX) and "iam_name_prefix" not in name


class IamNamePrefixSeam(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_200",
            name="Ensure deploy-managed IAM role and instance profile names use iam_name_prefix",
            resources=("aws_iam_role", "aws_iam_instance_profile"),
        )

    def applies(self, source: ResourceSource) -> bool:
        return _in_scope(source)

    def violations(self, source: ResourceSource) -> list[str]:
        if any(_uses_legacy_prefix(name) for name in _names(source.body)):
            return ["IAM resource name must use iam_name_prefix/local.iam_name_prefix, not var.name_prefix alone"]
        return []


# --- CKV_SHIFTER_201: PassRole scope ------------------------------------------


def _passrole_reasons(statement: _Statement) -> list[str]:
    """Return why an iam:PassRole grant is unscoped."""
    if not statement.has_action("iam:PassRole") or not statement.is_grant():
        return []
    resources = statement.resources
    if not resources or "*" in resources:
        return ["must name a role namespace, not a wildcard resource"]
    reasons = []
    if any(not isinstance(item, str) or item not in PASSROLE_RESOURCES for item in resources):
        reasons.append("must name only an approved role namespace or the NGFW instance role input")
    services = statement.bounded_values("iam:PassedToService")
    service_bound = bool(services) and all(service.endswith(SERVICE_PRINCIPAL_SUFFIX) for service in services)
    rds_monitoring = all(isinstance(item, str) and item.endswith(PASSROLE_NO_SERVICE_SUFFIX) for item in resources)
    if not service_bound and not rds_monitoring:
        reasons.append("must carry an iam:PassedToService condition with exact service principals")
    return reasons


def _passrole_file_reasons(path: Path, definitions: dict[str, Any]) -> list[str]:
    content = _grant_content(path, definitions)
    reasons = []
    for statement in content.statements:
        where = f"{path.name} statement {statement.sid}" if statement.sid else path.name
        reasons += [
            f"iam:PassRole grant {reason} (ADR-004-R22, #2566) in {where}" for reason in _passrole_reasons(statement)
        ]
    if _mentions(content.loose, "iam:PassRole"):
        reasons.append(
            f"iam:PassRole grant could not be read as a structured policy statement (ADR-004-R22, #2566) in {path.name}"
        )
    return reasons


class IamPassRoleScope(SourcePolicy):
    """A module contract: the first resource of the module checks every scanned file."""

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_201",
            name="Ensure every iam:PassRole grant names a role namespace and a target service",
            resources=ALL_RESOURCES,
        )

    def applies(self, source: ResourceSource) -> bool:
        files = _scope_files(source)
        return bool(files) and _is_module_anchor(source, files)

    def violations(self, source: ResourceSource) -> list[str]:
        return [reason for path, defs in _scope_files(source) for reason in _passrole_file_reasons(path, defs)]


# --- CKV_SHIFTER_207: CI role permissions boundary IAM deny ------------------


def _exact(value: Any, expected: frozenset[str]) -> bool:
    items = as_list(value)
    return all(isinstance(item, str) for item in items) and set(items) == expected


@dataclass(frozen=True)
class _StatementRule:
    """The exact content of every statement with one Sid. None leaves a field unchecked."""

    sid: str
    reason: str
    effect: str | None = None
    actions: frozenset[str] | None = None
    resources: frozenset[str] | None = None

    def holds(self, statement: dict[str, Any]) -> bool:
        return all(
            (
                self.effect is None or _exact(statement.get("Effect"), frozenset({self.effect})),
                self.actions is None or _exact(statement.get("Action"), self.actions),
                self.resources is None or _exact(statement.get("Resource"), self.resources),
            )
        )

    def violation(self, statements: list[dict[str, Any]]) -> list[str]:
        matched = [statement for statement in statements if statement.get("Sid") == self.sid]
        if matched and all(self.holds(statement) for statement in matched):
            return []
        return [self.reason]


class _RequiredPolicyResource(SourcePolicy):
    """Check one policy resource, and require it in its canonical file.

    The named resource checks its own content. The first resource of the
    canonical file checks that the named resource exists there.
    """

    target: tuple[str, str]
    canonical_path: str
    label: str
    unreadable: str

    def __init__(self, *, check_id: str, name: str) -> None:
        super().__init__(check_id=check_id, name=name, resources=ALL_RESOURCES)

    def in_target_scope(self, source: ResourceSource) -> bool:
        raise NotImplementedError

    def content_violations(self, source: ResourceSource, statements: list[dict[str, Any]]) -> list[str]:
        raise NotImplementedError

    def _is_target(self, source: ResourceSource) -> bool:
        return (source.resource_type, source.name) == self.target and self.in_target_scope(source)

    def _is_contract(self, source: ResourceSource) -> bool:
        return source.is_file(self.canonical_path) and source.is_first_in_file()

    def applies(self, source: ResourceSource) -> bool:
        return self._is_target(source) or self._is_contract(source)

    def violations(self, source: ResourceSource) -> list[str]:
        reasons: list[str] = []
        if self._is_target(source):
            statements = source.policy_statements()
            reasons += [self.unreadable] if statements is None else self.content_violations(source, statements)
        if self._is_contract(source) and not self._defined_in(source.file_definitions()):
            reasons.append(f"{self.label} is required on its canonical repository path")
        return reasons

    def _defined_in(self, definitions: dict[str, Any]) -> bool:
        return any((kind, name) == self.target for kind, name, _ in blocks(definitions, "resource"))


BOUNDARY_RULES = (
    _StatementRule(
        sid="DenyIamEscalation",
        reason="CI role permissions boundary must deny iam:* on Resource=* with no NotResource carve-out",
        effect="Deny",
        actions=frozenset({"iam:*"}),
        resources=frozenset({"*"}),
    ),
)


# The deny applies unless the request passes a role to one of these services.
# Every other IAM call has no iam:PassedToService key, so StringNotEquals
# matches and the deny applies. The set mirrors the deploy role's IAMPassRole grant.
BOUNDARY_PASSROLE_SERVICES = frozenset(
    {
        "ec2.amazonaws.com",
        "ecs-tasks.amazonaws.com",
        "lambda.amazonaws.com",
        "monitoring.rds.amazonaws.com",
        "vpc-flow-logs.amazonaws.com",
        "firehose.amazonaws.com",
        "logs.amazonaws.com",
        "bedrock.amazonaws.com",
        "scheduler.amazonaws.com",
    }
)
BOUNDARY_DENY_CONDITION_REASON = (
    "CI role permissions boundary DenyIamEscalation condition must be exactly "
    "StringNotEquals iam:PassedToService over the reviewed service set, with no other clause"
)


def _boundary_condition_holds(condition: Any) -> bool:
    if not isinstance(condition, dict) or list(condition) != ["StringNotEquals"]:
        return False
    block = condition["StringNotEquals"]
    if not isinstance(block, dict) or list(block) != ["iam:PassedToService"]:
        return False
    services = as_list(block["iam:PassedToService"])
    return len(services) == len(set(services)) and set(services) == BOUNDARY_PASSROLE_SERVICES


class DeployRoleBoundaryIamDeny(_RequiredPolicyResource):
    target = ("aws_iam_policy", "ci_role_permissions_boundary")
    canonical_path = DEPLOY_ROLE_PATH
    label = "CI role permissions boundary aws_iam_policy.ci_role_permissions_boundary"
    unreadable = "CI role permissions boundary could not be read as a structured document"

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_207",
            name="Ensure the CI role permissions boundary denies IAM on every resource",
        )

    def in_target_scope(self, source: ResourceSource) -> bool:
        return source.is_file(DEPLOY_ROLE_PATH)

    def content_violations(self, source: ResourceSource, statements: list[dict[str, Any]]) -> list[str]:
        reasons = [reason for rule in BOUNDARY_RULES for reason in rule.violation(statements)]
        denies = [statement for statement in statements if statement.get("Sid") == "DenyIamEscalation"]
        if any("NotResource" in statement for statement in denies):
            reasons.append("CI role permissions boundary DenyIamEscalation must not use NotResource")
        if not denies or any(not _boundary_condition_holds(statement.get("Condition")) for statement in denies):
            reasons.append(BOUNDARY_DENY_CONDITION_REASON)
        return reasons


# --- CKV_SHIFTER_203: deploy-role attach allowlist and namespace --------------


def _legacy_pattern_reasons(definitions: dict[str, Any]) -> list[str]:
    if any(pattern in text for text in strings(definitions) for pattern in LEGACY_OIDC_PATTERNS):
        return ["deploy-role iam_scoped must not retain legacy dev-portal/prod-portal/dev-range role patterns"]
    return []


def _attach_statement_reasons(statement: _Statement) -> list[str]:
    """Return why one iam:AttachRolePolicy grant is not inside the closed allowlist."""
    where = f" (statement {statement.sid})" if statement.sid else ""
    reasons = []
    resources = statement.resources
    if not resources or any(not isinstance(item, str) or item not in ATTACH_ROLE_RESOURCES for item in resources):
        reasons.append(f"deploy-role iam:AttachRolePolicy must target only approved role namespaces{where}")
    arns = [
        (operator, value)
        for operator, key, values in statement.conditions()
        if key == "iam:PolicyArn"
        for value in values
    ]
    allowed = all(
        operator in POLICY_ARN_OPERATORS
        and isinstance(value, str)
        and (value in ATTACH_AWS_MANAGED_ARNS or value in ATTACH_CUSTOMER_POLICY_ARNS)
        and (operator in ("ArnLike", "StringLike") or not has_wildcard(value))
        for operator, value in arns
    )
    if not arns or not allowed:
        reasons.append(
            "deploy-role iam_scoped must constrain iam:AttachRolePolicy with iam:PolicyArn allowlist "
            f"of approved AWS-managed policies or shifter/environment customer policies{where}"
        )
    return reasons


def _attach_constraint_reasons(content: _Content) -> list[str]:
    reasons = [
        reason
        for statement in content.statements
        if statement.is_grant() and statement.has_action("iam:AttachRolePolicy")
        for reason in _attach_statement_reasons(statement)
    ]
    if _mentions(content.loose, "iam:AttachRolePolicy"):
        reasons.append("deploy-role iam_scoped must constrain iam:AttachRolePolicy with iam:PolicyArn allowlist")
    return reasons


def _allowlist_reasons(content: _Content) -> list[str]:
    arns = [
        value
        for statement in content.statements
        for value in statement.condition_values("iam:PolicyArn")
        if isinstance(value, str)
    ]
    return [
        f"deploy-role iam_scoped allowlist must include {policy}"
        for policy in ATTACH_ALLOWLIST_POLICIES
        if not any(arn.endswith("/" + policy) for arn in arns)
    ]


def _namespace_reasons(content: _Content) -> list[str]:
    resources = [item for statement in content.statements for item in statement.resources if isinstance(item, str)]
    if any("role/shifter-*" in item for item in resources):
        return []
    return ["deploy-role iam_scoped must scope deploy-managed roles to role/shifter-*"]


class DeployRoleIamScoped(SourcePolicy):
    file_contract = True

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_203",
            name="Ensure the deploy role scopes IAM to shifter-* roles and an attach allowlist",
            resources=ALL_RESOURCES,
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(DEPLOY_ROLE_PATH)

    def violations(self, source: ResourceSource) -> list[str]:
        definitions = source.file_definitions()
        content = _grant_content(source.path, definitions)
        return [
            *_legacy_pattern_reasons(definitions),
            *_attach_constraint_reasons(content),
            *_allowlist_reasons(content),
            *_namespace_reasons(content),
        ]


# --- CKV_SHIFTER_204: deploy-role attachment cap ------------------------------


class DeployRoleAttachmentCap(SourcePolicy):
    file_contract = True

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_204",
            name=f"Ensure the deploy role attaches at most {OIDC_ATTACHMENT_CAP} managed policies",
            resources=ALL_RESOURCES,
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(DEPLOY_ROLE_PATH)

    def violations(self, source: ResourceSource) -> list[str]:
        attachments = [
            (name, body)
            for kind, name, body in blocks(source.file_definitions(), "resource")
            if kind == "aws_iam_role_policy_attachment"
        ]
        reasons = [
            f'deploy role managed-policy attachment "{name}" uses count or for_each, so the '
            "attachment cap cannot be verified (#254)"
            for name, body in attachments
            if "count" in body or "for_each" in body
        ]
        if len(attachments) > OIDC_ATTACHMENT_CAP:
            reasons.append(
                f"deploy role must attach at most {OIDC_ATTACHMENT_CAP} "
                f"managed policies (found {len(attachments)}); consolidate by "
                "AWS category to keep headroom under the AWS 10-policy limit (#254)"
            )
        return reasons


# --- CKV_SHIFTER_205: deploy-role managed-policy size -------------------------


def _block_size(source: ResourceSource) -> int:
    """Return the whitespace-stripped length of the block source text, comments included."""
    lines = source.path.read_text(encoding="utf-8").splitlines()
    start, end = source.body["__start_line__"], source.body["__end_line__"]
    return len("".join("".join(lines[start - 1 : end]).split()))


class DeployRolePolicyDocSize(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_205",
            name="Ensure each deploy-role managed policy stays under the AWS document size limit",
            resources=("aws_iam_policy",),
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(DEPLOY_ROLE_PATH)

    def violations(self, source: ResourceSource) -> list[str]:
        size = _block_size(source)
        if size <= OIDC_POLICY_DOC_LIMIT:
            return []
        return [
            f'deploy-role managed policy "{source.name}" is {size} chars (limit {OIDC_POLICY_DOC_LIMIT}); '
            "compact or split the category to stay under the AWS managed-policy document size limit (#254)"
        ]


# --- CKV_SHIFTER_206: deploy-role EKS boundary --------------------------------


def _eks_present(statements: list[_Statement]) -> dict[str, list[str]]:
    """Return the values of the EKS policy at each place a required token can occur."""
    grants = [statement for statement in statements if statement.is_grant()]
    scoped = [statement for statement in grants if statement.resources and "*" not in statement.resources]
    return {
        "scoped_action": [item for statement in scoped for item in statement.actions if isinstance(item, str)],
        "resource": [item for statement in grants for item in statement.resources if isinstance(item, str)],
        "condition_key": [key for statement in grants for key in statement.condition_keys()],
        "passed_service": [
            str(value) for statement in grants for value in statement.condition_values("iam:PassedToService")
        ],
    }


def _eks_token_present(token: str, kind: str, present: dict[str, list[str]]) -> bool:
    if kind == "resource":
        return any(token in item for item in present[kind])
    return token in present[kind]


class DeployRoleEksPolicy(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_206",
            name="Ensure the deploy-role EKS policy keeps its scoped EKS and OIDC authorization",
            resources=("aws_iam_policy",),
        )

    def applies(self, source: ResourceSource) -> bool:
        return source.is_file(DEPLOY_ROLE_PATH) and source.name == "eks"

    def violations(self, source: ResourceSource) -> list[str]:
        raw = source.policy_statements()
        if raw is None:
            return ["EKS deploy policy could not be read as a structured document (#1826)"]
        present = _eks_present([_Statement(statement) for statement in raw])
        reasons = [
            f"EKS deploy policy must retain scoped {token} authorization (#1826)"
            for token, kind in EKS_DEPLOY_REQUIRED_TOKENS
            if not _eks_token_present(token, kind, present)
        ]
        texts = strings(source.body) + strings(raw)
        if "eks:*" in texts or any(ADMINISTRATOR_ACCESS in text for text in texts):
            reasons.append("EKS deploy policy must not use eks:* or AdministratorAccess (#1826)")
        return reasons


iam_name_prefix_seam = IamNamePrefixSeam()
iam_passrole_scope = IamPassRoleScope()
deploy_role_iam_scoped = DeployRoleIamScoped()
deploy_role_attachment_cap = DeployRoleAttachmentCap()
deploy_role_policy_doc_size = DeployRolePolicyDocSize()
deploy_role_eks_policy = DeployRoleEksPolicy()
deploy_role_boundary_iam_deny = DeployRoleBoundaryIamDeny()
