"""GCP federation trust and CI identity policies (CKV_SHIFTER_400 to CKV_SHIFTER_423).

The cases mutate the tracked ``cicd-oidc-identity`` module and the
``global/cicd-oidc`` root in a temporary tree, then scan that tree with the
pinned Checkov runner.
"""

from __future__ import annotations

import json
import re
import unittest

from scripts.bootstrap import gcp_resolved_plan as plan
from scripts.checkov_policies.shifter_terraform_source import attribute, named_blocks, parse_file

from ._harness import REPO_ROOT, Result, evaluated, reasons

MODULE_DIR = "platform/terraform/gcp/modules/cicd-oidc-identity"
ROOT_DIR = "platform/terraform/gcp/global/cicd-oidc"
MODULE = REPO_ROOT / MODULE_DIR
IDS = tuple(f"CKV_SHIFTER_{number}" for number in range(400, 424))
MODULE_ONLY_IDS = ("CKV_SHIFTER_422", "CKV_SHIFTER_423")
PURPOSE_RULE = 'contains(["build", "validate"], purpose) && length(contexts) > 0'
PURPOSE_REASON = "purpose_contexts must admit only build and validate image purposes (ADR-070)"


def _sources(directory: str) -> dict[str, str]:
    return {
        f"{directory}/{path.name}": path.read_text(encoding="utf-8")
        for path in sorted((REPO_ROOT / directory).glob("*.tf"))
    }


def _module_text(name: str) -> str:
    return (MODULE / name).read_text(encoding="utf-8")


