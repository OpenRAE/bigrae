"""Fail-closed comparison of saved Terraform trust against authorized inventory."""

from __future__ import annotations

from typing import Any

# The exact reviewed authority of the federated purposes (#2878). The Checkov
# policy CKV_SHIFTER_417 to 419 holds the Terraform defaults to the same sets.
APPROVED_BUILD_ROLES = frozenset(
    {
        "roles/compute.instanceAdmin.v1",
        "roles/compute.storageAdmin",
        "roles/iap.tunnelResourceAccessor",
        "roles/cloudbuild.builds.editor",
    }
)
APPROVED_VALIDATE_ROLES = frozenset(
    {
        "roles/iap.tunnelResourceAccessor",
    }
)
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
# The custom roles a federated purpose may hold, by role ID suffix after the
# name prefix, with their exact permissions. The export storage role has a
# fixed ID.
IMAGE_EXPORT_POLICY_READER_PERMISSIONS = frozenset({"orgpolicy.policy.get"})
IMAGE_EXPORT_BUCKET_DISCOVERY_ROLE_ID = "packerImageExportBucketDiscovery"
IMAGE_EXPORT_BUCKET_DISCOVERY_PERMISSIONS = frozenset({"storage.buckets.list", "storage.buckets.get"})


def _federated_custom_roles(expected: dict[str, Any]) -> dict[str, frozenset[str]]:
    """Return the exact permissions of each federated custom role ID."""
    prefix = expected["name_prefix"].replace("-", "_")
    return {
        f"{prefix}_validate": APPROVED_VALIDATE_PERMISSIONS,
        f"{prefix}_image_export_policy_reader": IMAGE_EXPORT_POLICY_READER_PERMISSIONS,
        IMAGE_EXPORT_BUCKET_DISCOVERY_ROLE_ID: IMAGE_EXPORT_BUCKET_DISCOVERY_PERMISSIONS,
    }


def _federated_roles(expected: dict[str, Any]) -> dict[str, frozenset[str]]:
    """Return the exact roles that each federated purpose identity may hold in the project."""
    project_roles = f"projects/{expected['project_id']}/roles/"
    prefix = expected["name_prefix"].replace("-", "_")
    return {
        "build": APPROVED_BUILD_ROLES
        | {
            f"{project_roles}{prefix}_image_export_policy_reader",
            f"{project_roles}{IMAGE_EXPORT_BUCKET_DISCOVERY_ROLE_ID}",
        },
        "validate": APPROVED_VALIDATE_ROLES | {f"{project_roles}{prefix}_validate"},
    }


def _service_account_member(name: str) -> str:
    """Return the IAM member string of a service account resource name."""
    return "serviceAccount:" + name.rsplit("/", 1)[-1]


def _unknown(mask: object) -> bool:
    """Return whether a Terraform plan unknown-value mask marks any value as unknown."""
    if isinstance(mask, dict):
        return any(_unknown(value) for value in mask.values())
    if isinstance(mask, list):
        return any(_unknown(value) for value in mask)
    return mask is True


