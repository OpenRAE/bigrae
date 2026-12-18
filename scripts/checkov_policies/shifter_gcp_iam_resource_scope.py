"""GCP workload IAM resource scope (ADR-008-R7, #1644, #2083, #2313).

The four GCP application workload identities -- ``portal``, ``workers``,
``ctf-scheduler``, and ``provisioner`` -- must not receive project-level Secret
Manager payload/admin roles or Cloud Storage object-admin roles. Static runtime
access is bound on each named secret or bucket instead. Dynamic range secrets
use the #1586/#2083 boundary: create-only permission in one deployment-scoped
project, condition-scoped lifecycle permission, and a narrow participant-read
condition for the portal.

The ``range_host`` and ``range_host_pool`` identities are attached to
participant-controllable range guests (#1644). They must hold no project-level
Cloud Storage role of any kind.

The policies apply to the portal/iam module. They resolve locals, also through
other locals, and custom roles across every file of the module, so a grant cannot hide by a split across
sibling files. Roles and custom-role permissions resolve the same way as
principals. A grant to a guarded identity whose role or permissions stay
opaque, such as ``var.role`` or ``data.x``, fails closed. Module-wide obligations run once, on the first ``google_*``
resource of the module, so the removal of a required block still fails.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shifter_terraform_source import (
    PARSE_ERRORS,
    ResourceSource,
    SourcePolicy,
    attribute,
    blocks,
    parse_expression,
    parse_file,
    strings,
)

IAM_MODULE = "platform/terraform/gcp/modules/portal/iam"
MEMBER_TYPES = ("google_project_iam_member", "google_project_iam_binding")
CUSTOM_ROLE_TYPE = "google_project_iam_custom_role"

WORKLOAD_KEYS = frozenset({"portal", "workers", "ctf-scheduler", "provisioner"})
FORBIDDEN_ROLES = frozenset(
    {
        "roles/secretmanager.admin",
        "roles/secretmanager.secretAccessor",
        "roles/secretmanager.secretVersionManager",
        "roles/storage.admin",
        "roles/storage.objectAdmin",
        "roles/storage.objectCreator",
        "roles/storage.objectUser",
    }
)

# Custom-role permissions that grant secret payload/lifecycle, object mutation,
# or service-account IAM-admin access. Project-level service-account
# setIamPolicy/create/delete let a workload seize any service account.
FORBIDDEN_CUSTOM_PERMISSIONS = frozenset(
    {
        "secretmanager.versions.access",
        "secretmanager.secrets.setIamPolicy",
        "secretmanager.secrets.create",
        "secretmanager.secrets.delete",
        "secretmanager.versions.add",
        "secretmanager.versions.destroy",
        "storage.objects.create",
        "storage.objects.delete",
        "storage.objects.update",
        "storage.objects.setIamPolicy",
        "iam.serviceAccounts.create",
        "iam.serviceAccounts.delete",
        "iam.serviceAccounts.setIamPolicy",
        "iam.serviceAccounts.actAs",
    }
)
FORBIDDEN_PERMISSION_WILDCARD_PREFIXES = ("secretmanager.", "storage.objects.")

DYNAMIC_BINDINGS = (
    "portal_dynamic_secret_accessor",
    "portal_legacy_dynamic_secret_accessor",
    "provisioner_dynamic_secret_create",
    "provisioner_dynamic_secret_lifecycle",
    "provisioner_legacy_dynamic_secret_lifecycle",
)
LEGACY_BINDINGS = frozenset({"portal_legacy_dynamic_secret_accessor", "provisioner_legacy_dynamic_secret_lifecycle"})
DYNAMIC_CUSTOM_ROLES = ("dynamic_secret_creator", "dynamic_secret_lifecycle", "legacy_dynamic_secret_lifecycle")
DYNAMIC_LIFECYCLE_PERMISSIONS = frozenset(
    {
        "secretmanager.secrets.delete",
        "secretmanager.secrets.get",
        "secretmanager.secrets.getIamPolicy",
        "secretmanager.secrets.setIamPolicy",
        "secretmanager.secrets.update",
        "secretmanager.versions.access",
        "secretmanager.versions.add",
    }
)
REQUIRED_CONDITION_TOKENS = (
    "canonical_secret_prefix",
    "canonical_participant_secret_prefix",
    "legacy_secret_name_condition",
    "legacy_raes_directory_name_condition",
    "legacy_participant_secret_condition",
)
LEGACY_COUNT = "local.dynamic_secret_project_is_dedicated ? 1 : 0"
IAM_CONDITION_LOGICAL_OPERATOR_LIMIT = 12

# The closed #2083 condition locals, as HCL source. A module value must parse
# to the same structure as its closed definition.
DYNAMIC_CONDITION_LOCALS = {
    "dynamic_secret_project_is_dedicated": "var.dynamic_secret_project_id != var.project_id",
    "canonical_secret_prefix": (
        '"projects/${data.google_project.dynamic_secrets.number}/secrets/shifter-${var.environment}-dynamic-"'
    ),
    "canonical_participant_secret_prefix": '"${local.canonical_secret_prefix}participant-"',
    "legacy_secret_prefixes": """[
        "projects/${data.google_project.platform.number}/secrets/shifter-range-",
        "projects/${data.google_project.platform.number}/secrets/shifter-${var.environment}-range-",
        "projects/${data.google_project.platform.number}/secrets/shifter-${var.environment}-ngfw-user-",
    ]""",
    "legacy_secret_name_condition": """join(" || ", [
        for prefix in local.legacy_secret_prefixes :
        "resource.name.startsWith('${prefix}')"
    ])""",
    "legacy_raes_directory_name_condition": (
        "\"resource.name.extract('projects/${data.google_project.platform.number}/secrets/"
        "shifter-range-{range_scope}-raes-domain-') == ''\""
    ),
    "legacy_secret_version_id": "\"resource.name.extract('/secrets/{secret_id}/versions/')\"",
    "legacy_participant_secret_condition": """join(" || ", [
        "(resource.name.startsWith('${local.legacy_secret_prefixes[0]}') && (${local.legacy_secret_version_id}.endsWith('-participant-ssh') || ${local.legacy_secret_version_id}.endsWith('-rdp-password') || ${local.legacy_secret_version_id}.endsWith('-profile') || ((${local.legacy_raes_directory_name_condition}) && (${local.legacy_secret_version_id}.endsWith('-account-password') || ${local.legacy_secret_version_id}.endsWith('-account-publickey')))))",
        "(resource.name.startsWith('${local.legacy_secret_prefixes[1]}') && (${local.legacy_secret_version_id}.endsWith('-ssh') || ${local.legacy_secret_version_id}.endsWith('-rdp-password')))",
        "(resource.name.startsWith('${local.legacy_secret_prefixes[2]}') && ${local.legacy_secret_version_id}.endsWith('-ssh'))",
    ])""",  # noqa: E501 - the closed IAM condition is one HCL string per clause
    "dynamic_lifecycle_condition": """local.dynamic_secret_project_is_dedicated ? (
        "resource.name.startsWith('${local.canonical_secret_prefix}')"
    ) : (
        "(resource.name.startsWith('${local.canonical_secret_prefix}') || (${local.legacy_secret_name_condition}))"
    )""",
    "portal_dynamic_read_condition": """local.dynamic_secret_project_is_dedicated ? (
        "resource.name.startsWith('${local.canonical_participant_secret_prefix}')"
    ) : (
        "(resource.name.startsWith('${local.canonical_participant_secret_prefix}') || (${local.legacy_participant_secret_condition}))"
    )""",  # noqa: E501 - the closed IAM condition is one HCL string per branch
}

# Native Cloud SQL login and directory duties (#2313): HCL source of each
# required attribute. ``expression`` is the attribute of the condition block.
NATIVE_RESOURCES = {
    ("google_sql_user", "native"): {
        "for_each": "local.native_sql_workloads",
        "project": "var.project_id",
        "instance": "var.cloud_sql_instance_name",
        "name": 'trimsuffix(google_service_account.workload[each.key].email, ".gserviceaccount.com")',
        "type": '"CLOUD_IAM_SERVICE_ACCOUNT"',
        "deletion_policy": '"ABANDON"',
    },
    ("google_project_iam_member", "native_sql"): {
        "for_each": "local.native_sql_roles",
        "project": "var.project_id",
        "role": "each.value.role",
        "member": '"serviceAccount:${google_service_account.workload[each.value.workload].email}"',
        "expression": "\"resource.name == 'projects/${var.project_id}/instances/${var.cloud_sql_instance_name}'\"",
    },
    ("google_project_iam_custom_role", "directory_reader"): {
        "project": "var.project_id",
        "permissions": '["firebaseauth.users.get"]',
    },
    ("google_project_iam_member", "directory_reader"): {
        "for_each": 'toset(["portal", "workers", "ctf-scheduler", "provisioner-launcher"])',
        "project": "var.project_id",
        "role": "google_project_iam_custom_role.directory_reader.id",
        "member": '"serviceAccount:${google_service_account.workload[each.key].email}"',
    },
}
NATIVE_SQL_ROLES = """merge(
    merge([for workload in local.native_sql_workloads : {
      for role in ["roles/cloudsql.client", "roles/cloudsql.instanceUser"] : "${workload}:${role}" => {
        workload = workload
        role     = role
      }
    }]...),
    var.cloud_sql_iam_auth ? {
      "guacamole-client:roles/cloudsql.client" = { workload = "guacamole-client", role = "roles/cloudsql.client" }
      "migrator:roles/cloudsql.client"         = { workload = "migrator", role = "roles/cloudsql.client" }
    } : {}
  )"""

_WORKLOAD_REF = re.compile(r'google_service_account\.workload\[\s*"([\w-]+)"\s*\]')
# Any workload service-account reference, with its key expression.
_WORKLOAD_KEY = re.compile(r"google_service_account\.workload\[\s*([^\]]*?)\s*\]")
_ATTRIBUTABLE_KEY = re.compile(r'"[\w-]+"|each\.[\w.]+')
_RANGE_HOST_REF = re.compile(r"google_service_account\.range_host(?:_pool)?\b")
_ROLE_TOKEN = re.compile(r"roles/[\w.\-]+")
_CUSTOM_ROLE_REF = re.compile(r"google_project_iam_custom_role\.(\w+)(?:\[[^\]]*\])?\.(?:id|name)\b")
_CUSTOM_ROLE_PERMISSIONS_REF = re.compile(r"google_project_iam_custom_role\.(\w+)(?:\[[^\]]*\])?\.permissions\b")
_FOR_EACH_LOCAL_MAP = re.compile(r"for\s+\w+\s*,\s*\w+\s+in\s+local\.(\w+)\b")
_LOCAL_REF = re.compile(r"\blocal\.(\w+)\b")
# A reference whose value the module source does not hold.
_OPAQUE_REF = re.compile(r"\b(?:var|data|module)\.[A-Za-z_]")
# An opaque reference, or its comparison with a literal, used only as the
# predicate of a conditional. It selects between values and supplies none.
_PREDICATE = re.compile(r"!?\b(?:var|data|module)\.[\w.]+(?:\s*(?:==|!=)\s*(?:\"[^\"]*\"|'[^']*'|\w+))?(?=\s*\?)")
_LOGICAL_OPERATOR = re.compile(r"&&|\|\||!(?!=)")


@dataclass(frozen=True)
class _BindingSpec:
    project: str
    workload: str
    role: str
    condition: str | None


BINDING_SPECS = {
    "provisioner_dynamic_secret_create": _BindingSpec(
        "var.dynamic_secret_project_id",
        "provisioner",
        "google_project_iam_custom_role.dynamic_secret_creator.id",
        None,
    ),
    "provisioner_dynamic_secret_lifecycle": _BindingSpec(
        "var.dynamic_secret_project_id",
        "provisioner",
        "google_project_iam_custom_role.dynamic_secret_lifecycle.id",
        "local.dynamic_lifecycle_condition",
    ),
    "portal_dynamic_secret_accessor": _BindingSpec(
        "var.dynamic_secret_project_id",
        "portal",
        '"roles/secretmanager.secretAccessor"',
        "local.portal_dynamic_read_condition",
    ),
    "provisioner_legacy_dynamic_secret_lifecycle": _BindingSpec(
        "var.project_id",
        "provisioner",
        "google_project_iam_custom_role.legacy_dynamic_secret_lifecycle[0].id",
        '"(${local.legacy_secret_name_condition})"',
    ),
    "portal_legacy_dynamic_secret_accessor": _BindingSpec(
        "var.project_id",
        "portal",
        '"roles/secretmanager.secretAccessor"',
        '"(${local.legacy_participant_secret_condition})"',
    ),
}


# Parsed-value helpers.


def _hcl(expression: str) -> Any:
    """Return the parsed value of one HCL expression, as the source parser gives it."""
    return parse_expression(expression)


def _texts(value: Any) -> Iterator[str]:
    """Yield every string and every map key or block label in a parsed value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def _mentions(value: Any, token: str) -> bool:
    return any(token in text for text in _texts(value))


