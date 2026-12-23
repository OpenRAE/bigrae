"""GCP workload IAM resource-scope policies (CKV_SHIFTER_300 to CKV_SHIFTER_312).

Two suites:

* ``GcpIamResourceScopePolicyTest`` runs the policies through Checkov on
  synthetic Terraform text and on mutations of the live portal/iam module.
* ``EffectivePermissionMatrixTest`` is the ADR-008-R7 effective-permission
  oracle. It reads the parsed live portal/iam module and asserts each workload
  identity's resource set, plus explicit denied examples.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import textwrap
import unittest

import yaml

from scripts.checkov_policies.shifter_terraform_source import attribute, blocks, local_values, parse_file, strings

from ._harness import REPO_ROOT, evaluated, reasons, scan_tree

IAM = "platform/terraform/gcp/modules/portal/iam"
MAIN = f"{IAM}/main.tf"
NATIVE = f"{IAM}/native_identity.tf"
LIVE_IAM_DIR = REPO_ROOT / IAM
LIVE_MAIN = LIVE_IAM_DIR / "main.tf"
IDS = tuple(f"CKV_SHIFTER_{number}" for number in range(300, 313))

ADVICE = (
    "Bind static access on the named resource or use the exact validated dynamic-secret boundary (ADR-008-R7/#2083)."
)

# A minimal workload-role module with no secret/storage grants. Reused as the
# base for generic negative fixtures; the live module exercises the exact
# dynamic-secret exception graph.
_CLEAN_MODULE = """
locals {
  workload_project_roles = {
    portal = toset(["roles/firebaseauth.viewer", "roles/pubsub.publisher"])
    workers = toset(["roles/pubsub.publisher", "roles/pubsub.subscriber"])
    "ctf-scheduler" = toset(["roles/pubsub.publisher"])
    provisioner = toset(["roles/artifactregistry.reader", "roles/compute.admin"])
  }
}

resource "google_project_iam_member" "workload_roles" {
  for_each = merge([
    for account_name, roles in local.workload_project_roles : {
      for role in roles : "${account_name}:${role}" => {
        account_name = account_name
        role         = role
      }
    }
  ]...)
  project = var.project_id
  role    = each.value.role
  member  = "serviceAccount:${google_service_account.workload[each.value.account_name].email}"
}