class GenericSourceTests(unittest.TestCase):
    """The cases of the retired check_tf_gcp_wif_trust static source checker."""

    def check_changed(self, before: str, after: str) -> list[str]:
        sources = _sources(MODULE_DIR)
        self.assertIn(before, "\n".join(sources.values()))
        return reasons({path: text.replace(before, after) for path, text in sources.items()}, *IDS)

    def variable_block(self, name: str) -> str:
        match = re.search(r'variable "' + name + r'" \{.*?^\}', _module_text("variables.tf"), re.S | re.M)
        self.assertIsNotNone(match)
        return match.group()

    def check_default_changed(self, name: str, values: list[str]) -> list[str]:
        block = self.variable_block(name)
        changed, count = re.subn(r"default\s*=\s*\[.*?]", "default = " + json.dumps(values), block, flags=re.S)
        self.assertEqual(count, 1)
        return self.check_changed(block, changed)

    def assert_violation(self, found: list[str], reason: str) -> None:
        self.assertTrue(any(reason in item for item in found), found)

    def test_current_generic_module_passes(self) -> None:
        results = evaluated(_sources(MODULE_DIR), *IDS)
        self.assertEqual([r for r in results if not r.passed], [])
        self.assertEqual(sorted({r.check_id for r in results}), sorted(IDS))

    def test_immutable_subject_ids_cannot_be_substituted(self) -> None:
        for before, after in [
            ("${var.github_org}@${var.github_owner_id}", "${var.github_org}@999"),
            ("${var.github_repo}@${var.github_repository_id}", "${var.github_repo}@999"),
        ]:
            with self.subTest(after=after):
                self.assert_violation(
                    self.check_changed(before, after),
                    "Subject prefix must derive from the reviewed format and immutable repository IDs",
                )

    def test_bypassing_a_claim_gate_is_rejected(self) -> None:
        for claim in ("sub", "ref", "workflow_ref", "repository_id", "repository_owner_id"):
            with self.subTest(claim=claim):
                self.assert_violation(
                    self.check_changed(f"assertion.{claim} ==", f"true || assertion.{claim} =="),
                    "Provider must render the exact generic repository/owner/subject/ref/workflow tuple contract",
                )

    def test_issuer_or_principal_widening_is_rejected(self) -> None:
        for before, after, reason in [
            (
                "https://token.actions.githubusercontent.com",
                "https://attacker.example",
                "Provider must use the GitHub OIDC issuer",
            ),
            (
                "principal://iam.googleapis.com/projects/",
                "principalSet://iam.googleapis.com/projects/",
                "Repository-wide principals and alternate audiences are forbidden",
            ),
            (
                "local.purpose_subject_principals.validate",
                "local.purpose_subject_principals.build",
                "validate must bind only its own subjects and service account",
            ),
            (
                "local.service_account_names.validate",
                "local.service_account_names.build",
                "validate must bind only its own subjects and service account",
            ),
        ]:
            with self.subTest(after=after):
                self.assert_violation(self.check_changed(before, after), reason)

    def test_project_iam_requires_the_configured_project(self) -> None:
        self.assert_violation(
            self.check_changed("= var.project_id", "= var.unapproved_project_id"),
            "CI capabilities must target the configured deployment project",
        )

    def test_project_iam_is_a_closed_purpose_inventory(self) -> None:
        added = {
            "unreviewed grant": (
                'resource "google_project_iam_member" "attacker_token" {\n'
                "  project = var.project_id\n"
                '  role    = "roles/iam.serviceAccountTokenCreator"\n'
                '  member  = "user:attacker@example.com"\n'
                "}\n",
                "google_project_iam_member.attacker_token: project IAM grant is not in the reviewed inventory",
            ),
            "unreviewed custom role": (
                'resource "google_project_iam_custom_role" "extra" {\n'
                "  project     = var.project_id\n"
                '  role_id     = "extra"\n'
                '  title       = "extra"\n'
                '  permissions = ["iam.serviceAccounts.getAccessToken"]\n'
                "}\n",
                "google_project_iam_custom_role.extra: project custom role is not in the reviewed inventory",
            ),
        }
        for kind in ("google_project_iam_binding", "google_service_account_key", "google_organization_iam_member"):
            added[kind] = (f'resource "{kind}" "extra" {{\n  project = var.project_id\n}}\n', f"{kind}.extra")
        for label, (block, reason) in added.items():
            with self.subTest(label=label):
                sources = _sources(MODULE_DIR)
                sources[f"{MODULE_DIR}/extra.tf"] = block
                self.assert_violation(reasons(sources, "CKV_SHIFTER_409"), reason)

    def test_project_iam_grant_must_name_its_purpose_identity(self) -> None:
        role = 'role       = "roles/serviceusage.serviceUsageConsumer"\n'
        before = role + '  member     = "serviceAccount:${local.service_account_emails.release_scan}"'
        after = role + '  member     = "user:attacker@example.com"'
        self.assert_violation(
            self.check_changed(before, after),
            "release_scan_quota_consumer: project IAM grant must name only the release_scan purpose identity",
        )

    def test_checkov_waiver_is_rejected(self) -> None:
        self.assert_violation(
            self.check_changed(
                "# Purpose-scoped GCP identities",
                "# checkov:skip=CKV_GCP_125:waiver\n# Purpose-scoped GCP identities",
            ),
            "CKV_GCP_125 must remain blocking",
        )

    def test_broad_roles_are_rejected(self) -> None:
        for purpose in ("deploy", "destroy"):
            for role in (
                "roles/compute.admin",
                "roles/compute.imageAdmin",
                "roles/compute.instanceAdmin.v1",
                "roles/compute.storageAdmin",
                "roles/storage.admin",
                "roles/editor",
                "roles/owner",
            ):
                with self.subTest(purpose=purpose, role=role):
                    self.assert_violation(
                        self.check_default_changed(purpose + "_roles", [role]),
                        purpose + " role set contains release-evidence-bypassing broad roles",
                    )

    def test_validation_cannot_create_delete_or_promote_images(self) -> None:
        for permission in ("compute.images.create", "compute.images.delete", "compute.images.deprecate"):
            with self.subTest(permission=permission):
                self.assert_violation(
                    self.check_default_changed("validate_permissions", [permission]),
                    "validate permission set crosses image-build/promotion authority",
                )

    def test_shared_legacy_platform_roles_are_rejected(self) -> None:
        source = _module_text("variables.tf")
        addition = '\nvariable "platform_roles" {\n  default = ["roles/viewer"]\n}\n'
        self.assert_violation(
            self.check_changed(source, source + addition),
            "platform lifecycle identities must use separate deploy_roles and destroy_roles",
        )

    def test_validate_broad_roles_are_rejected(self) -> None:
        for role in (
            "roles/compute.admin",
            "roles/storage.admin",
            "roles/cloudbuild.builds.editor",
            "roles/iam.serviceAccountAdmin",
            "roles/resourcemanager.projectIamAdmin",
        ):
            with self.subTest(role=role):
                self.assert_violation(
                    self.check_default_changed("validate_roles", [role]),
                    "validate role set contains forbidden broad roles",
                )

    def test_build_roles_cannot_have_project_wide_storage_admin(self) -> None:
        self.assert_violation(
            self.check_default_changed("build_roles", ["roles/storage.admin"]),
            "build role set must use resource-scoped GCS grants",
        )

    def test_federated_role_sets_are_exact(self) -> None:
        cases = {
            "validate_roles": (
                ["roles/iap.tunnelResourceAccessor", "roles/owner"],
                "validate role set must be exactly",
            ),
            "build_roles": (
                [
                    "roles/compute.instanceAdmin.v1",
                    "roles/compute.storageAdmin",
                    "roles/iap.tunnelResourceAccessor",
                    "roles/cloudbuild.builds.editor",
                    "roles/owner",
                ],
                "build role set must be exactly",
            ),
            "validate_permissions": (
                ["compute.images.get", "iam.serviceAccounts.setIamPolicy"],
                "validate permission set must be exactly",
            ),
        }
        for name, (values, reason) in cases.items():
            with self.subTest(name=name):
                self.assert_violation(self.check_default_changed(name, values), reason)

    def test_plan_verifier_holds_the_reviewed_defaults(self) -> None:
        # CKV_SHIFTER_417 to 419 hold these defaults to the policy sets; the
        # saved-plan verifier must hold the same sets.
        variables = dict(named_blocks(parse_file(MODULE / "variables.tf"), "variable"))
        for name, approved in (
            ("build_roles", plan.APPROVED_BUILD_ROLES),
            ("validate_roles", plan.APPROVED_VALIDATE_ROLES),
            ("validate_permissions", plan.APPROVED_VALIDATE_PERMISSIONS),
        ):
            with self.subTest(name=name):
                self.assertEqual(set(attribute(variables[name], "default")), approved)

    def test_federated_iam_sources_are_exact(self) -> None:
        cases = [
            ('permissions = ["orgpolicy.policy.get"]', 'permissions = ["orgpolicy.policy.get", "iam.roles.update"]'),
            (
                "permissions = var.validate_permissions",
                'permissions = concat(var.validate_permissions, ["iam.roles.update"])',
            ),
            ("toset(var.build_roles) : toset([])", 'toset(concat(var.build_roles, ["roles/owner"])) : toset([])'),
            ("toset(concat(var.validate_roles,", 'toset(concat(var.validate_roles, ["roles/owner"],'),
        ]
        for before, after in cases:
            with self.subTest(after=after):
                self.assert_violation(
                    self.check_changed(before, after), "must be exactly the reviewed source of the federated purpose"
                )

    def test_release_scan_cannot_have_a_project_wide_data_role(self) -> None:
        resource = _module_text("main.tf")
        addition = (
            '\nresource "google_project_iam_member" "invalid_scan_role" {\n  project = var.project_id\n'
            '  role = "roles/viewer"\n  member = "serviceAccount:${local.service_account_emails.release_scan}"\n}\n'
        )
        self.assert_violation(
            self.check_changed(resource, resource + addition),
            "release-scan project roles must allow only quota consumption",
        )

    def test_release_scan_quota_grant_cannot_change_role_or_project(self) -> None:
        for before, after in [
            ('role       = "roles/serviceusage.serviceUsageConsumer"', 'role       = "roles/viewer"'),
            ("project    = var.project_id", "project    = var.other_project_id"),
        ]:
            with self.subTest(after=after):
                self.assert_violation(
                    self.check_changed(before, after),
                    "release-scan project roles must allow only quota consumption",
                )

    def test_impersonation_grant_cannot_be_widened(self) -> None:
        for before, after in [
            ("member             = each.value.member", 'member             = "allUsers"'),
            (
                "service_account_id = local.service_account_names[each.value.purpose]",
                "service_account_id = local.service_account_names.deploy",
            ),
            ("for_each           = local.impersonation_grants", "for_each           = var.extra_grants"),
        ]:
            with self.subTest(after=after):
                self.assert_violation(
                    self.check_changed(before, after),
                    "impersonation grants must use the impersonation resource",
                )
        resource = _module_text("main.tf")
        addition = (
            '\nresource "google_service_account_iam_member" "side_door" {\n'
            "  service_account_id = local.service_account_names.deploy\n"
            '  role = "roles/iam.serviceAccountUser"\n  member = "user:someone@example.com"\n}\n'
        )
        self.assert_violation(
            self.check_changed(resource, resource + addition),
            "side_door: impersonation grants must use the impersonation resource",
        )

    def test_builder_vm_grant_cannot_be_widened(self) -> None:
        grant = 'resource "google_service_account_iam_member" "packer_build_act_as_builder_vm" {'
        source = _module_text("main.tf")
        block = source[source.index(grant) : source.index("\n}\n", source.index(grant)) + 3]
        for before, after in [
            (
                'role               = "roles/iam.serviceAccountUser"',
                'role               = "roles/iam.serviceAccountTokenCreator"',
            ),
            ("${local.service_account_emails.build}", "${local.service_account_emails.validate}"),
            ("local.service_account_names.builder_vm", "local.service_account_names.deploy"),
        ]:
            with self.subTest(after=after):
                self.assertIn(before, block)
                self.assert_violation(
                    self.check_changed(block, block.replace(before, after)),
                    "packer_build_act_as_builder_vm: only the build identity may act as the builder VM identity",
                )

    def test_impersonation_purposes_and_members_are_closed(self) -> None:
        for before, after in [
            (
                'contains(["release_scan", "deploy", "destroy"], purpose)',
                'contains(["release_scan", "deploy", "destroy", "build"], purpose)',
            ),
            ('can(regex("^(user|group|serviceAccount):', 'can(regex("^(user|group|serviceAccount|domain):'),
        ]:
            with self.subTest(after=after):
                self.assert_violation(
                    self.check_changed(before, after),
                    "impersonation_principals must admit only release_scan, deploy, and destroy",
                )

    def test_federation_anchors_have_no_default(self) -> None:
        for name in ("github_repository_id", "github_owner_id"):
            with self.subTest(name=name):
                before = f'variable "{name}" {{'
                self.assert_violation(
                    self.check_changed(before, before + '\n  default = ""'),
                    f"{name} must have no default",
                )
        before = 'variable "purpose_contexts" {'
        self.assert_violation(
            self.check_changed(before, before + "\n  default = {}"),
            "purpose_contexts must have no default",
        )

    def test_retired_federated_lifecycle_bindings_and_contexts_are_rejected(self) -> None:
        resource = _module_text("main.tf")
        addition = (
            '\nresource "google_service_account_iam_member" "deploy_wif" {\n'
            "  for_each = {}\n"
            "  service_account_id = local.service_account_names.deploy\n"
            '  role = "roles/iam.workloadIdentityUser"\n'
            '  member = "principal://iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/subject/s"\n'
            "}\n"
        )
        self.assert_violation(
            self.check_changed(resource, resource + addition),
            "deploy_wif: only image purposes (build, validate) may bind Workload Identity Federation",
        )
        self.assert_violation(
            self.check_changed(
                'contains(["build", "validate"], purpose)', 'contains(["build", "validate", "deploy"], purpose)'
            ),
            "purpose_contexts must admit only build and validate image purposes",
        )

    def test_deploy_and_destroy_role_sets_must_be_independently_derived(self) -> None:
        deploy = self.variable_block("deploy_roles")
        destroy_default = re.search(r"default\s*=\s*\[.*?]", self.variable_block("destroy_roles"), re.S).group()
        changed = re.sub(r"default\s*=\s*\[.*?]", lambda _: destroy_default, deploy, count=1, flags=re.S)
        self.assert_violation(
            self.check_changed(deploy, changed),
            "deploy and destroy role sets must be independently derived",
        )

    def test_destroy_role_set_cannot_manage_project_services(self) -> None:
        self.assert_violation(
            self.check_default_changed("destroy_roles", ["roles/serviceusage.serviceUsageAdmin"]),
            "destroy role set must not enable or disable project services",
        )

    def test_missing_lifecycle_role_variables_is_rejected(self) -> None:
        for names in (("deploy_roles",), ("destroy_roles",), ("deploy_roles", "destroy_roles")):
            with self.subTest(names=names):
                before = _module_text("variables.tf")
                after = before
                for name in names:
                    after = after.replace(f'variable "{name}"', f'variable "unused_{name}"')
                self.assert_violation(
                    self.check_changed(before, after),
                    "platform lifecycle identities must use separate deploy_roles and destroy_roles",
                )

    def test_purpose_module_missing_explicit_output_is_rejected(self) -> None:
        for name in (
            "workload_identity_provider",
            "packer_build_service_account_email",
            "packer_builder_vm_service_account_email",
            "packer_validate_service_account_email",
            "release_scan_service_account_email",
            "deploy_service_account_email",
            "destroy_service_account_email",
        ):
            with self.subTest(name=name):
                self.assert_violation(
                    self.check_changed(f'output "{name}"', f'output "removed_{name}"'),
                    "GCP CI identity module must publish explicit purpose outputs; missing",
                )


