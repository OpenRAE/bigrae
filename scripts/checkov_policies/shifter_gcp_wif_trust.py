"""GCP federation trust and CI identity boundaries (ADR-004-R23, ADR-069, ADR-070).

These policies replace the static source rules of ``check_tf_gcp_wif_trust``.
They guard the ``cicd-oidc-identity`` module and the ``global/cicd-oidc`` root:
the exact GitHub claim contract of the provider, exact subject derivation, the
purpose bindings, closed impersonation grants, narrow role sets, default-free
trust anchors, closed variable validation, and the module output contract.

Rules over variables, outputs, and locals are directory contracts. The first
resource or module call of the directory evaluates them, so a removed block
still fails. The ``global/cicd-oidc`` root has no resource, so a module check
evaluates its contracts.

The parser renders a nested expression without its parentheses. An exact
expression rule therefore compares the rendered value and also the source text
of the block that the parser locates, with ``#`` comments removed.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from checkov.common.graph.graph_builder import CustomAttributes
from checkov.common.models.enums import CheckResult
from checkov.terraform.checks.module.base_module_check import BaseModuleCheck
from hcl2.parser import Hcl2
from hcl2.transformer import DictTransformer
from lark.exceptions import LarkError
from shifter_terraform_source import (
    ResourceSource,
    SourcePolicy,
    attribute,
    blocks,
    named_blocks,
    parse_file,
    strings,
)

IDENTITY_DIR = "platform/terraform/gcp/modules/cicd-oidc-identity"
ROOT_DIR = "platform/terraform/gcp/global/cicd-oidc"
TRUST_DIRS = (IDENTITY_DIR, ROOT_DIR)
PARSE_ERRORS = (LarkError, OSError, UnicodeDecodeError)

# Only guest-image build and validation projects may federate with GitHub Actions (#2668, #2672, ADR-070).
PURPOSES = ("build", "validate")
# The scanner needs project quota consumption, but no project-wide data access.
SCANNER_QUOTA_ROLE = "roles/serviceusage.serviceUsageConsumer"
WIF_ROLE = "roles/iam.workloadIdentityUser"
GITHUB_ISSUER = "https://token.actions.githubusercontent.com"
CONFIGURED_PROJECT = "${var.project_id}"
REQUIRED_OUTPUTS = frozenset(
    {
        "workload_identity_provider",
        "packer_build_service_account_email",
        "packer_builder_vm_service_account_email",
        "packer_validate_service_account_email",
        "release_scan_service_account_email",
        "deploy_service_account_email",
        "destroy_service_account_email",
    }
)
# A default would let the static CKV_GCP_125 check evaluate a concrete value
# instead of the immutable placeholder, and would let a fork federate by omission (ADR-069).
NO_DEFAULT_TRUST_VARIABLES = ("github_repository_id", "github_owner_id", "purpose_contexts")
# Service-account roles that let a principal act as, or mint tokens for, an identity.
IMPERSONATION_ROLES = ("roles/iam.serviceAccountTokenCreator", "roles/iam.serviceAccountUser")
IMPERSONATION_BINDING = {
    "for_each": "${local.impersonation_grants}",
    "service_account_id": "${local.service_account_names[each.value.purpose]}",
    "role": "roles/iam.serviceAccountTokenCreator",
    "member": "${each.value.member}",
}
IMPERSONATION_PURPOSE_RULE = 'contains(["release_scan", "deploy", "destroy"], purpose) && length(members) > 0'
IMPERSONATION_MEMBER_RULE = 'can(regex("^(user|group|serviceAccount):'
FEDERATED_PURPOSE_RULE = 'contains(["build", "validate"], purpose) && length(contexts) > 0'
ALLOWED_WIF_RESOURCES = frozenset({"packer_build_wif", "validate_wif"})
# Build may act as itself for the image export; no other self or cross grant exists.
BUILD_SELF_GRANTS = frozenset({"packer_build_act_as_self", "packer_build_token_creator_self"})
# Build may also attach the role-less builder VM identity to its builders (#3063).
# This grant has exactly one shape: act-as only, on that identity, for build only.
BUILDER_VM_GRANT = "packer_build_act_as_builder_vm"
BUILDER_VM_BINDING = {
    "service_account_id": "${local.service_account_names.builder_vm}",
    "role": "roles/iam.serviceAccountUser",
    "member": "serviceAccount:${local.service_account_emails.build}",
}
RELEASE_SCAN_MEMBER = re.compile(r"local\.service_account_emails\.release_scan\b")
FORBIDDEN_LIFECYCLE_ROLES = frozenset(
    {
        "roles/compute.admin",
        "roles/compute.imageAdmin",
        "roles/compute.instanceAdmin.v1",
        "roles/compute.storageAdmin",
        "roles/editor",
        "roles/owner",
        "roles/storage.admin",
    }
)
# The exact reviewed predefined roles of the federated build identity (#2878).
APPROVED_BUILD_ROLES = frozenset(
    {
        "roles/compute.instanceAdmin.v1",
        "roles/compute.storageAdmin",
        "roles/iap.tunnelResourceAccessor",
        "roles/cloudbuild.builds.editor",
    }
)
# The exact reviewed predefined roles of the federated validate identity (#2878).
APPROVED_VALIDATE_ROLES = frozenset(
    {
        "roles/iap.tunnelResourceAccessor",
    }
)
# The exact reviewed permissions of the validate custom role (#2878).
APPROVED_VALIDATE_PERMISSIONS = frozenset(
    {
        "compute.disks.create",
        "compute.disks.delete",
        "compute.disks.get",
        "compute.disks.use",
        "compute.disks.useReadOnly",
        "compute.images.get",
        "compute.images.getFromFamily",
        "compute.images.setLabels",
        "compute.images.useReadOnly",
        "compute.instances.create",
        "compute.instances.delete",
        "compute.instances.attachDisk",
        "compute.instances.get",
        "compute.instances.list",
        "compute.instances.reset",
        "compute.instances.setLabels",
        "compute.instances.setMetadata",
        "compute.instances.setTags",
        "compute.machineTypes.get",
        "compute.networks.get",
        "compute.networks.use",
        "compute.projects.get",
        "compute.subnetworks.get",
        "compute.subnetworks.use",
        "compute.zoneOperations.get",
        "compute.zones.get",
        "resourcemanager.projects.get",
        "serviceusage.services.use",
    }
)
FORBIDDEN_VALIDATE_ROLES = frozenset(
    {
        "roles/compute.admin",
        "roles/storage.admin",
        "roles/cloudbuild.builds.editor",
        "roles/iam.serviceAccountAdmin",
        "roles/resourcemanager.projectIamAdmin",
    }
)
FORBIDDEN_VALIDATE_PERMISSIONS = frozenset(
    {"compute.images.create", "compute.images.delete", "compute.images.deprecate"}
)

# One generic template for arbitrary validated contexts. The resolved-plan
# verifier checks the emitted policy and full binding set independently before apply.
PROVIDER_EXPRESSION = '''"assertion.repository == '${var.github_org}/${var.github_repo}' && assertion.repository_id == '${var.github_repository_id}' && assertion.repository_owner_id == '${var.github_owner_id}' && assertion.event_name == 'workflow_dispatch' && (${join(" || ", flatten([
    for purpose, contexts in var.purpose_contexts : [
      for context in contexts : "(assertion.sub == '${local.subject_prefix}:environment:${context.environment}' && assertion.ref == '${context.ref}' && assertion.workflow_ref == '${context.workflow_ref}'${context.reusable_workflow_ref == "" ? "" : " && assertion.job_workflow_ref == '${context.reusable_workflow_ref}'"})"
    ]
  ]))})"'''  # noqa: E501


@dataclass(frozen=True)
class LocalRule:
    """An exact local value: the full expression and the source text the old checker required."""

    name: str
    expression: str
    source_text: str
    reason: str


SUBJECT_PREFIX = LocalRule(
    "subject_prefix",
    'var.github_subject_format == "immutable" ? "repo:${var.github_org}@${var.github_owner_id}/${var.github_repo}'
    '@${var.github_repository_id}" : "repo:${var.github_org}/${var.github_repo}"',
    'subject_prefix = var.github_subject_format == "immutable" ? "repo:${var.github_org}@${var.github_owner_id}/'
    '${var.github_repo}@${var.github_repository_id}" : "repo:${var.github_org}/${var.github_repo}"',
    "Subject prefix must derive from the reviewed format and immutable repository IDs",
)
SUBJECT_MAP = LocalRule(
    "purpose_subjects",
    '{for purpose in ["build", "validate"] : purpose => distinct([for context in lookup(var.purpose_contexts, purpose, '
    '[]) : "${local.subject_prefix}:environment:${context.environment}"])}',
    'for purpose in ["build", "validate"] : purpose => distinct([for context in lookup(var.purpose_contexts, purpose, '
    '[]) : "${local.subject_prefix}:environment:${context.environment}"])',
    "All purpose subjects must derive from the validated context mapping",
)
SUBJECT_PRINCIPALS = LocalRule(
    "purpose_subject_principals",
    '{for purpose, subjects in local.purpose_subjects : purpose => {for sub in subjects : sub => "principal://'
    "iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/${var.name_prefix}"
    '-github/subject/${sub}"}}',
    'sub => "principal://iam.googleapis.com/projects/${var.project_number}/locations/global/workloadIdentityPools/'
    '${var.name_prefix}-github/subject/${sub}"',
    "Bindings must derive exact subject principals from the verified foundation project",
)


def _compact(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


@functools.lru_cache(maxsize=64)
def _canonical(expression: str) -> str:
    """Return the compact rendered value that the parser gives for an expression."""
    tree = Hcl2.lark_parser.parse(f"canonical = {expression}\n")
    return _compact(str(DictTransformer().transform(tree)["canonical"][0]))


def _canonical_fragment(expression: str, marker: str | None = None) -> str:
    """Return the rendered text of an expression fragment, up to an optional marker."""
    rendered = _canonical(expression).removeprefix("${").removesuffix("}")
    return rendered[: rendered.index(marker)] if marker else rendered


def _rendered(value: Any) -> str:
    return _compact(str(value))


def _source_text(path: Path, body: dict[str, Any]) -> str:
    """Return the compact source text of a located block without ``#`` line comments."""
    lines = path.read_text(encoding="utf-8").splitlines()[body["__start_line__"] - 1 : body["__end_line__"]]
    return _compact("\n".join(re.sub(r"#.*$", "", line) for line in lines))