"""


def _module(extra: str = "") -> str:
    return _CLEAN_MODULE + textwrap.dedent(extra)


def _reasons(text: str, path: str = MAIN) -> list[str]:
    # Checkov expands a for_each resource into one result per instance, so one
    # reason can repeat. Keep each reason once, in order.
    return list(dict.fromkeys(reasons({path: text}, *IDS)))


def _workload_reason(shape: str, role: str, workload: str) -> str:
    return f"{shape} grants project-level {role} to the {workload} workload identity. {ADVICE}"


def _range_host_reason(role: str) -> str:
    return (
        f"resource grants project-level {role} to a range-host identity. Range guests are participant-reachable; "
        "deliver the artifact via a short-lived signed URL and keep the SA free of project storage roles (#1644)."
    )


def _live_main() -> str:
    return LIVE_MAIN.read_text(encoding="utf-8")


class GcpIamResourceScopePolicyTest(unittest.TestCase):
    def test_native_iam_rejects_unbounded_instance_and_directory_grants(self) -> None:
        source = (LIVE_IAM_DIR / "native_identity.tf").read_text(encoding="utf-8")
        mutations = (
            (
                "resource.name == 'projects/${var.project_id}/instances/${var.cloud_sql_instance_name}'",
                "true",
                "native google_project_iam_member.native_sql must retain exact instance, identity and duty scope",
            ),
            (
                'permissions = ["firebaseauth.users.get"]',
                'permissions = ["firebaseauth.users.get", "firebaseauth.configs.getHashConfig"]',
                "native google_project_iam_custom_role.directory_reader must retain exact instance, identity and "
                "duty scope",
            ),
            (
                '"provisioner-launcher"])',
                '"provisioner-launcher", "migrator"])',
                "native google_project_iam_member.directory_reader must retain exact instance, identity and duty scope",
            ),
            (
                '"serviceAccount:${google_service_account.workload[each.key].email}"',
                '"serviceAccount:${google_service_account.workload["migrator"].email}"',
                "native google_project_iam_member.directory_reader must retain exact instance, identity and duty scope",
            ),
            (
                '"roles/cloudsql.client", "roles/cloudsql.instanceUser"',
                '"roles/cloudsql.client", "roles/owner"',
                "native SQL duty map must grant only connector and IAM login roles",
            ),
            (
                'type            = "CLOUD_IAM_SERVICE_ACCOUNT"',
                'type            = "BUILT_IN"',
                "native google_sql_user.native must retain exact instance, identity and duty scope",
            ),
        )
        for original, replacement, expected in mutations:
            with self.subTest(replacement=replacement):
                self.assertIn(original, source)
                found = reasons({NATIVE: source.replace(original, replacement)}, "CKV_SHIFTER_312")
                self.assertIn(expected, found, "native authority widening must fail the policy")

    def test_clean_module_without_project_secret_grants_passes(self) -> None:
        results = evaluated({MAIN: _CLEAN_MODULE}, *IDS)
        self.assertTrue(results, "the policies must evaluate the clean module")
        self.assertEqual([r for r in results if not r.passed], [])

    def test_forbidden_role_in_local_map_is_rejected(self) -> None:
        # A secretAccessor slipped back into the workers project-role map.
        module = _CLEAN_MODULE.replace(
            'workers = toset(["roles/pubsub.publisher", "roles/pubsub.subscriber"])',
            'workers = toset(["roles/pubsub.publisher", "roles/secretmanager.secretAccessor"])',
        )
        self.assertEqual(
            _reasons(module), [_workload_reason("local role map", "roles/secretmanager.secretAccessor", "workers")]
        )

    def test_forbidden_storage_role_in_map_for_provisioner_is_rejected(self) -> None:
        module = _CLEAN_MODULE.replace(
            'provisioner = toset(["roles/artifactregistry.reader", "roles/compute.admin"])',
            'provisioner = toset(["roles/compute.admin", "roles/storage.objectAdmin"])',
        )
        self.assertEqual(
            _reasons(module), [_workload_reason("local role map", "roles/storage.objectAdmin", "provisioner")]
        )

    def test_literal_forbidden_grant_is_rejected_regardless_of_resource_name(self) -> None:
        # Renaming the resource does not bypass detection: the policy keys on the
        # role + member, not the resource label.
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "totally_innocent_name" {
                  project = var.project_id
                  role    = "roles/storage.objectAdmin"
                  member  = "serviceAccount:${google_service_account.workload["workers"].email}"
                }
                """
            )
        )
        self.assertEqual(found, [_workload_reason("resource", "roles/storage.objectAdmin", "workers")])

    def test_range_host_literal_storage_grant_is_rejected(self) -> None:
        # #1644: the GCE range-host SA is attached to participant-controllable
        # guests, so a project-level storage role on it is a violation.
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "range_host_admin" {
                  project = var.project_id
                  role    = "roles/storage.objectAdmin"
                  member  = "serviceAccount:${google_service_account.range_host.email}"
                }
                """
            )
        )
        self.assertEqual(found, [_range_host_reason("roles/storage.objectAdmin")])

    def test_range_host_inline_toset_objectviewer_is_rejected(self) -> None:
        # The real shape of the #1644 defect: an inline for_each = toset([...roles])
        # with role = each.value. objectViewer is read-only but still forbidden.
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "range_host_roles" {
                  for_each = toset([
                    "roles/logging.logWriter",
                    "roles/monitoring.metricWriter",
                    "roles/storage.objectViewer",
                  ])
                  project = var.project_id
                  role    = each.value
                  member  = "serviceAccount:${google_service_account.range_host.email}"
                }
                """
            )
        )
        self.assertEqual(found, [_range_host_reason("roles/storage.objectViewer")])

    def test_range_host_logging_and_monitoring_only_is_allowed(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "range_host_roles" {
                  for_each = toset([
                    "roles/logging.logWriter",
                    "roles/monitoring.metricWriter",
                  ])
                  project = var.project_id
                  role    = each.value
                  member  = "serviceAccount:${google_service_account.range_host.email}"
                }
                """
            )
        )
        self.assertEqual(found, [])

    def test_range_host_pool_storage_grant_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "range_host_pool_read" {
                  count   = var.range_host_identity_pool_size
                  project = var.project_id
                  role    = "roles/storage.objectViewer"
                  member  = "serviceAccount:${google_service_account.range_host_pool[count.index].email}"
                }
                """
            )
        )
        self.assertEqual(found, [_range_host_reason("roles/storage.objectViewer")])

    def test_range_host_policy_binding_storage_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                data "google_iam_policy" "rh" {
                  binding {
                    role    = "roles/storage.objectViewer"
                    members = ["serviceAccount:${google_service_account.range_host.email}"]
                  }
                }
                """
            )
        )
        self.assertEqual(
            found, ["policy binding grants project-level roles/storage.objectViewer to a range-host identity (#1644)."]
        )

    def test_range_host_custom_role_with_object_read_is_rejected(self) -> None:
        # An object-read custom role (get/list) bound to the range host must fail
        # even though those read perms are not in the workload forbidden set.
        found = _reasons(
            _module(
                """
                resource "google_project_iam_custom_role" "rh_reader" {
                  role_id     = "shifterRangeHostReader"
                  title       = "range host reader"
                  permissions = ["storage.objects.get", "storage.objects.list"]
                }

                resource "google_project_iam_member" "rh_custom" {
                  project = var.project_id
                  role    = google_project_iam_custom_role.rh_reader.id
                  member  = "serviceAccount:${google_service_account.range_host.email}"
                }
                """
            )
        )
        self.assertEqual(
            found, ["custom role rh_reader grants project-level Cloud Storage access to a range-host identity (#1644)."]
        )

    def test_project_secret_accessor_is_rejected_outside_exact_boundary(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "workers_secret" {
                  project = var.project_id
                  role    = "roles/secretmanager.secretAccessor"
                  member  = "serviceAccount:${google_service_account.workload["workers"].email}"
                }
                """
            )
        )
        self.assertEqual(found, [_workload_reason("resource", "roles/secretmanager.secretAccessor", "workers")])

    def test_custom_role_with_forbidden_permissions_bound_to_workload_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_custom_role" "prov_dynamic" {
                  role_id     = "shifterProvDynamic"
                  title       = "prov"
                  permissions = ["secretmanager.secrets.create", "secretmanager.versions.add"]
                }

                resource "google_project_iam_member" "prov_custom" {
                  project = var.project_id
                  role    = google_project_iam_custom_role.prov_dynamic.id
                  member  = "serviceAccount:${google_service_account.workload["provisioner"].email}"
                }
                """
            )
        )
        self.assertEqual(
            found,
            [
                "custom role prov_dynamic grants forbidden secret/object permissions to the provisioner workload "
                "identity at project scope (ADR-008-R7)."
            ],
        )

    def test_custom_role_with_service_account_setiampolicy_bound_to_workload_is_rejected(self) -> None:
        # ADR-008-R7 gateway-identity escalation: project-level SA admin lets the
        # provisioner seize any service account.
        found = _reasons(
            _module(
                """
                resource "google_project_iam_custom_role" "prov_sa_admin" {
                  role_id     = "shifterProvSaAdmin"
                  title       = "prov sa admin"
                  permissions = [
                    "iam.serviceAccounts.create",
                    "iam.serviceAccounts.delete",
                    "iam.serviceAccounts.setIamPolicy",
                  ]
                }

                resource "google_project_iam_member" "prov_sa_admin" {
                  project = var.project_id
                  role    = google_project_iam_custom_role.prov_sa_admin.id
                  member  = "serviceAccount:${google_service_account.workload["provisioner"].email}"
                }
                """
            )
        )
        self.assertEqual(
            found,
            [
                "custom role prov_sa_admin grants forbidden secret/object permissions to the provisioner workload "
                "identity at project scope (ADR-008-R7)."
            ],
        )

    def test_custom_role_with_benign_permissions_is_allowed(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_custom_role" "meta_only" {
                  role_id     = "shifterMetaOnly"
                  title       = "meta"
                  permissions = ["secretmanager.secrets.get", "secretmanager.locations.list"]
                }

                resource "google_project_iam_member" "meta_custom" {
                  project = var.project_id
                  role    = google_project_iam_custom_role.meta_only.id
                  member  = "serviceAccount:${google_service_account.workload["provisioner"].email}"
                }
                """
            )
        )
        self.assertEqual(found, [])

    def test_authoritative_policy_binding_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                data "google_iam_policy" "p" {
                  binding {
                    role    = "roles/storage.objectAdmin"
                    members = ["serviceAccount:${google_service_account.workload["ctf-scheduler"].email}"]
                  }
                }
                """
            )
        )
        self.assertEqual(found, [_workload_reason("policy binding", "roles/storage.objectAdmin", "ctf-scheduler")])

    def test_forbidden_grant_split_across_sibling_files_is_rejected(self) -> None:
        # The role map lives in one file and the for_each resource that consumes
        # it in a sibling file. A forbidden role cannot hide by the split.
        found = reasons(
            {
                f"{IAM}/locals.tf": """
                locals {
                  workload_project_roles = {
                    workers = toset(["roles/pubsub.publisher", "roles/storage.objectAdmin"])
                  }
                }
                """,
                f"{IAM}/members.tf": """
                resource "google_project_iam_member" "workload_roles" {
                  for_each = merge([
                    for account_name, roles in local.workload_project_roles : {
                      for role in roles : "${account_name}:${role}" => {
                        account_name = account_name
                        role         = role
                      }
                    }
                  ]...)
                  project = var.project_id
                  role    = each.value.role
                  member  = "serviceAccount:${google_service_account.workload[each.value.account_name].email}"
                }
                """,
            },
            *IDS,
        )
        self.assertEqual(found, [_workload_reason("local role map", "roles/storage.objectAdmin", "workers")])

    def test_live_module_all_tf_files_pass(self) -> None:
        # Whole-module scan: no sibling file may carry a forbidden grant either.
        results = scan_tree(LIVE_IAM_DIR, IDS)
        self.assertEqual([(r.check_id, r.resource, r.details) for r in results if not r.passed], [])
        self.assertEqual({r.check_id for r in results}, set(IDS), "every policy must evaluate the live module")

    def test_old_broad_dynamic_secret_residuals_are_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "old_portal_residual" {
                  project = var.project_id
                  role    = "roles/secretmanager.secretAccessor"
                  member  = "serviceAccount:${google_service_account.workload["portal"].email}"
                }
                resource "google_project_iam_member" "old_provisioner_residual" {
                  project = var.project_id
                  role    = "roles/secretmanager.admin"
                  member  = "serviceAccount:${google_service_account.workload["provisioner"].email}"
                }
                """
            )
        )
        self.assertCountEqual(
            found,
            [
                _workload_reason("resource", "roles/secretmanager.secretAccessor", "portal"),
                _workload_reason("resource", "roles/secretmanager.admin", "provisioner"),
            ],
        )

    def test_named_boundary_binding_fails_if_its_condition_is_removed(self) -> None:
        broken = _live_main().replace(
            "    expression  = local.portal_dynamic_read_condition",
            "    expression  = true",
        )
        self.assertEqual(
            _reasons(broken),
            [
                "invalid #2083 dynamic-secret binding portal_dynamic_secret_accessor: condition expression must be "
                "exactly local.portal_dynamic_read_condition"
            ],
        )

    def test_named_boundary_rejects_widened_condition_local_definitions(self) -> None:
        cases = {
            "dynamic_secret_project_is_dedicated": (
                "var.dynamic_secret_project_id != var.project_id",
                "var.dynamic_secret_project_id == var.project_id",
            ),
            "canonical_secret_prefix": ("secrets/shifter-${var.environment}-dynamic-", "secrets/"),
            "canonical_participant_secret_prefix": (
                '"${local.canonical_secret_prefix}participant-"',
                '"${local.canonical_secret_prefix}"',
            ),
            "legacy_secret_prefixes": (
                '"projects/${data.google_project.platform.number}/secrets/shifter-range-",',
                '"projects/${data.google_project.platform.number}/secrets/",',
            ),
            "legacy_secret_name_condition": ("\"resource.name.startsWith('${prefix}')\"", "\"resource.name != ''\""),
            "legacy_raes_directory_name_condition": ("-raes-domain-') == ''", "-raes-domain-') != ''"),
            "legacy_secret_version_id": ("resource.name.extract('/secrets/{secret_id}/versions/')", "resource.name"),
            "legacy_participant_secret_condition": (
                "${local.legacy_secret_version_id}.endsWith('-participant-ssh')",
                "${local.legacy_secret_version_id}.endsWith('-ssh')",
            ),
            "dynamic_lifecycle_condition": (
                "resource.name.startsWith('${local.canonical_secret_prefix}')",
                "resource.name != ''",
            ),
            "portal_dynamic_read_condition": (
                "resource.name.startsWith('${local.canonical_participant_secret_prefix}')",
                "resource.name.startsWith('${local.canonical_secret_prefix}')",
            ),
        }
        live = _live_main()
        for name, (closed, widened) in cases.items():
            with self.subTest(name=name):
                self.assertIn(closed, live)
                found = reasons({MAIN: live.replace(closed, widened, 1)}, "CKV_SHIFTER_310")
                self.assertEqual(
                    found, [f"#2083 dynamic-secret condition local {name} differs from the closed definition"]
                )

    def test_named_boundary_rejects_condition_above_google_operator_limit(self) -> None:
        closed = "((${local.legacy_raes_directory_name_condition}) &&"
        broken = _live_main().replace(closed, "(!(${local.legacy_raes_directory_name_condition}) && true &&", 1)
        found = reasons({MAIN: broken}, "CKV_SHIFTER_311")
        self.assertEqual(
            found, ["#2083 legacy portal IAM condition expands to 13 logical operators; Google permits at most 12"]
        )

    def test_named_boundary_rejects_any_extra_creator_permission(self) -> None:
        broken = _live_main().replace(
            'permissions = ["secretmanager.secrets.create"]',
            'permissions = ["secretmanager.secrets.create", "iam.serviceAccounts.setIamPolicy"]',
            1,
        )
        self.assertEqual(
            _reasons(broken),
            ["dynamic_secret_creator must contain only secretmanager.secrets.create in var.dynamic_secret_project_id"],
        )

    def test_named_boundary_rejects_any_extra_lifecycle_permission(self) -> None:
        broken = _live_main().replace(
            '  permissions = [\n    "secretmanager.secrets.delete",',
            '  permissions = [\n    "iam.serviceAccounts.setIamPolicy",\n    "secretmanager.secrets.delete",',
            1,
        )
        self.assertEqual(
            _reasons(broken), ["dynamic_secret_lifecycle permissions/project differ from the closed #2083 set"]
        )

    def test_named_boundary_fails_if_one_required_binding_is_removed(self) -> None:
        broken = re.sub(
            r'resource "google_project_iam_member" "portal_dynamic_secret_accessor" \{.*?^\}',
            "",
            _live_main(),
            count=1,
            flags=re.DOTALL | re.MULTILINE,
        )
        self.assertEqual(
            _reasons(broken),
            ["#2083 dynamic-secret boundary requires exactly one portal_dynamic_secret_accessor resource; found 0"],
        )

    def test_named_boundary_cannot_hide_an_authoritative_multi_member_binding(self) -> None:
        broken = (
            _live_main()
            .replace(
                'resource "google_project_iam_member" "portal_dynamic_secret_accessor"',
                'resource "google_project_iam_binding" "portal_dynamic_secret_accessor"',
            )
            .replace(
                '  member  = "serviceAccount:${google_service_account.workload["portal"].email}"',
                '  members = ["serviceAccount:${google_service_account.workload["portal"].email}", "allUsers"]',
                1,
            )
        )
        prefix = "invalid #2083 dynamic-secret binding portal_dynamic_secret_accessor: "
        self.assertCountEqual(
            _reasons(broken),
            [
                prefix + "must use additive google_project_iam_member",
                prefix + "member must be the portal workload identity",
                prefix + "must not add members or expand with for_each",
            ],
        )

    def test_live_iam_module_passes(self) -> None:
        # Live-state regression: only the exact #2083 dynamic boundary may carry
        # project-level Secret Manager permissions.
        results = evaluated({MAIN: _live_main()}, *IDS)
        self.assertEqual([(r.check_id, r.details) for r in results if not r.passed], [])
        self.assertTrue(results)

    # New edges of the Checkov port.

    def test_unparseable_sibling_file_fails_closed(self) -> None:
        found = reasons({MAIN: _CLEAN_MODULE, f"{IAM}/broken.tf": 'locals {\n  x = "\n'}, "CKV_SHIFTER_309")
        self.assertTrue(any(reason.startswith("Terraform source could not be parsed") for reason in found), found)

    def test_custom_role_defined_in_sibling_file_is_resolved(self) -> None:
        found = reasons(
            {
                f"{IAM}/roles.tf": """
                resource "google_project_iam_custom_role" "prov_dynamic" {
                  role_id     = "shifterProvDynamic"
                  title       = "prov"
                  permissions = ["secretmanager.*"]
                }
                """,
                MAIN: _module(
                    """
                    resource "google_project_iam_member" "prov_custom" {
                      project = var.project_id
                      role    = google_project_iam_custom_role.prov_dynamic.name
                      member  = "serviceAccount:${google_service_account.workload["provisioner"].email}"
                    }
                    """
                ),
            },
            *IDS,
        )
        self.assertEqual(
            found,
            [
                "custom role prov_dynamic grants forbidden secret/object permissions to the provisioner workload "
                "identity at project scope (ADR-008-R7)."
            ],
        )

    def test_range_host_role_set_from_local_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                locals {
                  range_host_roles = toset(["roles/logging.logWriter", "roles/storage.objectViewer"])
                }
                resource "google_project_iam_member" "range_host_roles" {
                  for_each = local.range_host_roles
                  project  = var.project_id
                  role     = each.value
                  member   = "serviceAccount:${google_service_account.range_host.email}"
                }
                """
            )
        )
        self.assertEqual(found, [_range_host_reason("roles/storage.objectViewer")])

    def test_conditional_forbidden_role_expression_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "workers_maybe_admin" {
                  project = var.project_id
                  role    = var.debug ? "roles/secretmanager.admin" : "roles/pubsub.publisher"
                  member  = "serviceAccount:${google_service_account.workload["workers"].email}"
                }
                """
            )
        )
        self.assertEqual(found, [_workload_reason("resource", "roles/secretmanager.admin", "workers")])

    def test_dynamic_condition_block_cannot_condition_the_create_grant(self) -> None:
        broken = _live_main().replace(
            "  role    = google_project_iam_custom_role.dynamic_secret_creator.id\n",
            "  role    = google_project_iam_custom_role.dynamic_secret_creator.id\n"
            '  dynamic "condition" {\n    for_each = []\n    content {\n      title = "x"\n'
            '      expression = "true"\n    }\n  }\n',
            1,
        )
        prefix = "invalid #2083 dynamic-secret binding provisioner_dynamic_secret_create: "
        self.assertCountEqual(
            _reasons(broken),
            [
                prefix + "must not add members or expand with for_each",
                prefix + "create-only parent grant must be unconditioned",
            ],
        )

    def test_duplicate_condition_local_in_sibling_file_is_rejected(self) -> None:
        found = reasons(
            {
                MAIN: _live_main(),
                f"{IAM}/extra.tf": "locals {\n  canonical_secret_prefix_copy = 1\n}\nlocals {\n"
                "  dynamic_secret_project_is_dedicated = true\n}\n",
            },
            "CKV_SHIFTER_310",
        )
        self.assertIn(
            "#2083 dynamic-secret boundary requires exactly one condition local dynamic_secret_project_is_dedicated; "
            "found 2",
            found,
        )

    def test_missing_condition_local_is_rejected(self) -> None:
        broken = _live_main().replace(
            "  legacy_secret_version_id             = \"resource.name.extract('/secrets/{secret_id}/versions/')\"\n",
            "",
            1,
        )
        found = reasons({MAIN: broken}, "CKV_SHIFTER_310")
        self.assertIn(
            "#2083 dynamic-secret boundary requires exactly one condition local legacy_secret_version_id; found 0",
            found,
        )

    def test_policies_ignore_resources_outside_the_iam_module(self) -> None:
        results = evaluated(
            {
                "platform/terraform/gcp/modules/other/main.tf": """
                resource "google_project_iam_member" "x" {
                  project = var.project_id
                  role    = "roles/secretmanager.admin"
                  member  = "serviceAccount:${google_service_account.workload["workers"].email}"
                }
                """
            },
            *IDS,
        )
        self.assertEqual(results, [])

    def test_module_contract_reports_once_per_module(self) -> None:
        results = evaluated({MAIN: _live_main(), NATIVE: (LIVE_IAM_DIR / "native_identity.tf").read_text()}, *IDS)
        for check_id in ("CKV_SHIFTER_302", "CKV_SHIFTER_305", "CKV_SHIFTER_309", "CKV_SHIFTER_312"):
            with self.subTest(check_id=check_id):
                self.assertEqual(len([r for r in results if r.check_id == check_id]), 1)