def _unwrap(value: Any) -> Any:
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def _assignments(value: Any, key: str) -> list[Any]:
    """Return the value of every ``key`` assignment at any depth of a block."""
    return [_unwrap(item) for item in _assignments_raw(value, key)]


def _exact(body: dict[str, Any], key: str, expression: str) -> bool:
    """Return whether ``key`` has one assignment in the block and it equals the HCL expression."""
    return _assignments(body, key) == [_hcl(expression)]


def _block_count(value: Any, kind: str) -> int:
    """Count the ``kind`` blocks at any depth, including dynamic blocks."""
    return sum(len(item) if isinstance(item, list) else 1 for item in _assignments_raw(value, kind))


def _assignments_raw(value: Any, key: str) -> list[Any]:
    """Return every parsed ``key`` entry at any depth, still list-wrapped."""
    found: list[Any] = []
    if isinstance(value, dict):
        for name, item in value.items():
            if name == key:
                found.append(item)
            found.extend(_assignments_raw(item, key))
    elif isinstance(value, list):
        for item in value:
            found.extend(_assignments_raw(item, key))
    return found


def _role_tokens(value: Any) -> list[str]:
    return [token for text in strings(value) for token in _ROLE_TOKEN.findall(text)]


def _workload_keys(value: Any) -> list[str]:
    """Return the workload identities that a value references, sorted."""
    keys = {key for text in strings(value) for key in _WORKLOAD_REF.findall(text)}
    return sorted(keys & WORKLOAD_KEYS)


