"""Regression checks for generic source enforcement and resolved apply policy."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from .check_tf_gcp_wif_trust import _strip_hcl_comments, check_file
from .test_resolved_plan import ImpersonationPlanTests, ResolvedPlanTests  # noqa: F401 - existing CI entry point

MODULE = (
    Path(__file__).resolve().parents[2]
    / "platform/terraform/gcp/modules/cicd-oidc-identity"
)


class GenericSourceTests(unittest.TestCase):
    def check_changed(self, before, after, filename="main.tf"):
        sources = {path.name: path.read_text() for path in MODULE.glob("*.tf")}
        self.assertIn(before, "\n".join(sources.values()))
        with tempfile.TemporaryDirectory() as directory:
            module = Path(directory) / MODULE.name
            module.mkdir()
            for name, source in sources.items():
                (module / name).write_text(source.replace(before, after))
            return check_file(module / filename)

    def variable_block(self, name):
        source = (MODULE / "variables.tf").read_text()
        match = re.search(r'variable "' + name + r'" \{.*?^\}', source, re.S | re.M)
        self.assertIsNotNone(match)
        return match.group()

    def check_default_changed(self, name, values):
        block = self.variable_block(name)
        changed, count = re.subn(
            r"default\s*=\s*\[.*?]",
            "default = " + json.dumps(values),
            block,
            flags=re.S,
        )
        self.assertEqual(count, 1)
        return self.check_changed(block, changed)

    def assert_violation(self, violations, reason):
        self.assertTrue(
            any(reason in violation.reason for violation in violations),
            [v.reason for v in violations],
        )

    def test_current_generic_module_passes(self):
        self.assertEqual(
            [error for path in MODULE.glob("*.tf") for error in check_file(path)], []
        )

    def test_immutable_subject_ids_cannot_be_substituted(self):
        self.assertTrue(self.check_changed(
            "${var.github_org}@${var.github_owner_id}", "${var.github_org}@999"
        ))
        self.assertTrue(self.check_changed(
            "${var.github_repo}@${var.github_repository_id}", "${var.github_repo}@999"
        ))

    def test_bypassing_a_claim_gate_is_rejected(self):
        for claim in (
            "sub",
            "ref",
            "workflow_ref",
            "repository_id",
            "repository_owner_id",
        ):
            with self.subTest(claim=claim):
                self.assertTrue(
                    self.check_changed(
                        f"assertion.{claim} ==", f"true || assertion.{claim} =="
                    )
                )

    def test_issuer_or_principal_widening_is_rejected(self):
        for before, after in [
            ("https://token.actions.githubusercontent.com", "https://attacker.example"),
            (
                "principal://iam.googleapis.com/projects/",
                "principalSet://iam.googleapis.com/projects/",
            ),
            (
                "local.purpose_subject_principals.validate",
                "local.purpose_subject_principals.build",
            ),
            (
                "local.service_account_names.validate",
                "local.service_account_names.build",
            ),
        ]:
            with self.subTest(after=after):
                self.assertTrue(self.check_changed(before, after))

    def test_project_iam_requires_the_configured_project(self):
        self.assertTrue(
            self.check_changed("= var.project_id", "= var.unapproved_project_id")
        )

    def test_checkov_waiver_is_rejected(self):
        self.assertTrue(
            self.check_changed(
                "# Purpose-scoped GCP identities",
                "# checkov:skip=CKV_GCP_125:waiver\n# Purpose-scoped GCP identities",
            )
        )

    def test_broad_roles_are_rejected(self):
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
                        purpose
                        + " role set contains release-evidence-bypassing broad roles",
                    )

    def test_validation_cannot_create_delete_or_promote_images(self):
        for permission in (
            "compute.images.create",
            "compute.images.delete",
            "compute.images.deprecate",
        ):
            with self.subTest(permission=permission):
                self.assert_violation(
                    self.check_default_changed("validate_permissions", [permission]),
                    "validate permission set crosses image-build/promotion authority",
                )

    def test_shared_legacy_platform_roles_are_rejected(self):
        source = (MODULE / "variables.tf").read_text()
        addition = '\nvariable "platform_roles" {\n  default = ["roles/viewer"]\n}\n'
        self.assert_violation(
            self.check_changed(source, source + addition),
            "platform lifecycle identities must use separate deploy_roles and destroy_roles",
        )

    def test_validate_broad_roles_are_rejected(self):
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

    def test_build_roles_cannot_have_project_wide_storage_admin(self):
        self.assert_violation(
            self.check_default_changed("build_roles", ["roles/storage.admin"]),
            "build role set must use resource-scoped GCS grants",
        )

    def test_release_scan_cannot_have_a_project_wide_data_role(self):
        resource = (MODULE / "main.tf").read_text()
        addition = '\nresource "google_project_iam_member" "invalid_scan_role" {\n  project = var.project_id\n  role = "roles/viewer"\n  member = "serviceAccount:${local.service_account_emails.release_scan}"\n}\n'
        self.assert_violation(
            self.check_changed(resource, resource + addition),
            "release-scan project roles must allow only quota consumption",
        )

    def test_release_scan_quota_grant_cannot_change_role_or_project(self):
        for before, after in [
            ('role       = "roles/serviceusage.serviceUsageConsumer"', 'role       = "roles/viewer"'),
            ('project    = var.project_id', 'project    = var.other_project_id'),
        ]:
            with self.subTest(after=after):
                self.assert_violation(
                    self.check_changed(before, after),
                    "release-scan project roles must allow only quota consumption",
                )

    def test_impersonation_grant_cannot_be_widened(self):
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
        resource = (MODULE / "main.tf").read_text()
        addition = '\nresource "google_service_account_iam_member" "side_door" {\n  service_account_id = local.service_account_names.deploy\n  role = "roles/iam.serviceAccountUser"\n  member = "user:someone@example.com"\n}\n'
        self.assert_violation(
            self.check_changed(resource, resource + addition),
            "side_door: impersonation grants must use the impersonation resource",
        )

    def test_builder_vm_grant_cannot_be_widened(self):
        grant = 'resource "google_service_account_iam_member" "packer_build_act_as_builder_vm" {'
        source = (MODULE / "main.tf").read_text()
        block = source[source.index(grant):source.index("\n}\n", source.index(grant)) + 3]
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

    def test_impersonation_purposes_and_members_are_closed(self):
        for before, after in [
            ('contains(["release_scan", "deploy", "destroy"], purpose)', 'contains(["release_scan", "deploy", "destroy", "build"], purpose)'),
            ('can(regex("^(user|group|serviceAccount):', 'can(regex("^(user|group|serviceAccount|domain):'),
        ]:
            with self.subTest(after=after):
                self.assert_violation(
                    self.check_changed(before, after, "variables.tf"),
                    "impersonation_principals must admit only release_scan, deploy, and destroy",
                )

    def test_federation_anchors_have_no_default(self):
        for name in ("github_repository_id", "github_owner_id"):
            with self.subTest(name=name):
                before = f'variable "{name}" {{'
                self.assert_violation(
                    self.check_changed(before, before + '\n  default = ""', "inventory.tf"),
                    f"{name} must have no default",
                )
        before = 'variable "purpose_contexts" {'
        self.assert_violation(
            self.check_changed(before, before + "\n  default = {}", "inventory.tf"),
            "purpose_contexts must have no default",
        )

    def test_retired_federated_lifecycle_bindings_and_contexts_are_rejected(self):
        resource = (MODULE / "main.tf").read_text()
        addition = (
            '\nresource "google_service_account_iam_member" "deploy_wif" {\n'
            '  for_each = {}\n'
            '  service_account_id = local.service_account_names.deploy\n'
            '  role = "roles/iam.workloadIdentityUser"\n'
            '  member = "principal://iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/subject/s"\n'
            '}\n'
        )
        self.assert_violation(
            self.check_changed(resource, resource + addition),
            "deploy_wif: only image purposes (build, validate) may bind Workload Identity Federation",
        )
        self.assert_violation(
            self.check_changed(
                'contains(["build", "validate"], purpose)',
                'contains(["build", "validate", "deploy"], purpose)',
                "inventory.tf",
            ),
            "purpose_contexts must admit only build and validate image purposes",
        )

    def test_deploy_and_destroy_role_sets_must_be_independently_derived(self):
        default = re.search(
            r"default\s*=\s*(\[.*?])", self.variable_block("destroy_roles"), re.S
        ).group(1)
        values = json.loads(_strip_hcl_comments(default).replace(",\n  ]", "\n  ]"))
        self.assert_violation(
            self.check_default_changed("deploy_roles", values),
            "deploy and destroy role sets must be independently derived",
        )

    def test_destroy_role_set_cannot_manage_project_services(self):
        self.assert_violation(
            self.check_default_changed(
                "destroy_roles", ["roles/serviceusage.serviceUsageAdmin"]
            ),
            "destroy role set must not enable or disable project services",
        )

    def test_missing_lifecycle_role_variables_is_rejected(self):
        for names in (
            ("deploy_roles",),
            ("destroy_roles",),
            ("deploy_roles", "destroy_roles"),
        ):
            with self.subTest(names=names):
                before = (MODULE / "variables.tf").read_text()
                after = before
                for name in names:
                    after = after.replace(
                        f'variable "{name}"', f'variable "unused_{name}"'
                    )
                self.assert_violation(
                    self.check_changed(before, after),
                    "platform lifecycle identities must use separate deploy_roles and destroy_roles",
                )

    def test_purpose_module_missing_explicit_output_is_rejected(self):
        for name in (
            "workload_identity_provider",
            "packer_build_service_account_email",
            "packer_validate_service_account_email",
            "release_scan_service_account_email",
            "deploy_service_account_email",
            "destroy_service_account_email",
        ):
            with self.subTest(name=name):
                self.assert_violation(
                    self.check_changed(
                        f'output "{name}"', f'output "removed_{name}"', "outputs.tf"
                    ),
                    "GCP CI identity module must publish explicit purpose outputs; missing",
                )


if __name__ == "__main__":
    unittest.main()