def _keys(value: Any) -> Iterator[str]:
    """Yield every mapping key in a parsed value, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def _mentions(body: dict[str, Any], role: str) -> bool:
    return role in str(attribute(body, "role", ""))


def _has_binding(body: dict[str, Any], binding: dict[str, str]) -> bool:
    return all(attribute(body, key) == expected for key, expected in binding.items())


def _in_dirs(source: ResourceSource, directories: tuple[str, ...]) -> bool:
    return any(source.is_in(directory) for directory in directories)


@dataclass(frozen=True)
class TerraformDirectory:
    """The parsed Terraform files of one module directory."""

    files: tuple[tuple[Path, dict[str, Any]], ...]

    def resources(self, resource_type: str) -> Iterator[tuple[Path, str, dict[str, Any]]]:
        for path, definitions in self.files:
            for block_type, name, body in blocks(definitions, "resource"):
                if block_type == resource_type:
                    yield path, name, body

    def variables(self) -> dict[str, tuple[Path, dict[str, Any]]]:
        return {
            name: (path, body)
            for path, definitions in self.files
            for name, body in named_blocks(definitions, "variable")
        }

    def local_definitions(self, name: str) -> Iterator[tuple[Path, dict[str, Any]]]:
        """Yield ``(path, locals block)`` for each locals block that assigns ``name``."""
        for path, definitions in self.files:
            for entry in definitions.get("locals", []):
                if name in entry:
                    yield path, entry

    def outputs_of(self, file_name: str) -> set[str]:
        return {
            name
            for path, definitions in self.files
            if path.name == file_name
            for name, _ in named_blocks(definitions, "output")
        }

    def role_values(self, name: str) -> set[str] | None:
        """Return the strings of a variable default, or None when the variable is absent."""
        found = self.variables().get(name)
        if found is None:
            return None
        values: set[str] = set()
        for text in strings(attribute(found[1], "default")):
            values.update(_quoted(text) if text.startswith("${") else {text})
        return values


def _quoted(expression: str) -> set[str]:
    return {first or second for first, second in re.findall(r'"([^"]*)"|\'([^\']*)\'', expression)}


def _load(directory: Path) -> tuple[TerraformDirectory | None, list[str]]:
    try:
        files = tuple((path, parse_file(path)) for path in sorted(directory.glob("*.tf")))
    except PARSE_ERRORS as error:
        return None, [f"Terraform source could not be parsed: {type(error).__name__}"]
    return TerraformDirectory(files), []


def _directory_anchor(directory: Path) -> tuple[Path, int] | None:
    """Return the position of the block that evaluates the contracts of a directory.

    The anchor is the first resource or module call without ``count`` or
    ``for_each``, because Checkov drops a block whose count resolves to zero.
    Without such a block, the first block is the anchor. A file that does not
    parse is left out here; the contract reports it.
    """
    unconditional: list[tuple[Path, int]] = []
    conditional: list[tuple[Path, int]] = []
    for path in sorted(directory.glob("*.tf")):
        try:
            definitions = parse_file(path)
        except PARSE_ERRORS:
            continue
        bodies = [body for _, _, body in blocks(definitions, "resource")]
        bodies += [body for _, body in named_blocks(definitions, "module")]
        for body in bodies:
            meta = "count" in body or "for_each" in body
            (conditional if meta else unconditional).append((path, body["__start_line__"]))
    return min(unconditional, default=None) or min(conditional, default=None)


class DirectoryContract(SourcePolicy):
    """A rule over a whole directory, evaluated once by the anchor block of the directory.

    The anchor replaces ``file_contract``: a contract covers every file of the
    directory, and Checkov can drop the first resource of a file.
    """

    directories = TRUST_DIRS

    def __init__(self, *, check_id: str, name: str) -> None:
        super().__init__(check_id=check_id, name=name, resources=("*",))

    def applies(self, source: ResourceSource) -> bool:
        if not _in_dirs(source, self.directories):
            return False
        return _directory_anchor(source.path.parent) == (source.path, source.body.get("__start_line__"))

    def violations(self, source: ResourceSource) -> list[str]:
        directory, errors = _load(source.path.parent)
        return errors or self.contract(directory, source.path.parent)

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        raise NotImplementedError


class ModuleCallAnchor(BaseModuleCheck):
    """Evaluate a directory contract on a module call, for a root without resources."""

    def __init__(self, contract: DirectoryContract) -> None:
        super().__init__(name=contract.name, id=contract.id, categories=contract.categories)
        self.contract = contract

    def scan_module_conf(self, conf: dict[str, Any]) -> CheckResult:
        scanned_file = self.entity_path.rsplit(":", 2)[0]
        if not self._may_apply(scanned_file):
            return CheckResult.UNKNOWN
        try:
            source = self._source(conf, scanned_file)
        except PARSE_ERRORS as error:
            self.details = [f"Terraform source could not be parsed: {type(error).__name__}"]
            return CheckResult.FAILED
        if source is None:
            self.details = ["Terraform source of the module call could not be found"]
            return CheckResult.FAILED
        if not self.contract.applies(source):
            return CheckResult.UNKNOWN
        reasons = self.contract.violations(source)
        self.details = list(dict.fromkeys(reasons))
        return CheckResult.FAILED if reasons else CheckResult.PASSED

    def _may_apply(self, scanned_file: str) -> bool:
        """Return whether a contract directory can contain the file, from its path under the scan root."""
        parent = Path(scanned_file).parent.as_posix().strip("/")
        return any(directory.endswith(parent) for directory in self.contract.directories)

    def _source(self, conf: dict[str, Any], scanned_file: str) -> ResourceSource | None:
        start = conf.get("__start_line__")
        address = conf.get(CustomAttributes.TF_RESOURCE_ADDRESS)
        if self.graph is None or not address:
            return None
        suffix = "/" + scanned_file.lstrip("/")
        for _, node in self.graph.nodes():
            path = str(node.get(CustomAttributes.FILE_PATH, ""))
            if (
                node.get(CustomAttributes.BLOCK_TYPE) == "module"
                and node.get(CustomAttributes.TF_RESOURCE_ADDRESS) == address
                and path.endswith(suffix)
            ):
                for name, body in named_blocks(parse_file(Path(path)), "module"):
                    if body.get("__start_line__") == start:
                        return ResourceSource(Path(path), "module", name, body)
        return None


class Gcp125Blocking(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_400", name="Ensure no GCP trust source waives CKV_GCP_125")

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        # A waiver is a comment, which the parser drops, so this rule reads the file text.
        for file_path, _ in directory.files:
            if "checkov:skip=CKV_GCP_125" in file_path.read_text(encoding="utf-8").replace(" ", ""):
                return ["CKV_GCP_125 must remain blocking"]
        return []


class NoWidePrincipalsOrAudiences(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_403",
            name="Ensure GCP trust sources use no repository-wide principal or alternate audience",
        )

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        for _, definitions in directory.files:
            texts = [*strings(definitions), *_keys(definitions)]
            if any("principalSet://" in text or "allowed_audiences" in text for text in texts):
                return ["Repository-wide principals and alternate audiences are forbidden"]
        return []


class LifecycleRoleVariables(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_413",
            name="Ensure the lifecycle identities use separate deploy and destroy role variables",
        )

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        lifecycle = any(name in ("deploy", "destroy") for _, name, _ in directory.resources("google_service_account"))
        shared = directory.role_values("platform_roles") is not None
        split = directory.role_values("deploy_roles") is not None and directory.role_values("destroy_roles") is not None
        if lifecycle and (shared or not split):
            return ["platform lifecycle identities must use separate deploy_roles and destroy_roles variables (#2084)"]
        return []


class LifecycleRoleContract(DirectoryContract):
    """A rule over the deploy and destroy role sets, when both variables exist."""

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        deploy = directory.role_values("deploy_roles")
        destroy = directory.role_values("destroy_roles")
        if deploy is None or destroy is None:
            return []
        return self.lifecycle(deploy, destroy)

    def lifecycle(self, deploy: set[str], destroy: set[str]) -> list[str]:
        raise NotImplementedError


class LifecycleBroadRoles(LifecycleRoleContract):
    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_414", name="Ensure lifecycle role sets hold no broad role")

    def lifecycle(self, deploy: set[str], destroy: set[str]) -> list[str]:
        return [
            f"{purpose} role set contains release-evidence-bypassing broad roles {sorted(overlap)} (#2084)"
            for purpose, roles in (("deploy", deploy), ("destroy", destroy))
            if (overlap := roles & FORBIDDEN_LIFECYCLE_ROLES)
        ]


class LifecycleIndependentRoles(LifecycleRoleContract):
    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_415", name="Ensure deploy and destroy role sets differ")

    def lifecycle(self, deploy: set[str], destroy: set[str]) -> list[str]:
        return ["deploy and destroy role sets must be independently derived (#2084)"] if deploy == destroy else []


class DestroyNoServiceManagement(LifecycleRoleContract):
    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_416", name="Ensure the destroy role set cannot manage project services")

    def lifecycle(self, deploy: set[str], destroy: set[str]) -> list[str]:
        if "roles/serviceusage.serviceUsageAdmin" in destroy:
            return ["destroy role set must not enable or disable project services (#2084)"]
        return []


def _is_identity_dir(path: Path) -> bool:
    """Return whether a contract directory is the identity module, which holds the role variables."""
    return path.as_posix().endswith("/" + IDENTITY_DIR)


def _exact_set_reasons(label: str, found: set[str] | None, approved: frozenset[str]) -> list[str]:
    """Return why a federated purpose set differs from its exact reviewed set."""
    if found is None:
        return [f"{label} variable is missing; it must hold exactly the reviewed set (#2878)"]
    if found == approved:
        return []
    return [
        f"{label} must be exactly the reviewed set (#2878): "
        f"unreviewed {sorted(found - approved)}, missing {sorted(approved - found)}"
    ]


class ValidateRoles(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_417", name="Ensure the validate role set holds no broad role")

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        if not _is_identity_dir(path):
            return []
        roles = directory.role_values("validate_roles")
        reasons = _exact_set_reasons("validate role set", roles, APPROVED_VALIDATE_ROLES)
        if overlap := (roles or set()) & FORBIDDEN_VALIDATE_ROLES:
            reasons.insert(0, f"validate role set contains forbidden broad roles {sorted(overlap)} (#1699)")
        return reasons


class ValidatePermissions(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_418", name="Ensure the validate permissions cannot create, delete, or promote images"
        )

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        if not _is_identity_dir(path):
            return []
        permissions = directory.role_values("validate_permissions")
        reasons = _exact_set_reasons("validate permission set", permissions, APPROVED_VALIDATE_PERMISSIONS)
        if overlap := (permissions or set()) & FORBIDDEN_VALIDATE_PERMISSIONS:
            reasons.insert(
                0, f"validate permission set crosses image-build/promotion authority {sorted(overlap)} (#1699)"
            )
        return reasons


class BuildRoles(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_419", name="Ensure the build role set has no project-wide storage admin")

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        if not _is_identity_dir(path):
            return []
        roles = directory.role_values("build_roles")
        reasons = _exact_set_reasons("build role set", roles, APPROVED_BUILD_ROLES)
        if "roles/storage.admin" in (roles or set()):
            reasons.insert(0, "build role set must use resource-scoped GCS grants, not roles/storage.admin (#1699)")
        return reasons


class TrustAnchorsNoDefault(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_420", name="Ensure the federation trust anchors have no default")

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        variables = directory.variables()
        return [
            f"{name} must have no default; a deployment without GitHub sets it explicitly (ADR-069)"
            for name in NO_DEFAULT_TRUST_VARIABLES
            if name in variables and "default" in variables[name][1]
        ]


class ValidationContract(DirectoryContract):
    """A variable whose validation condition must hold fixed source fragments.

    Each fragment must be in the source text of the variable block, as the old
    checker required, and in the rendered text of one validation condition, so
    prose or a comment cannot satisfy it.
    """

    variable = ""
    fragments: tuple[tuple[str, str], ...] = ()
    reason = ""

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        found = directory.variables().get(self.variable)
        if found is None:
            return []
        source_text = _source_text(*found)
        conditions = [_rendered(attribute(block, "condition", "")) for block in found[1].get("validation", [])]
        for fragment, rendered in self.fragments:
            if _compact(fragment) not in source_text or not any(rendered in condition for condition in conditions):
                return [self.reason]
        return []


class PurposeContextsImageOnly(ValidationContract):
    variable = "purpose_contexts"
    reason = "purpose_contexts must admit only build and validate image purposes (ADR-070)"

    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_421", name="Ensure purpose_contexts admits only image purposes")
        self.fragments = ((FEDERATED_PURPOSE_RULE, _canonical_fragment(FEDERATED_PURPOSE_RULE)),)


class ImpersonationPrincipalsClosed(ValidationContract):
    directories = (IDENTITY_DIR,)
    variable = "impersonation_principals"
    reason = (
        "impersonation_principals must admit only release_scan, deploy, and destroy, each with "
        "user:, group:, or serviceAccount: members (ADR-070)"
    )

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_422",
            name="Ensure impersonation_principals admits only lifecycle purposes and members",
        )
        member = IMPERSONATION_MEMBER_RULE + 'MARKER", member))'
        self.fragments = (
            (IMPERSONATION_PURPOSE_RULE, _canonical_fragment(IMPERSONATION_PURPOSE_RULE)),
            (IMPERSONATION_MEMBER_RULE, _canonical_fragment(member, "MARKER")),
        )


class OutputContract(DirectoryContract):
    directories = (IDENTITY_DIR,)

    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_423", name="Ensure the GCP CI identity module publishes purpose outputs")

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        missing = REQUIRED_OUTPUTS - directory.outputs_of("outputs.tf")
        if missing:
            return [f"GCP CI identity module must publish explicit purpose outputs; missing {sorted(missing)} (#1699)"]
        return []


class ResourceRule(DirectoryContract):
    """A rule on each resource of some types in the directory.

    Checkov drops a resource whose ``count`` resolves to zero, so a resource
    callback would miss a disabled grant. The rule reads every parsed resource.
    """

    resource_types: tuple[str, ...] = ()

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        return [
            reason
            for resource_type in self.resource_types
            for file_path, name, body in directory.resources(resource_type)
            if self.subject(name, body)
            for reason in self.resource_violations(file_path, name, body)
        ]

    def subject(self, name: str, body: dict[str, Any]) -> bool:
        return True

    def resource_violations(self, path: Path, name: str, body: dict[str, Any]) -> list[str]:
        raise NotImplementedError


class ProviderCondition(ResourceRule):
    resource_types = ("google_iam_workload_identity_pool_provider",)

    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_401", name="Ensure the GitHub provider renders the exact claim contract")

    def resource_violations(self, path: Path, name: str, body: dict[str, Any]) -> list[str]:
        value = attribute(body, "attribute_condition")
        exact = isinstance(value, str) and _rendered(value) == _canonical(PROVIDER_EXPRESSION)
        if exact and _compact(f"attribute_condition = {PROVIDER_EXPRESSION}") in _source_text(path, body):
            return []
        return ["Provider must render the exact generic repository/owner/subject/ref/workflow tuple contract"]


class ProviderIssuer(ResourceRule):
    resource_types = ("google_iam_workload_identity_pool_provider",)

    def __init__(self) -> None:
        super().__init__(check_id="CKV_SHIFTER_402", name="Ensure the GitHub provider uses the GitHub OIDC issuer")

    def resource_violations(self, path: Path, name: str, body: dict[str, Any]) -> list[str]:
        oidc = [block for block in body.get("oidc", []) if isinstance(block, dict)]
        if oidc and all(attribute(block, "issuer_uri") == GITHUB_ISSUER for block in oidc):
            return []
        return ["Provider must use the GitHub OIDC issuer"]


class FederationContract(DirectoryContract):
    """A rule that holds when the directory defines a GitHub provider."""

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        if not any(directory.resources("google_iam_workload_identity_pool_provider")):
            return []
        return self.federation(directory)

    def federation(self, directory: TerraformDirectory) -> list[str]:
        raise NotImplementedError


class ExactLocal(FederationContract):
    """A local that must equal one reviewed expression."""

    def __init__(self, *, check_id: str, name: str, rule: LocalRule) -> None:
        super().__init__(check_id=check_id, name=name)
        self.rule = rule

    def federation(self, directory: TerraformDirectory) -> list[str]:
        definitions = list(directory.local_definitions(self.rule.name))
        expected = _canonical(self.rule.expression)
        exact = all(
            _rendered(attribute(entry, self.rule.name)) == expected
            and _compact(self.rule.source_text) in _source_text(path, entry)
            for path, entry in definitions
        )
        return [] if definitions and exact else [self.rule.reason]


class PurposeBindings(FederationContract):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_407", name="Ensure each image purpose binds only its own subjects and service account"
        )

    def federation(self, directory: TerraformDirectory) -> list[str]:
        members = [(name, body) for _, name, body in directory.resources("google_service_account_iam_member")]
        return [
            f"{purpose} must bind only its own subjects and service account"
            for purpose in PURPOSES
            if not self._bound(purpose, members)
        ]

    @staticmethod
    def _bound(purpose: str, members: list[tuple[str, dict[str, Any]]]) -> bool:
        name = "packer_build_wif" if purpose == "build" else purpose + "_wif"
        binding = {
            "for_each": f"${{local.purpose_subject_principals.{purpose}}}",
            "service_account_id": f"${{local.service_account_names.{purpose}}}",
            "role": WIF_ROLE,
            "member": "${each.value}",
        }
        bodies = [body for member, body in members if member == name]
        return bool(bodies) and all(_has_binding(body, binding) for body in bodies)


class FederationImageOnly(ResourceRule):
    resource_types = ("google_service_account_iam_member",)

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_408", name="Ensure only image purposes bind Workload Identity Federation"
        )

    def subject(self, name: str, body: dict[str, Any]) -> bool:
        return _mentions(body, WIF_ROLE)

    def resource_violations(self, path: Path, name: str, body: dict[str, Any]) -> list[str]:
        if name in ALLOWED_WIF_RESOURCES:
            return []
        return [f"{name}: only image purposes (build, validate) may bind Workload Identity Federation (ADR-070)"]


# The closed inventory of project IAM grants in the identity module. Each grant
# names one purpose identity, and each custom role is one reviewed definition.
PROJECT_IAM_MEMBERS = {
    "packer_build_roles": "build",
    "image_export_policy_reader": "build",
    "validate_roles": "validate",
    "deploy_roles": "deploy",
    "destroy_roles": "destroy",
    "deploy_kms": "deploy",
    "destroy_kms": "destroy",
    "deploy_identity_platform": "deploy",
    "deploy_storage": "deploy",
    "destroy_storage": "destroy",
    "deploy_vpn_pool": "deploy",
    "destroy_vpn_pool": "destroy",
    "release_scan_quota_consumer": "release_scan",
}
PROJECT_CUSTOM_ROLES = frozenset(
    {
        "image_export_policy_reader",
        "validate",
        "deploy_kms",
        "destroy_kms",
        "deploy_identity_platform",
        "deploy_storage",
        "destroy_storage",
        "deploy_vpn_pool",
        "destroy_vpn_pool",
    }
)
# Resource kinds that grant authority outside the reviewed member inventory:
# authoritative project or service-account policies, keys, and IAM above the project.
FORBIDDEN_AUTHORITY_KINDS = (
    "google_project_iam_binding",
    "google_project_iam_policy",
    "google_service_account_key",
    "google_service_account_iam_binding",
    "google_service_account_iam_policy",
    "google_organization_iam_",
    "google_folder_iam_",
    "google_billing_account_iam_",
)


_PREFIXED_ROLE = '${"projects/${var.project_id}/roles/${replace(var.name_prefix, "-", "_")}_%s"}'
# The exact source of each federated-purpose project IAM resource. The role sets
# themselves are the variable defaults that CKV_SHIFTER_417 to 419 hold exact.
FEDERATED_IAM_ATTRIBUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("google_project_iam_member", "packer_build_roles"): {
        "for_each": "${local.build_enabled ? toset(var.build_roles) : toset([])}",
        "role": "${each.value}",
    },
    ("google_project_iam_member", "validate_roles"): {
        "for_each": "${local.validate_enabled ? toset(concat(var.validate_roles,['"
        + _PREFIXED_ROLE % "validate"
        + "'])) : toset([])}",
        "role": "${each.value}",
    },
    ("google_project_iam_member", "image_export_policy_reader"): {
        "role": _PREFIXED_ROLE % "image_export_policy_reader",
    },
    ("google_project_iam_custom_role", "image_export_policy_reader"): {"permissions": ["orgpolicy.policy.get"]},
    ("google_project_iam_custom_role", "validate"): {"permissions": "${var.validate_permissions}"},
}
# Module inputs that would replace a reviewed federated role set.
FEDERATED_ROLE_INPUTS = ("build_roles", "validate_roles", "validate_permissions")


def _project_iam_violations(path: Path, kind: str, name: str, body: dict[str, Any]) -> list[str]:
    where = f"{kind}.{name}"
    reasons = [
        f"{where}: {key} must be exactly the reviewed source of the federated purpose (#2878)"
        for key, expected in FEDERATED_IAM_ATTRIBUTES.get((kind, name), {}).items()
        if attribute(body, key) != expected
    ]
    if attribute(body, "project") != CONFIGURED_PROJECT:
        reasons.append(f"{where}: CI capabilities must target the configured deployment project")
    in_identity = path.parent.as_posix().endswith("/" + IDENTITY_DIR)
    if kind == "google_project_iam_custom_role":
        if not in_identity or name not in PROJECT_CUSTOM_ROLES:
            reasons.append(f"{where}: project custom role is not in the reviewed inventory (ADR-070)")
        return reasons
    purpose = PROJECT_IAM_MEMBERS.get(name) if in_identity else None
    if purpose is None:
        reasons.append(f"{where}: project IAM grant is not in the reviewed inventory (ADR-070)")
    elif attribute(body, "member") != f"serviceAccount:${{local.service_account_emails.{purpose}}}":
        reasons.append(f"{where}: project IAM grant must name only the {purpose} purpose identity (ADR-070)")
    return reasons


class ProjectIamInventory(DirectoryContract):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_409",
            name="Ensure CI project IAM is the closed purpose inventory in the configured project",
        )

    def contract(self, directory: TerraformDirectory, path: Path) -> list[str]:
        reasons = []
        for file_path, definitions in directory.files:
            for kind, name, body in blocks(definitions, "resource"):
                if kind in ("google_project_iam_member", "google_project_iam_custom_role"):
                    reasons += _project_iam_violations(file_path, kind, name, body)
                elif kind.startswith(FORBIDDEN_AUTHORITY_KINDS):
                    reasons.append(f"{kind}.{name}: this authority-bearing resource kind is not allowed (ADR-070)")
            for module, body in named_blocks(definitions, "module"):
                reasons += [
                    f"module.{module} must not set {key}; the federated role sets are the reviewed defaults (#2878)"
                    for key in FEDERATED_ROLE_INPUTS
                    if key in body
                ]
        return reasons


class ImpersonationClosed(ResourceRule):
    resource_types = ("google_service_account_iam_member",)

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_410",
            name="Ensure act-as and token grants use the named-principal impersonation resource",
        )

    def subject(self, name: str, body: dict[str, Any]) -> bool:
        if name in BUILD_SELF_GRANTS or name == BUILDER_VM_GRANT:
            return False
        return any(_mentions(body, role) for role in IMPERSONATION_ROLES)

    def resource_violations(self, path: Path, name: str, body: dict[str, Any]) -> list[str]:
        if name == "impersonation" and _has_binding(body, IMPERSONATION_BINDING):
            return []
        return [
            f"{name}: impersonation grants must use the impersonation resource with named principals for "
            "their own purpose identity only (ADR-070)"
        ]


class BuilderVmGrant(ResourceRule):
    resource_types = ("google_service_account_iam_member",)

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_411", name="Ensure only the build identity may act as the builder VM identity"
        )

    def subject(self, name: str, body: dict[str, Any]) -> bool:
        return name == BUILDER_VM_GRANT and any(_mentions(body, role) for role in IMPERSONATION_ROLES)

    def resource_violations(self, path: Path, name: str, body: dict[str, Any]) -> list[str]:
        if _has_binding(body, BUILDER_VM_BINDING):
            return []
        return [
            f"{name}: only the build identity may act as the builder VM identity, "
            "with roles/iam.serviceAccountUser only (#3063)"
        ]


class ReleaseScanQuotaOnly(ResourceRule):
    resource_types = ("google_project_iam_member",)

    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_412",
            name="Ensure the release scanner has only quota consumption on the configured project",
        )

    def subject(self, name: str, body: dict[str, Any]) -> bool:
        return bool(RELEASE_SCAN_MEMBER.search(str(attribute(body, "member", ""))))

    def resource_violations(self, path: Path, name: str, body: dict[str, Any]) -> list[str]:
        if attribute(body, "role") == SCANNER_QUOTA_ROLE and attribute(body, "project") == CONFIGURED_PROJECT:
            return []
        return [
            "release-scan project roles must allow only quota consumption on the configured project; "
            "use resource-scoped data grants (#2789, ADR-070)"
        ]


gcp_125_blocking = Gcp125Blocking()
provider_condition = ProviderCondition()
provider_issuer = ProviderIssuer()
no_wide_principals = NoWidePrincipalsOrAudiences()
subject_prefix = ExactLocal(
    check_id="CKV_SHIFTER_404", name="Ensure the subject prefix uses immutable repository IDs", rule=SUBJECT_PREFIX
)
subject_map = ExactLocal(
    check_id="CKV_SHIFTER_405", name="Ensure purpose subjects derive from the validated contexts", rule=SUBJECT_MAP
)
subject_principals = ExactLocal(
    check_id="CKV_SHIFTER_406",
    name="Ensure subject principals derive from the foundation pool",
    rule=SUBJECT_PRINCIPALS,
)
purpose_bindings = PurposeBindings()
federation_image_only = FederationImageOnly()
project_iam_inventory = ProjectIamInventory()
impersonation_closed = ImpersonationClosed()
builder_vm_grant = BuilderVmGrant()
release_scan_quota_only = ReleaseScanQuotaOnly()
lifecycle_role_variables = LifecycleRoleVariables()
lifecycle_broad_roles = LifecycleBroadRoles()
lifecycle_independent_roles = LifecycleIndependentRoles()
destroy_no_service_management = DestroyNoServiceManagement()
validate_roles = ValidateRoles()
validate_permissions = ValidatePermissions()
build_roles = BuildRoles()
trust_anchors_no_default = TrustAnchorsNoDefault()
purpose_contexts_image_only = PurposeContextsImageOnly()
impersonation_principals_closed = ImpersonationPrincipalsClosed()
output_contract = OutputContract()

CONTRACTS = (
    gcp_125_blocking,
    provider_condition,
    provider_issuer,
    no_wide_principals,
    subject_prefix,
    subject_map,
    subject_principals,
    purpose_bindings,
    federation_image_only,
    project_iam_inventory,
    impersonation_closed,
    builder_vm_grant,
    release_scan_quota_only,
    lifecycle_role_variables,
    lifecycle_broad_roles,
    lifecycle_independent_roles,
    destroy_no_service_management,
    validate_roles,
    validate_permissions,
    build_roles,
    trust_anchors_no_default,
    purpose_contexts_image_only,
    impersonation_principals_closed,
    output_contract,
)
module_call_anchors = [ModuleCallAnchor(contract) for contract in CONTRACTS]