def _binds_workload_identity(value: Any) -> bool:
    return any(_WORKLOAD_REF.search(text) or "workload[each" in text for text in strings(value))


def _references_range_host(value: Any) -> bool:
    return any(_RANGE_HOST_REF.search(text) for text in strings(value))


def _custom_role_refs(values: Any) -> list[str]:
    return list(dict.fromkeys(ref for text in strings(values) for ref in _CUSTOM_ROLE_REF.findall(text)))


def _opaque(values: Any) -> bool:
    """Return whether a resolved value still depends on a value outside the module source.

    A conditional predicate only selects between values, so it is removed first.
    """
    return any(_OPAQUE_REF.search(_PREDICATE.sub("", text)) for text in strings(values))


def _unattributed_principal(principals: Any) -> bool:
    """Return whether a grant's principal cannot be attributed to a known identity.

    A workload key must be a literal workload name or an ``each`` expression,
    and the resolved principal, with its ``for_each`` when it reads ``each``,
    must not depend on a value outside the module source.
    """
    keys = [key for text in strings(principals) for key in _WORKLOAD_KEY.findall(text)]
    return any(not _ATTRIBUTABLE_KEY.fullmatch(key) for key in keys) or _opaque(principals)


def _unattributed_reason(shape: str) -> str:
    return (
        f"{shape} grants a project role to a principal that does not resolve to a known identity in the module "
        "source; name the workload or identity literally so the scope policy can check it (ADR-008-R7)."
    )


