"""RDS IAM authentication and CA pinning policies (CKV_SHIFTER_1, CKV_SHIFTER_2)."""

from __future__ import annotations

import unittest

from ._harness import evaluated, reasons

RDS = "platform/terraform/modules/portal/rds/main.tf"
IDS = ("CKV_SHIFTER_1", "CKV_SHIFTER_2")


def _reasons(body: str) -> list[str]:
    return reasons({RDS: body}, *IDS)


class RdsSecurityPolicyTest(unittest.TestCase):
    def test_rds_instance_without_iam_auth_or_ca_identifier_is_rejected(self) -> None:
        found = _reasons(
            """
            resource "aws_db_instance" "db" {
              identifier = "example"
              engine     = "postgres"
            }
            """
        )
        self.assertIn("missing iam_database_authentication_enabled = true", found)
        self.assertIn("missing ca_cert_identifier", found)

    def test_rds_instance_with_disabled_iam_auth_is_rejected(self) -> None:
        found = _reasons(
            """
            resource "aws_db_instance" "db" {
              identifier                          = "example"
              iam_database_authentication_enabled = false
              ca_cert_identifier                  = var.rds_ca_cert_identifier
            }
            """
        )
        self.assertEqual(found, ["iam_database_authentication_enabled must be literal true"])

    def test_rds_instance_with_variable_iam_auth_is_rejected(self) -> None:
        found = _reasons(
            """
            resource "aws_db_instance" "db" {
              identifier                          = "example"
              iam_database_authentication_enabled = var.rds_iam_auth
              ca_cert_identifier                  = var.rds_ca_cert_identifier
            }
            """
        )
        self.assertEqual(found, ["iam_database_authentication_enabled must be literal true"])

    def test_rds_instance_with_string_true_iam_auth_is_rejected(self) -> None:
        found = _reasons(
            """
            resource "aws_db_instance" "db" {
              iam_database_authentication_enabled = "true"
              ca_cert_identifier                  = var.rds_ca_cert_identifier
            }
            """
        )
        self.assertEqual(found, ["iam_database_authentication_enabled must be literal true"])

    def test_rds_instance_with_empty_ca_identifier_is_rejected(self) -> None:
        found = _reasons(
            """
            resource "aws_db_instance" "db" {
              identifier                          = "example"
              iam_database_authentication_enabled = true
              ca_cert_identifier                  = ""
            }
            """
        )
        self.assertEqual(found, ["ca_cert_identifier must not be empty or null"])

    def test_rds_instance_with_null_ca_identifier_is_rejected(self) -> None:
        found = _reasons(
            """
            resource "aws_db_instance" "db" {
              identifier                          = "example"
              iam_database_authentication_enabled = true
              ca_cert_identifier                  = null
            }
            """
        )
        self.assertEqual(found, ["ca_cert_identifier must not be empty or null"])

    def test_rds_instance_with_iam_auth_and_ca_identifier_passes(self) -> None:
        results = evaluated(
            {
                RDS: """
                resource "aws_db_instance" "db" {
                  identifier                          = "example"
                  iam_database_authentication_enabled = true
                  ca_cert_identifier                  = var.rds_ca_cert_identifier
                }
                """
            },
            *IDS,
        )
        self.assertEqual(sorted((r.check_id, r.passed) for r in results), [(i, True) for i in IDS])

    def test_rds_instance_in_any_file_is_checked(self) -> None:
        found = reasons(
            {"shifter/engine/other/db.tf": 'resource "aws_db_instance" "db" {\n  identifier = "x"\n}\n'},
            *IDS,
        )
        self.assertEqual(len(found), 2)

    def test_non_rds_resources_are_ignored(self) -> None:
        results = evaluated(
            {RDS: 'resource "aws_db_parameter_group" "db" {\n  name = "example"\n}\n'},
            *IDS,
        )
        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