class IndirectRoleTest(unittest.TestCase):
    """A role or custom-role permission set behind a local or variable is resolved, or fails closed (#2878)."""

    def _found(self, text: str) -> list[str]:
        return _reasons(_module(text))

    def test_workload_role_through_a_local_is_rejected(self) -> None:
        found = self._found(
            """
            locals {
              broad_role = "roles/secretmanager.secretAccessor"
            }

            resource "google_project_iam_member" "alias_role" {
              project = var.project_id
              role    = local.broad_role
              member  = "serviceAccount:${google_service_account.workload["portal"].email}"
            }
            """
        )
        self.assertIn(_workload_reason("resource", "roles/secretmanager.secretAccessor", "portal"), found)

    def test_range_host_role_through_a_local_is_rejected(self) -> None:
        found = self._found(
            """
            locals {
              viewer = "roles/storage.objectViewer"
            }

            resource "google_project_iam_member" "alias_role" {
              project = var.project_id
              role    = local.viewer
              member  = "serviceAccount:${google_service_account.range_host.email}"
            }
            """
        )
        self.assertIn(_range_host_reason("roles/storage.objectViewer"), found)

    def test_opaque_role_fails_closed(self) -> None:
        for member in (
            'google_service_account.workload["workers"].email',
            "google_service_account.range_host.email",
        ):
            for role in ("var.role", "data.external.role.result", 'var.debug ? var.role : "roles/pubsub.publisher"'):
                with self.subTest(member=member, role=role):
                    found = self._found(
                        f"""
                        resource "google_project_iam_member" "opaque" {{
                          project = var.project_id
                          role    = {role}
                          member  = "serviceAccount:${{{member}}}"
                        }}
                        """
                    )
                    self.assertTrue(any("does not resolve to literal roles" in item for item in found), found)

    def test_opaque_role_in_a_policy_binding_fails_closed(self) -> None:
        found = self._found(
            """
            data "google_iam_policy" "opaque" {
              binding {
                role    = var.role
                members = ["serviceAccount:${google_service_account.workload["portal"].email}"]
              }
            }
            """
        )
        self.assertTrue(any("policy binding grants a role to the workload" in item for item in found), found)

    def test_variable_backed_custom_role_fails_closed(self) -> None:
        for member, label in (
            ('google_service_account.workload["portal"].email', "workload identity"),
            ("google_service_account.range_host.email", "range-host identity"),
        ):
            with self.subTest(member=member):
                found = self._found(
                    f"""
                    resource "google_project_iam_custom_role" "opaque" {{
                      project     = var.project_id
                      role_id     = "opaque"
                      title       = "opaque"
                      permissions = var.permissions
                    }}

                    resource "google_project_iam_member" "opaque" {{
                      project = var.project_id
                      role    = google_project_iam_custom_role.opaque.id
                      member  = "serviceAccount:${{{member}}}"
                    }}
                    """
                )
                self.assertTrue(
                    any(f"granted to a {label} has permissions that do not resolve" in item for item in found), found
                )

    def test_custom_role_permissions_through_a_local_are_resolved(self) -> None:
        found = self._found(
            """
            locals {
              perms = ["secretmanager.versions.access"]
            }

            resource "google_project_iam_custom_role" "alias" {
              project     = var.project_id
              role_id     = "alias"
              title       = "alias"
              permissions = local.perms
            }

            resource "google_project_iam_member" "alias" {
              project = var.project_id
              role    = google_project_iam_custom_role.alias.id
              member  = "serviceAccount:${google_service_account.workload["portal"].email}"
            }
            """
        )
        self.assertTrue(any("custom role alias grants forbidden" in item for item in found), found)