def _opaque_role(shape: str, identity: str) -> str:
    return (
        f"{shape} grants a role to the {identity} identity that does not resolve to literal roles in the module "
        "source; name the role literally so the scope policy can check it (ADR-008-R7, #1644)."
    )


def _permission_is_forbidden(permission: str) -> bool:
    if permission in FORBIDDEN_CUSTOM_PERMISSIONS:
        return True
    if permission.endswith("*"):
        stem = permission.rstrip("*")
        return any(stem.startswith(prefix) for prefix in FORBIDDEN_PERMISSION_WILDCARD_PREFIXES)
    return False


def _permission_reaches_storage(permission: str) -> bool:
    stem = permission.rstrip("*")
    return permission.startswith("storage.") or (permission.endswith("*") and "storage.".startswith(stem))


def _residual(shape: str, role: str, workload: str) -> str:
    return (
        f"{shape} grants project-level {role} to the {workload} workload identity. Bind static access on the named "
        "resource or use the exact validated dynamic-secret boundary (ADR-008-R7/#2083)."
    )


def _workload_role_reasons(shape: str, roles: list[str], workloads: list[str]) -> list[str]:
    forbidden = [role for role in dict.fromkeys(roles) if role in FORBIDDEN_ROLES]
    return [_residual(shape, role, workload) for role in forbidden for workload in workloads]