def _provider_errors(value: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    """Return the differences between a resolved WIF provider and its authorized trust."""
    errors = []
    required = {
        "attribute_condition": expected["attribute_condition"],
        "project": expected["project_id"],
        "workload_identity_pool_id": expected["name_prefix"] + "-github",
        "workload_identity_pool_provider_id": "github",
    }
    if any(value.get(key) != wanted for key, wanted in required.items()):
        errors.append("Resolved provider differs from authorized exact trust tuples")
    oidc = value.get("oidc")
    if not isinstance(oidc, list) or len(oidc) != 1:
        errors.append("Provider must use exactly one GitHub OIDC issuer")
    elif oidc[0].get("issuer_uri") != "https://token.actions.githubusercontent.com" or oidc[0].get("allowed_audiences"):
        errors.append("Provider must use GitHub issuer and default provider-specific audience")
    if value.get("attribute_mapping", {}).get("google.subject") != "assertion.sub":
        errors.append("Provider subject mapping is not exact")
    if value.get("disabled") is True or value.get("saml") or value.get("aws") or value.get("x509"):
        errors.append("Provider is disabled or has an unexpected identity source")
    return errors


def _expected_bindings(expected: dict[str, Any]) -> set[tuple[str, str]]:
    """Return the authorized (service account, federated principal) impersonation bindings."""
    prefix = (
        "principal://iam.googleapis.com/projects/"
        + expected["project_number"]
        + "/locations/global/workloadIdentityPools/"
        + expected["name_prefix"]
        + "-github/subject/"
    )
    return {
        (expected["service_accounts"][purpose], prefix + subject)
        for purpose, subjects in expected["purpose_subjects"].items()
        for subject in subjects
    }


def _expected_impersonation(expected: dict[str, Any]) -> set[tuple[str, str]]:
    """Return the authorized (service account, member) token-creator grants (ADR-070)."""
    return {
        (expected["service_accounts"][purpose], member)
        for purpose, members in expected.get("impersonation", {}).items()
        for member in members
    }


FEDERATED_PURPOSES = frozenset({"build", "validate"})


def _unauthorized_account_removal(
    kind: str, actions: list[str], change: dict[str, Any], expected: dict[str, Any]
) -> bool:
    """True for a plain delete of a service account that the record does not authorize."""
    if kind != "google_service_account" or actions != ["delete"]:
        return False
    before = change.get("before")
    if not isinstance(before, dict):
        return False
    name = before.get("name") or f"projects/{before.get('project', '')}/serviceAccounts/{before.get('email', '')}"
    return bool(before.get("email")) and name not in expected["service_accounts"].values()


def _retired_federation_removal(kind: str, actions: list[str], federated: bool) -> bool:
    """True when a GitHub-less migration deletes a legacy WIF pool or provider (ADR-070)."""
    return (
        not federated
        and actions == ["delete"]
        and kind in {"google_iam_workload_identity_pool", "google_iam_workload_identity_pool_provider"}
    )


_FOUNDATION_KINDS = frozenset(
    {
        "google_iam_workload_identity_pool",
        "google_iam_workload_identity_pool_provider",
        "google_service_account",
        "google_storage_bucket",
        "google_project_iam_custom_role",
    }
)
# Resource kinds that grant authority outside the reviewed project IAM members:
# authoritative project policies, service-account keys, and IAM above the project.
_FORBIDDEN_AUTHORITY_PREFIXES = (
    "google_project_iam_binding",
    "google_project_iam_policy",
    "google_project_iam_audit_config",
    "google_service_account_key",
    "google_organization_iam_",
    "google_folder_iam_",
    "google_billing_account_iam_",
)
# The role-less builder VM identity holds no project role (#3063).
_ROLE_LESS_PURPOSES = frozenset({"builder_vm"})
_PROVIDER_TRUST_KEYS = (
    "attribute_condition",
    "attribute_mapping",
    "oidc",
    "project",
    "aws",
    "saml",
    "x509",
    "disabled",
)


def _build_identity_grant(value: dict[str, Any], role: object, expected: dict[str, Any]) -> bool:
    """Return whether a grant is build acting as itself or attaching the builder VM identity.

    Build may act as itself, and may attach the role-less builder VM identity to
    its builders (#3063). No other purpose can impersonate an identity or change
    its key. The provider's exact subjects are the only federation grants in
    this root.
    """
    build = expected["service_accounts"].get("build")
    builder_vm = expected["service_accounts"].get("builder_vm")
    self_member = _service_account_member(build) if build else None
    account = value.get("service_account_id")
    build_self = (
        build
        and account == build
        and value.get("member") == self_member
        and role in {"roles/iam.serviceAccountUser", "roles/iam.serviceAccountTokenCreator"}
    )
    attaches_builder_vm = (
        build
        and builder_vm
        and account == builder_vm
        and value.get("member") == self_member
        and role == "roles/iam.serviceAccountUser"
    )
    return bool(build_self or attaches_builder_vm)


class _PlanInventory:
    """The providers, bindings, grants and errors collected from one plan."""

    def __init__(self, expected: dict[str, Any]) -> None:
        self.expected = expected
        self.federated = any(expected["purpose_subjects"].values())
        self.authorized_grants = _expected_impersonation(expected)
        self.federated_roles = {
            _service_account_member(expected["service_accounts"][purpose]): roles
            for purpose, roles in _federated_roles(expected).items()
            if purpose in expected["service_accounts"]
        }
        self.federated_custom_roles = _federated_custom_roles(expected)
        self.purpose_members = {
            _service_account_member(name)
            for purpose, name in expected["service_accounts"].items()
            if purpose not in _ROLE_LESS_PURPOSES
        }
        self.providers: list[dict[str, Any]] = []
        self.bindings: list[tuple[str, str]] = []
        self.grants: list[tuple[str, str]] = []
        self.errors: list[str] = []

    def add(self, resource: dict[str, Any]) -> None:
        kind = resource.get("type", "")
        change = resource.get("change", {})
        actions = change.get("actions", [])
        if (
            kind in _FOUNDATION_KINDS
            and "delete" in actions
            and not _unauthorized_account_removal(kind, actions, change, self.expected)
            and not _retired_federation_removal(kind, actions, self.federated)
        ):
            self.errors.append("Migration would delete or replace an identity foundation")
        if actions == ["delete"]:
            return
        value = change.get("after")
        if not isinstance(value, dict):
            self.errors.append("Plan contains unknown resource values")
            return
        unknown = change.get("after_unknown", {})
        if kind == "google_iam_workload_identity_pool_provider":
            self.providers.append(value)
            if any(_unknown(unknown.get(key)) for key in _PROVIDER_TRUST_KEYS):
                self.errors.append("Provider trust contains unknown values")
        if kind.startswith("google_service_account_iam_"):
            self._add_service_account_iam(kind, value, unknown)
        elif kind.startswith(_FORBIDDEN_AUTHORITY_PREFIXES):
            self.errors.append(f"Plan contains authority outside the purpose contract: {kind}")
        elif kind in ("google_project_iam_member", "google_project_iam_custom_role"):
            self._add_project_iam(kind, value, unknown)

    def _add_project_iam(self, kind: str, value: dict[str, Any], unknown: dict[str, Any]) -> None:
        """Require project IAM in the configured project, granted only to a purpose identity."""
        member_kind = kind == "google_project_iam_member"
        keys = ("project", "role", "member") if member_kind else ("project", "role_id", "permissions")
        if any(_unknown(unknown.get(key)) for key in keys):
            self.errors.append("Project IAM contains unknown authority")
            return
        if value.get("project") != self.expected["project_id"]:
            self.errors.append("Project IAM must target the configured project")
        if member_kind:
            self._add_project_member(value)
        else:
            self._add_custom_role(value)

    def _add_custom_role(self, value: dict[str, Any]) -> None:
        """Require a federated custom role to have exactly its reviewed permissions."""
        permissions = self.federated_custom_roles.get(value.get("role_id", ""))
        if permissions is not None and set(value.get("permissions") or []) != permissions:
            self.errors.append("A federated custom role must have exactly its reviewed permissions")

    def _add_project_member(self, value: dict[str, Any]) -> None:
        """Require a project role grant to a purpose identity, within its reviewed roles."""
        member = value.get("member")
        if member not in self.purpose_members:
            self.errors.append("Project IAM must grant roles only to an authorized purpose identity")
        roles = self.federated_roles.get(member)
        if roles is not None and value.get("role") not in roles:
            self.errors.append("A federated purpose identity may hold only its reviewed project roles")

    def _add_service_account_iam(self, kind: str, value: dict[str, Any], unknown: dict[str, Any]) -> None:
        if kind != "google_service_account_iam_member":
            self.errors.append("Authoritative service-account IAM policies are outside the purpose contract")
            return
        if any(_unknown(unknown.get(key)) for key in ("role", "member", "service_account_id")):
            self.errors.append("Service-account policy contains unknown authority")
        role = value.get("role")
        grant = (value.get("service_account_id", ""), value.get("member", ""))
        if role == "roles/iam.workloadIdentityUser":
            self.bindings.append(grant)
        elif role == "roles/iam.serviceAccountTokenCreator" and grant in self.authorized_grants:
            self.grants.append(grant)
        elif not _build_identity_grant(value, role, self.expected):
            self.errors.append("Unexpected cross-purpose service-account authority")

    def set_errors(self) -> list[str]:
        """Return the errors of the provider, binding and grant sets."""
        errors = []
        if not self.federated:
            if self.providers:
                errors.append("A deployment without federated subjects must contain no WIF provider")
        elif len(self.providers) != 1:
            errors.append("Plan must contain exactly one inspected WIF provider")
        else:
            errors.extend(_provider_errors(self.providers[0], self.expected))
        if len(self.bindings) != len(set(self.bindings)) or set(self.bindings) != _expected_bindings(self.expected):
            errors.append("Resolved impersonation bindings differ from authorized purposes")
        if len(self.grants) != len(set(self.grants)) or set(self.grants) != self.authorized_grants:
            errors.append("Resolved operator impersonation grants differ from the named principals")
        return errors


def check_resolved_plan(plan: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    """Require the entire provider/binding set, not the first matching resource.

    `expected` is generated from the authorized common record by the bootstrap
    caller, never loaded from an independently supplied policy file. Existing
    obsolete bindings may be deleted; identity foundations cannot be replaced. A service
    account that the record does not authorize may be deleted, for example the builder
    identity of a foundation that builds no images (#2679).
    A record with no federated subjects authorizes no provider (ADR-070); its
    `impersonation` map names the only principals that may mint purpose tokens.
    """
    resources = plan.get("resource_changes")
    if not isinstance(resources, list) or not resources:
        return ["Plan has no inspectable resource changes"]
    inventory = _PlanInventory(expected)
    if any(subjects for purpose, subjects in expected["purpose_subjects"].items() if purpose not in FEDERATED_PURPOSES):
        inventory.errors.append("Lifecycle purposes cannot use GitHub federation (ADR-070)")
    for resource in resources:
        inventory.add(resource)
    return inventory.errors + inventory.set_errors()