class UnattributedPrincipalTest(unittest.TestCase):
    """A project grant whose principal does not resolve to a known identity fails closed (#2878)."""

    def test_computed_workload_key_is_rejected(self) -> None:
        for key in ("var.target", "local.target", "data.external.target.result", 'lower("PORTAL")'):
            with self.subTest(key=key):
                found = _reasons(
                    _module(
                        f"""
                        resource "google_project_iam_member" "computed" {{
                          project = var.project_id
                          role    = "roles/secretmanager.admin"
                          member  = "serviceAccount:${{google_service_account.workload[{key}].email}}"
                        }}
                        """
                    )
                )
                self.assertTrue(any("does not resolve to a known identity" in item for item in found), found)

    def test_each_key_over_an_opaque_for_each_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                resource "google_project_iam_member" "computed" {
                  for_each = var.targets
                  project  = var.project_id
                  role     = "roles/secretmanager.admin"
                  member   = "serviceAccount:${google_service_account.workload[each.key].email}"
                }
                """
            )
        )
        self.assertTrue(any("does not resolve to a known identity" in item for item in found), found)

    def test_opaque_member_and_binding_are_rejected(self) -> None:
        member = """
            resource "google_project_iam_member" "opaque" {
              project = var.project_id
              role    = "roles/storage.objectAdmin"
              member  = var.member
            }
            """
        binding = """
            data "google_iam_policy" "opaque" {
              binding {
                role    = "roles/storage.objectAdmin"
                members = ["serviceAccount:${google_service_account.workload[var.target].email}"]
              }
            }
            """
        for text, shape in ((member, "resource"), (binding, "policy binding")):
            with self.subTest(shape=shape):
                found = _reasons(_module(text))
                self.assertTrue(any(f"{shape} grants a project role to a principal" in item for item in found), found)


class LocalAliasPrincipalTest(unittest.TestCase):
    """Terraform resolves a local to its value, so a local alias names the same principal."""

    def test_workload_alias_grant_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                locals {
                  portal_identity = google_service_account.workload["portal"].email
                }

                resource "google_project_iam_member" "alias_admin" {
                  project = var.project_id
                  role    = "roles/secretmanager.admin"
                  member  = "serviceAccount:${local.portal_identity}"
                }
                """
            )
        )
        self.assertEqual(found, [_workload_reason("resource", "roles/secretmanager.admin", "portal")])

    def test_chained_range_host_alias_grant_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                locals {
                  guest_sa     = google_service_account.range_host.email
                  guest_member = "serviceAccount:${local.guest_sa}"
                }

                resource "google_project_iam_member" "alias_storage" {
                  project = var.project_id
                  role    = "roles/storage.objectViewer"
                  member  = local.guest_member
                }
                """
            )
        )
        self.assertEqual(found, [_range_host_reason("roles/storage.objectViewer")])

    def test_workload_alias_in_policy_binding_is_rejected(self) -> None:
        found = _reasons(
            _module(
                """
                locals {
                  workers_member = "serviceAccount:${google_service_account.workload["workers"].email}"
                }

                data "google_iam_policy" "alias" {
                  binding {
                    role    = "roles/storage.objectAdmin"
                    members = [local.workers_member]
                  }
                }
                """
            )
        )
        self.assertEqual(found, [_workload_reason("policy binding", "roles/storage.objectAdmin", "workers")])

    def test_self_referencing_locals_terminate(self) -> None:
        found = _reasons(
            _module(
                """
                locals {
                  first  = local.second
                  second = local.first
                }

                resource "google_project_iam_member" "loop" {
                  project = var.project_id
                  role    = "roles/logging.logWriter"
                  member  = local.first
                }
                """
            )
        )
        self.assertEqual(found, [])


class EffectivePermissionMatrixTest(unittest.TestCase):
    """ADR-008-R7 effective-permission oracle over the live portal/iam module.

    Expands the parsed module into the computed IAM binding graph -- the
    per-workload project roles, per-bucket roles, named-secret-reader set, and
    literal project grants -- and asserts that graph against an independent
    expected oracle.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = _live_main()
        cls.definitions = parse_file(LIVE_MAIN)
        cls.locals = local_values(cls.definitions)
        cls.project_roles = {
            workload: set(_role_tokens(roles))
            for workload, roles in cls.local("workload_project_roles").items()
            if _role_tokens(roles)
        }
        cls.bucket_roles = cls._bucket_role_graph(cls.local("workload_bucket_bindings"))
        cls.literal_project_grants = cls._literal_project_grants(cls.definitions)
        cls.secret_readers = set(_quoted(cls.local("secret_reader_workloads")))

    @classmethod
    def local(cls, name: str) -> object:
        return attribute(cls.locals, name)

    @staticmethod
    def _bucket_role_graph(expression: str) -> dict[str, set[str]]:
        """Expand workload_bucket_bindings into {workload -> {roles}}."""
        graph: dict[str, set[str]] = {}
        entry = re.compile(r"'workload': '([\w-]+)', 'bucket': '[^']*', 'role': '(roles/[^']+)'")
        for workload, role in entry.findall(expression):
            graph.setdefault(workload, set()).add(role)
        return graph

    @staticmethod
    def _literal_project_grants(definitions: dict) -> set[tuple[str, str]]:
        """Expand literal google_project_iam_member grants into {(workload, role)}."""
        grants: set[tuple[str, str]] = set()
        for kind, _name, body in blocks(definitions, "resource"):
            role = attribute(body, "role")
            if kind not in ("google_project_iam_member", "google_project_iam_binding") or "${" in str(role):
                continue
            for workload in _workloads(body):
                grants.add((workload, role))
        return grants

    def test_guacamole_workload_cannot_borrow_platform_secret_reader_identity(self) -> None:
        self._assert_access_workload_has_no_platform_identity("guacamole-client")

    def test_guacd_workload_cannot_borrow_platform_secret_reader_identity(self) -> None:
        self._assert_access_workload_has_no_platform_identity("guacd")

    def _assert_access_workload_has_no_platform_identity(self, deployment_name: str) -> None:
        """Resolve the rendered Pod's KSA through the real workload/IAM graph."""
        helm = shutil.which("helm")
        self.assertIsNotNone(helm, "helm is required to render the chart")
        result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
            [
                str(helm),
                "template",
                "identity-test",
                "platform/charts/shifter",
                "-f",
                "platform/charts/shifter/values-gcp-dev.yaml",
            ],
            check=True,
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        documents = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
        deployment = next(
            doc for doc in documents if doc.get("kind") == "Deployment" and doc["metadata"]["name"] == deployment_name
        )
        ksa = deployment["spec"]["template"]["spec"]["serviceAccountName"]
        bindings = re.findall(
            r"'([\w-]+)': 'serviceAccount:\$\{var\.workload_identity_pool\}\[shifter-platform/([^\]]+)\]'",
            self.local("workload_identity_members"),
        )
        self.assertTrue(bindings)
        role = next((workload for workload, name in bindings if name == ksa), None)
        # Metadata is reachable independently of token automount. The KSA must
        # not select a GSA that can fetch Django/portal secret bundles.
        self.assertNotIn(role, self.secret_readers)
        self.assertFalse(self.project_roles.get(role, set()) & {"roles/firebaseauth.viewer", "roles/pubsub.publisher"})

    def test_expected_project_roles_per_workload(self) -> None:
        self.assertEqual(
            self.project_roles,
            {
                "portal": {"roles/pubsub.publisher"},
                "workers": {"roles/pubsub.publisher", "roles/pubsub.subscriber"},
                "ctf-scheduler": {"roles/pubsub.publisher"},
                "provisioner": {
                    "roles/artifactregistry.reader",
                    "roles/compute.admin",
                    "roles/pubsub.publisher",
                },
            },
        )

    def test_project_roles_hold_no_secret_or_storage_role(self) -> None:
        for workload, roles in self.project_roles.items():
            for role in roles:
                self.assertFalse(
                    role.startswith(("roles/secretmanager.", "roles/storage.")),
                    f"{workload} carries project-level {role}",
                )

    def test_bucket_role_graph_matches_expected(self) -> None:
        self.assertEqual(
            self.bucket_roles,
            {
                # Portal owns assets and tenant uploads; package writes are
                # scoped to the configured package bucket, never the project.
                "portal": {
                    "roles/storage.objectAdmin",
                    "roles/storage.objectViewer",
                    "roles/storage.objectUser",
                },
                "workers": {"roles/storage.objectViewer"},
                "ctf-scheduler": {"roles/storage.objectViewer"},
                "provisioner": {
                    "roles/storage.objectViewer",
                    "roles/storage.objectAdmin",
                },
            },
        )
        self.assertNotIn("roles/storage.objectAdmin", self.bucket_roles["ctf-scheduler"])

    def test_named_secret_readers_include_the_launch_worker(self) -> None:
        self.assertEqual(self.secret_readers, {"portal", "workers", "ctf-scheduler", "provisioner-launcher"})
        self.assertNotIn("provisioner", self.secret_readers)

    def test_named_secret_reader_binding_uses_accessor_not_admin(self) -> None:
        reader_blocks = [
            body
            for kind, name, body in blocks(self.definitions, "resource")
            if kind == "google_secret_manager_secret_iam_member" and name == "workload_secret_readers"
        ]
        self.assertEqual(len(reader_blocks), 1)
        self.assertEqual(attribute(reader_blocks[0], "role"), "roles/secretmanager.secretAccessor")

    def test_privileged_secrets_are_excluded_from_runtime_workloads(self) -> None:
        # The bundled HCL parser drops grouping parentheses, so it renders
        # ``!(a && b)`` and ``!a && b`` alike. This test reads the source text to
        # keep the negated grouping exact.
        match = re.search(
            r"runtime_secret_reader_keys\s*=\s*\[\s*for key in keys\(var\.runtime_secret_ids\)"
            r"\s*:\s*key\s+if\s+(.+?)\]",
            self.text,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        self.assertEqual(
            " ".join(match.group(1).split()),
            'key != "guacamole-db" && key != "db-migration" && key != "db-provisioner" '
            '&& !(var.cloud_sql_iam_auth && key == "db")',
        )

    def test_provisioner_database_secret_is_bound_only_to_the_launcher(self) -> None:
        expression = self.local("provisioner_database_secret_binding")
        self.assertEqual(
            expression,
            "${var.cloud_sql_iam_auth ? {} : {'provisioner-launcher:db-provisioner': {'workload': "
            "'provisioner-launcher', 'secret_id': '${var.runtime_secret_ids[\"db-provisioner\"]}'}}}",
        )

    def test_migrator_reads_only_app_and_migration_database_secrets(self) -> None:
        match = re.search(r"for key in toset\(\[([^\]]+)\]\)", self.local("migration_secret_bindings"))
        self.assertIsNotNone(match)
        self.assertEqual(set(_quoted(match.group(1))), {"app", "db-migration", "field-encryption"})
        self.assertIn(
            "'migrator': 'serviceAccount:${var.workload_identity_pool}[shifter-platform/migrator]'",
            self.local("workload_identity_members"),
        )

    def test_literal_project_secret_grants_are_conditioned_portal_reads_only(self) -> None:
        self.assertEqual(self.literal_project_grants, {("portal", "roles/secretmanager.secretAccessor")})
        texts = strings(self.definitions)
        self.assertIn("${local.portal_dynamic_read_condition}", texts)
        self.assertTrue(any("local.legacy_participant_secret_condition" in text for text in texts))
        self.assertTrue(any("local.legacy_raes_directory_name_condition" in text for text in texts))
        self.assertTrue(any("resource.name.extract" in text for text in texts))
        results = scan_tree(LIVE_IAM_DIR, IDS)
        self.assertTrue(results)
        self.assertEqual([r for r in results if not r.passed], [])

    def test_legacy_portal_condition_excludes_raes_directory_account_password(self) -> None:
        self.assertIn(
            "shifter-range-{range_scope}-raes-domain-') == ''", self.local("legacy_raes_directory_name_condition")
        )
        self.assertIn(
            "((${local.legacy_raes_directory_name_condition})", self.local("legacy_participant_secret_condition")
        )
        self.assertNotIn("legacy_participant_suffix_condition", self.locals)

    def test_range_host_holds_only_logging_and_monitoring_no_storage(self) -> None:
        # ADR-008-R9 / #1644 effective-permission oracle: the participant-reachable
        # range-host SA carries exactly logging + monitoring writes and no
        # project-level Cloud Storage role of any kind.
        range_host_roles: set[str] = set()
        for kind, _name, body in blocks(self.definitions, "resource"):
            if kind not in ("google_project_iam_member", "google_project_iam_binding"):
                continue
            if any(re.search(r"google_service_account\.range_host(?:_pool)?\b", text) for text in strings(body)):
                range_host_roles.update(_role_tokens([attribute(body, "role"), attribute(body, "for_each")]))
        self.assertEqual(range_host_roles, {"roles/logging.logWriter", "roles/monitoring.metricWriter"})
        for role in range_host_roles:
            self.assertFalse(role.startswith("roles/storage."), f"range host must hold no project storage role: {role}")


def _role_tokens(value: object) -> list[str]:
    return [token for text in strings(value) for token in re.findall(r"roles/[\w.\-]+", text)]


def _quoted(value: object) -> list[str]:
    return [token for text in strings(value) for token in re.findall(r"['\"]([\w-]+)['\"]", text)]


def _workloads(body: dict) -> set[str]:
    pattern = re.compile(r'google_service_account\.workload\[\s*"([\w-]+)"\s*\]')
    return {workload for text in strings(body) for workload in pattern.findall(text)}


if __name__ == "__main__":
    unittest.main()