@dataclass(frozen=True)
class _Module:
    """The parsed definitions of every Terraform file of one module."""

    files: tuple[tuple[Path, dict[str, Any]], ...]

    @classmethod
    def of(cls, source: ResourceSource) -> _Module:
        return cls(tuple(source.module_files()))

    def resources(self, types: tuple[str, ...]) -> Iterator[tuple[str, str, dict[str, Any]]]:
        for _, definitions in self.files:
            for kind, name, body in blocks(definitions, "resource"):
                if kind in types:
                    yield kind, name, body

    def local_assignments(self, name: str) -> list[Any]:
        """Return every assignment of one local, across all ``locals`` blocks."""
        return [
            _unwrap(entry[name])
            for _, definitions in self.files
            for entry in definitions.get("locals", [])
            if name in entry
        ]

    def with_locals(self, value: Any) -> list[Any]:
        """Return a value with every local that it references, also through other locals.

        Terraform resolves ``local.x`` to its assignment, so a principal that a
        local holds is the principal of the value that references the local.
        """
        found: list[Any] = [value]
        seen: set[str] = set()
        pending = [value]
        while pending:
            for name in dict.fromkeys(ref for text in strings(pending.pop()) for ref in _LOCAL_REF.findall(text)):
                if name in seen:
                    continue
                seen.add(name)
                assignments = self.local_assignments(name)
                found.extend(assignments)
                pending.extend(assignments)
        return found

    def texts(self) -> Iterator[str]:
        for _, definitions in self.files:
            yield from _texts(definitions)

    def mentions(self, token: str) -> bool:
        return any(token in text for text in self.texts())

    def bindings(self) -> Iterator[dict[str, Any]]:
        """Yield every ``binding`` block of any data source or resource."""
        for _, definitions in self.files:
            for binding in _assignments_raw(definitions, "binding"):
                for item in binding if isinstance(binding, list) else [binding]:
                    if isinstance(item, dict):
                        yield item

    def role_values(self, body: dict[str, Any]) -> list[Any]:
        """Return the role of a grant, with its locals, and its for_each when the role reads ``each``."""
        role = attribute(body, "role")
        found = self.with_locals(role)
        if any("each." in text for text in strings(role)):
            found.extend(self.with_locals(attribute(body, "for_each")))
        return found

    def principal_values(self, body: dict[str, Any]) -> list[Any]:
        """Return the principal of a grant, with its locals, and its for_each when the principal reads ``each``."""
        principal = [attribute(body, "member"), attribute(body, "members")]
        found = self.with_locals(principal)
        if any("each." in text for text in strings(principal)):
            found.extend(self.with_locals(attribute(body, "for_each")))
        return found

    def custom_role_opaque(self, name: str) -> bool:
        """Return whether a custom role is missing or has permissions that the source does not hold."""
        bodies = [body for _, role_name, body in self.resources((CUSTOM_ROLE_TYPE,)) if role_name == name]
        return not bodies or any(_opaque(self.with_locals(attribute(body, "permissions"))) for body in bodies)

    def custom_role_permissions(self, name: str, seen: frozenset[str] = frozenset()) -> set[str]:
        """Return the permission strings of a custom role, following permission references."""
        permissions: set[str] = set()
        for _, role_name, body in self.resources((CUSTOM_ROLE_TYPE,)):
            if role_name != name:
                continue
            texts = strings(self.with_locals(body))
            permissions.update(texts)
            for text in texts:
                for ref in _CUSTOM_ROLE_PERMISSIONS_REF.findall(text):
                    if ref not in seen:
                        permissions |= self.custom_role_permissions(ref, seen | {name})
        return permissions


def _is_module_anchor(source: ResourceSource) -> bool:
    """Return whether the resource is the first ``google_*`` resource of its module.

    A file that does not parse is skipped here. The module contract then reads
    every file and fails on the parse error.
    """
    for path in sorted(source.path.parent.glob("*.tf")):
        try:
            definitions = parse_file(path)
        except PARSE_ERRORS:
            continue
        starts = [
            body.get("__start_line__", 0)
            for kind, _, body in blocks(definitions, "resource")
            if kind.startswith("google_")
        ]
        if starts:
            return path == source.path and source.body.get("__start_line__") == min(starts)
    return False


class _IamPolicy(SourcePolicy):
    """A policy on the resources of the portal/iam module."""

    selected_names: frozenset[str] | None = None
    excluded_names: frozenset[str] = frozenset()

    def __init__(self, check_id: str, name: str, resources: tuple[str, ...]) -> None:
        super().__init__(check_id=check_id, name=name, resources=resources)

    def applies(self, source: ResourceSource) -> bool:
        if not source.is_in(IAM_MODULE) or source.name in self.excluded_names:
            return False
        return self.selected_names is None or source.name in self.selected_names

    def violations(self, source: ResourceSource) -> list[str]:
        try:
            module = _Module.of(source)
        except PARSE_ERRORS as error:
            return [f"Terraform source could not be parsed: {type(error).__name__}"]
        return self.module_violations(source, module)

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        raise NotImplementedError


class _ModuleContract(_IamPolicy):
    """A module-wide obligation, evaluated once on the module anchor resource."""

    def __init__(self, check_id: str, name: str) -> None:
        super().__init__(check_id, name, ("google_*",))

    def applies(self, source: ResourceSource) -> bool:
        return source.is_in(IAM_MODULE) and _is_module_anchor(source)


def _boundary_present(module: _Module) -> bool:
    return any(module.mentions(name) for name in DYNAMIC_BINDINGS + DYNAMIC_CUSTOM_ROLES)


# Workload identities (ADR-008-R7).