class PolicyEdgeTests(unittest.TestCase):
    """New edges: contract anchoring, removed blocks, and fail-closed parsing."""

    def module_with(self, changes: dict[str, str | None]) -> list[str]:
        sources = _sources(MODULE_DIR)
        for name, text in changes.items():
            if text is None:
                sources.pop(f"{MODULE_DIR}/{name}")
            else:
                sources[f"{MODULE_DIR}/{name}"] = text
        return reasons(sources, *IDS)

    def test_removed_outputs_file_is_rejected(self) -> None:
        found = self.module_with({"outputs.tf": None})
        self.assertTrue(any("must publish explicit purpose outputs; missing" in item for item in found), found)

    def test_outputs_moved_out_of_outputs_file_are_rejected(self) -> None:
        moved = _module_text("main.tf") + "\n" + _module_text("outputs.tf")
        found = self.module_with({"outputs.tf": None, "main.tf": moved})
        self.assertTrue(any("must publish explicit purpose outputs; missing" in item for item in found), found)

    def test_removed_purpose_binding_is_rejected(self) -> None:
        main = _module_text("main.tf")
        start = main.index('resource "google_service_account_iam_member" "validate_wif" {')
        end = main.index("\n}\n", start) + 3
        found = self.module_with({"main.tf": main[:start] + main[end:]})
        self.assertIn("validate must bind only its own subjects and service account", found)

    def test_unparseable_module_file_fails_closed(self) -> None:
        found = self.module_with({"broken.tf": 'variable "x" {\n  default = [\n'})
        self.assertTrue(any(item.startswith("Terraform source could not be parsed") for item in found), found)

    def test_module_contract_is_evaluated_once(self) -> None:
        results = evaluated(_sources(MODULE_DIR), *IDS)
        self.assertEqual(sorted(r.check_id for r in results), sorted(IDS))

    def test_waiver_in_a_resource_less_file_is_rejected(self) -> None:
        found = self.module_with({"variables.tf": "# checkov:skip = CKV_GCP_125\n" + _module_text("variables.tf")})
        self.assertIn("CKV_GCP_125 must remain blocking", found)

    def test_parenthesized_validation_bypass_is_rejected(self) -> None:
        inventory = _module_text("inventory.tf")
        self.assertIn(PURPOSE_RULE, inventory)
        widened = 'contains(["build", "validate"], purpose) && (length(contexts) > 0 || true)'
        self.assertIn(PURPOSE_REASON, self.module_with({"inventory.tf": inventory.replace(PURPOSE_RULE, widened)}))

    def test_validation_rule_in_prose_only_is_rejected(self) -> None:
        inventory = _module_text("inventory.tf")
        description = '  description = "Validated exact GitHub execution tuples.'
        self.assertIn(description, inventory)
        changed = inventory.replace(PURPOSE_RULE, "true").replace(
            description, f"  description = <<-EOT\n    {PURPOSE_RULE}\n  EOT\n  # {description}", 1
        )
        self.assertIn(PURPOSE_REASON, self.module_with({"inventory.tf": changed}))

    def test_other_directories_are_not_checked(self) -> None:
        main = _module_text("main.tf").replace("principal://", "principalSet://")
        self.assertEqual(evaluated({"platform/terraform/gcp/modules/other/main.tf": main}, *IDS), [])