class WorkloadPredefinedRoleGrant(_IamPolicy):
    excluded_names = frozenset(DYNAMIC_BINDINGS)

    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_300",
            "Ensure no project-level secret or object role is granted to a GCP workload",
            MEMBER_TYPES,
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        role_values = module.role_values(source.body)
        workloads = _workload_keys(module.with_locals(source.body))
        reasons = _workload_role_reasons("resource", _role_tokens(role_values), workloads)
        if _opaque(role_values) and _binds_workload_identity(module.with_locals(source.body)):
            reasons.append(_opaque_role("resource", "workload"))
        if _unattributed_principal(module.principal_values(source.body)):
            reasons.append(_unattributed_reason("resource"))
        return reasons


class WorkloadRoleMapGrant(_IamPolicy):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_301",
            "Ensure no local workload role map grants a project-level secret or object role",
            MEMBER_TYPES,
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        if not _binds_workload_identity(module.with_locals(source.body)):
            return []
        maps = dict.fromkeys(ref for text in strings(source.body) for ref in _FOR_EACH_LOCAL_MAP.findall(text))
        return [
            reason for name in maps for value in module.local_assignments(name) for reason in _map_reasons(name, value)
        ]


def _map_reasons(name: str, value: Any) -> list[str]:
    if not isinstance(value, dict):
        return [f"local role map {name} must be a map of workload role sets"]
    reasons: list[str] = []
    for key, roles in value.items():
        workload = str(key).strip('"')
        if workload in WORKLOAD_KEYS:
            reasons.extend(_workload_role_reasons("local role map", _role_tokens(roles), [workload]))
    return reasons


class WorkloadPolicyBindingGrant(_ModuleContract):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_302", "Ensure no authoritative policy binding grants a secret or object role to a GCP workload"
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        reasons = []
        for binding in module.bindings():
            role_values = module.with_locals(attribute(binding, "role"))
            principals = module.with_locals(binding)
            reasons += _workload_role_reasons("policy binding", _role_tokens(role_values), _workload_keys(principals))
            if _opaque(role_values) and _binds_workload_identity(principals):
                reasons.append(_opaque_role("policy binding", "workload"))
            if _unattributed_principal(module.with_locals(attribute(binding, "members"))):
                reasons.append(_unattributed_reason("policy binding"))
        return reasons


class WorkloadCustomRoleGrant(_IamPolicy):
    excluded_names = frozenset(DYNAMIC_BINDINGS)

    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_303",
            "Ensure no custom role with secret, object, or service-account admin access is granted to a workload",
            MEMBER_TYPES,
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        workloads = _workload_keys(module.with_locals(source.body))
        refs = _custom_role_refs(module.role_values(source.body))
        reasons = [
            f"custom role {ref} grants forbidden secret/object permissions to the {workload} workload identity at "
            "project scope (ADR-008-R7)."
            for ref in refs
            if any(_permission_is_forbidden(permission) for permission in module.custom_role_permissions(ref))
            for workload in workloads
        ]
        if _binds_workload_identity(module.with_locals(source.body)):
            reasons += [
                f"custom role {ref} granted to a workload identity has permissions that do not resolve to literals "
                "in the module source (ADR-008-R7)."
                for ref in refs
                if module.custom_role_opaque(ref)
            ]
        return reasons


# Range-host identities (#1644).


class RangeHostStorageRoleGrant(_IamPolicy):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_304",
            "Ensure no project-level Cloud Storage role is granted to a range-host identity",
            MEMBER_TYPES,
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        if not _references_range_host(module.with_locals(source.body)):
            return []
        for_each = attribute(source.body, "for_each")
        role_values = module.role_values(source.body)
        roles = _role_tokens([role_values, for_each])
        for name in dict.fromkeys(ref for text in strings(for_each) for ref in _LOCAL_REF.findall(text)):
            roles.extend(_role_tokens(module.local_assignments(name)))
        reasons = [
            f"resource grants project-level {role} to a range-host identity. Range guests are participant-reachable; "
            "deliver the artifact via a short-lived signed URL and keep the SA free of project storage roles (#1644)."
            for role in sorted({role for role in roles if role.startswith("roles/storage.")})
        ]
        if _opaque(role_values):
            reasons.append(_opaque_role("resource", "range-host"))
        return reasons


class RangeHostPolicyBindingStorage(_ModuleContract):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_305", "Ensure no authoritative policy binding grants Cloud Storage to a range-host identity"
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        reasons = []
        for binding in module.bindings():
            if not _references_range_host(module.with_locals(binding)):
                continue
            role_values = module.with_locals(attribute(binding, "role"))
            reasons += [
                f"policy binding grants project-level {role} to a range-host identity (#1644)."
                for role in dict.fromkeys(_role_tokens(role_values))
                if role.startswith("roles/storage.")
            ]
            if _opaque(role_values):
                reasons.append(_opaque_role("policy binding", "range-host"))
        return reasons


class RangeHostCustomRoleStorage(_IamPolicy):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_306",
            "Ensure no custom role with Cloud Storage access is granted to a range-host identity",
            MEMBER_TYPES,
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        if not _references_range_host(module.with_locals(source.body)):
            return []
        refs = _custom_role_refs(module.role_values(source.body))
        return [
            f"custom role {ref} grants project-level Cloud Storage access to a range-host identity (#1644)."
            for ref in refs
            if any(_permission_reaches_storage(permission) for permission in module.custom_role_permissions(ref))
        ] + [
            f"custom role {ref} granted to a range-host identity has permissions that do not resolve to literals "
            "in the module source (#1644)."
            for ref in refs
            if module.custom_role_opaque(ref)
        ]


# Dynamic-secret boundary (#1586/#2083).


def _binding_errors(source: ResourceSource) -> list[str]:
    spec = BINDING_SPECS[source.name]
    body = source.body
    errors: list[str] = []
    if source.resource_type != "google_project_iam_member":
        errors.append("must use additive google_project_iam_member")
    if not _exact(body, "project", spec.project):
        errors.append(f"project must be {spec.project}")
    member = f'"serviceAccount:${{google_service_account.workload["{spec.workload}"].email}}"'
    if not _exact(body, "member", member):
        errors.append(f"member must be the {spec.workload} workload identity")
    if not _exact(body, "role", spec.role):
        errors.append(f"role must be {spec.role}")
    if _assignments(body, "members") or _mentions(body, "for_each"):
        errors.append("must not add members or expand with for_each")
    return errors + _count_errors(source.name, body) + _condition_errors(spec.condition, body)


def _count_errors(name: str, body: dict[str, Any]) -> list[str]:
    if name in LEGACY_BINDINGS:
        return [] if _exact(body, "count", LEGACY_COUNT) else ["legacy binding must exist only while projects differ"]
    return ["dedicated binding must not be conditional"] if _assignments(body, "count") else []


def _condition_errors(condition: str | None, body: dict[str, Any]) -> list[str]:
    count = _block_count(body, "condition")
    if condition is None:
        return ["create-only parent grant must be unconditioned"] if count else []
    if count != 1 or "condition" not in body or not _exact(body, "expression", condition):
        return [f"condition expression must be exactly {condition}"]
    return []


class DynamicSecretBindingShape(_IamPolicy):
    selected_names = frozenset(DYNAMIC_BINDINGS)

    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_307", "Ensure each #2083 dynamic-secret binding keeps its exact closed shape", MEMBER_TYPES
        )

    def violations(self, source: ResourceSource) -> list[str]:
        return [f"invalid #2083 dynamic-secret binding {source.name}: {error}" for error in _binding_errors(source)]


def _literal_permissions(body: dict[str, Any]) -> set[str] | None:
    value = attribute(body, "permissions")
    return {str(item) for item in value} if isinstance(value, list) else None


def _custom_role_errors(name: str, body: dict[str, Any]) -> list[str]:
    if name == "dynamic_secret_creator":
        valid = _literal_permissions(body) == {"secretmanager.secrets.create"} and _exact(
            body, "project", "var.dynamic_secret_project_id"
        )
        reason = (
            "dynamic_secret_creator must contain only secretmanager.secrets.create in var.dynamic_secret_project_id"
        )
    elif name == "dynamic_secret_lifecycle":
        valid = _literal_permissions(body) == DYNAMIC_LIFECYCLE_PERMISSIONS and _exact(
            body, "project", "var.dynamic_secret_project_id"
        )
        reason = "dynamic_secret_lifecycle permissions/project differ from the closed #2083 set"
    else:
        valid = _exact(body, "project", "var.project_id") and _exact(
            body, "permissions", "google_project_iam_custom_role.dynamic_secret_lifecycle.permissions"
        )
        reason = "legacy_dynamic_secret_lifecycle must reuse the closed lifecycle set in var.project_id"
    return [] if valid else [reason]


class DynamicSecretCustomRoleShape(_IamPolicy):
    selected_names = frozenset(DYNAMIC_CUSTOM_ROLES)

    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_308",
            "Ensure the #2083 dynamic-secret custom roles keep their closed permission sets and projects",
            (CUSTOM_ROLE_TYPE,),
        )

    def violations(self, source: ResourceSource) -> list[str]:
        return _custom_role_errors(source.name, source.body)