class GlobalRootTests(unittest.TestCase):
    """The resource-less global/cicd-oidc root keeps its trust variable rules."""

    def scan(self, before: str = "", after: str = "") -> list[Result]:
        sources = {**_sources(MODULE_DIR), **_sources(ROOT_DIR)}
        root_text = "\n".join(text for path, text in sources.items() if path.startswith(ROOT_DIR))
        self.assertIn(before, root_text)
        changed = {
            path: text.replace(before, after) if before and path.startswith(ROOT_DIR) else text
            for path, text in sources.items()
        }
        return evaluated(changed, *IDS)

    def root_reasons(self, before: str, after: str) -> list[str]:
        return [
            reason
            for result in self.scan(before, after)
            if not result.passed and result.file.startswith("/" + ROOT_DIR)
            for reason in result.details
        ]

    def test_current_root_passes(self) -> None:
        results = self.scan()
        self.assertEqual([r for r in results if not r.passed], [])
        root_ids = sorted({r.check_id for r in results if r.file.startswith("/" + ROOT_DIR)})
        self.assertEqual(root_ids, sorted(set(IDS) - set(MODULE_ONLY_IDS)))

    def test_root_cannot_override_a_federated_role_set(self) -> None:
        before = 'module "cicd_oidc_identity" {\n'
        for key in ("build_roles", "validate_roles", "validate_permissions"):
            with self.subTest(key=key):
                found = self.root_reasons(before, before + f'  {key} = ["roles/owner"]\n')
                self.assertTrue(any(f"must not set {key}" in reason for reason in found), found)

    def test_root_trust_anchor_default_is_rejected(self) -> None:
        before = 'variable "github_owner_id" {'
        self.assertIn(
            "github_owner_id must have no default; a deployment without GitHub sets it explicitly (ADR-069)",
            self.root_reasons(before, before + '\n  default = ""'),
        )

    def test_root_purpose_contexts_is_closed(self) -> None:
        self.assertIn(
            PURPOSE_REASON,
            self.root_reasons('contains(["build", "validate"], purpose)', 'contains(["build", "deploy"], purpose)'),
        )

    def test_module_defect_fails_through_the_root_module_call(self) -> None:
        sources = {**_sources(MODULE_DIR), **_sources(ROOT_DIR)}
        outputs = f"{MODULE_DIR}/outputs.tf"
        sources[outputs] = sources[outputs].replace('output "deploy_service_account_email"', 'output "removed"')
        failed = [r for r in evaluated(sources, *IDS) if not r.passed]
        self.assertEqual([r.check_id for r in failed], ["CKV_SHIFTER_423"])
        self.assertTrue(failed[0].resource.startswith("module.cicd_oidc_identity."), failed[0].resource)

    def test_root_checkov_waiver_is_rejected(self) -> None:
        self.assertIn(
            "CKV_GCP_125 must remain blocking",
            self.root_reasons("# Foundational GitHub", "# checkov:skip=CKV_GCP_125:waiver\n# Foundational GitHub"),
        )


if __name__ == "__main__":
    unittest.main()