class DynamicSecretBoundaryGraph(_ModuleContract):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_309", "Ensure the #2083 dynamic-secret boundary has each required resource and condition"
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        if not _boundary_present(module):
            return []
        counts = dict.fromkeys(DYNAMIC_BINDINGS + DYNAMIC_CUSTOM_ROLES, 0)
        for _, name, _ in module.resources(MEMBER_TYPES):
            if name in DYNAMIC_BINDINGS:
                counts[name] += 1
        for _, name, _ in module.resources((CUSTOM_ROLE_TYPE,)):
            if name in DYNAMIC_CUSTOM_ROLES:
                counts[name] += 1
        reasons = [
            f"#2083 dynamic-secret boundary requires exactly one {name} resource; found {count}"
            for name, count in counts.items()
            if count != 1
        ]
        return reasons + [
            f"#2083 dynamic-secret boundary is missing required condition token {token}"
            for token in REQUIRED_CONDITION_TOKENS
            if not module.mentions(token)
        ]


class DynamicSecretConditionLocals(_ModuleContract):
    def __init__(self) -> None:
        super().__init__("CKV_SHIFTER_310", "Ensure the #2083 IAM condition locals keep their closed definitions")

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        if not _boundary_present(module):
            return []
        reasons: list[str] = []
        for name, expected in DYNAMIC_CONDITION_LOCALS.items():
            found = module.local_assignments(name)
            if len(found) != 1:
                reasons.append(
                    f"#2083 dynamic-secret boundary requires exactly one condition local {name}; found {len(found)}"
                )
            elif found[0] != _hcl(expected):
                reasons.append(f"#2083 dynamic-secret condition local {name} differs from the closed definition")
        return reasons


def _expanded_operator_count(participant: str, raes: str) -> int:
    """Count the logical operators of the expanded legacy participant condition.

    The ``join`` delimiter appears once in source but expands between all list
    elements. The interpolated RAES classifier contributes its own operators.
    """
    clauses = participant.count('"(resource.name.startsWith')
    return len(_LOGICAL_OPERATOR.findall(participant)) + max(0, clauses - 2) + len(_LOGICAL_OPERATOR.findall(raes))


class DynamicSecretConditionOperatorLimit(_ModuleContract):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_311", "Ensure the legacy portal IAM condition stays within the Google logical-operator limit"
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        if not _boundary_present(module):
            return []
        participant = module.local_assignments("legacy_participant_secret_condition")
        raes = module.local_assignments("legacy_raes_directory_name_condition")
        if len(participant) != 1 or len(raes) != 1:
            return []
        count = _expanded_operator_count(str(participant[0]), str(raes[0]))
        if count <= IAM_CONDITION_LOGICAL_OPERATOR_LIMIT:
            return []
        return [
            f"#2083 legacy portal IAM condition expands to {count} logical operators; Google permits at most "
            f"{IAM_CONDITION_LOGICAL_OPERATOR_LIMIT}"
        ]


# Native Cloud SQL and directory duties (#2313).


class NativeIdentityScope(_ModuleContract):
    def __init__(self) -> None:
        super().__init__(
            "CKV_SHIFTER_312", "Ensure native Cloud SQL and directory roles keep their exact instance and duty scope"
        )

    def module_violations(self, source: ResourceSource, module: _Module) -> list[str]:
        if not module.mentions("native_sql_workloads"):
            return []
        reasons = [
            f"native {kind}.{name} must retain exact instance, identity and duty scope"
            for (kind, name), expected in NATIVE_RESOURCES.items()
            if not _native_resource_is_exact(module, kind, name, expected)
        ]
        if module.local_assignments("native_sql_roles") != [_hcl(NATIVE_SQL_ROLES)]:
            reasons.append("native SQL duty map must grant only connector and IAM login roles")
        return reasons


def _native_resource_is_exact(module: _Module, kind: str, name: str, expected: dict[str, str]) -> bool:
    bodies = [body for _, found, body in module.resources((kind,)) if found == name]
    return len(bodies) == 1 and all(_exact(bodies[0], key, value) for key, value in expected.items())


workload_predefined_role_grant = WorkloadPredefinedRoleGrant()
workload_role_map_grant = WorkloadRoleMapGrant()
workload_policy_binding_grant = WorkloadPolicyBindingGrant()
workload_custom_role_grant = WorkloadCustomRoleGrant()
range_host_storage_role_grant = RangeHostStorageRoleGrant()
range_host_policy_binding_storage = RangeHostPolicyBindingStorage()
range_host_custom_role_storage = RangeHostCustomRoleStorage()
dynamic_secret_binding_shape = DynamicSecretBindingShape()
dynamic_secret_custom_role_shape = DynamicSecretCustomRoleShape()
dynamic_secret_boundary_graph = DynamicSecretBoundaryGraph()
dynamic_secret_condition_locals = DynamicSecretConditionLocals()
dynamic_secret_condition_operator_limit = DynamicSecretConditionOperatorLimit()
native_identity_scope = NativeIdentityScope()
