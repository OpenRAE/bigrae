"""Shared source lookup and parsing of the Shifter Checkov policies."""

from __future__ import annotations

import unittest

from scripts.checkov_policies.shifter_terraform_source import parse_expression

from ._harness import evaluated

IDS = ("CKV_SHIFTER_1", "CKV_SHIFTER_2")


def _rds(meta: str, iam_auth: str = "true") -> str:
    return f"""
    variable "on" {{
      default = false
    }}
    resource "aws_db_instance" "main" {{
      {meta}
      iam_database_authentication_enabled = {iam_auth}
      ca_cert_identifier                  = "rds-ca-rsa2048-g1"
    }}
    """


def _outcomes(body: str) -> list[tuple[str, bool]]:
    return sorted((result.check_id, result.passed) for result in evaluated({"main.tf": body}, *IDS))


class SourceLookupTest(unittest.TestCase):
    def test_for_each_key_with_colons_resolves_its_source(self) -> None:
        body = _rds('for_each = toset(["arn:aws:rds:us-east-2:1:db:a"])')
        self.assertEqual(_outcomes(body), [(IDS[0], True), (IDS[1], True)])

    def test_count_index_resolves_its_source(self) -> None:
        self.assertEqual(_outcomes(_rds("count = 1")), [(IDS[0], True), (IDS[1], True)])

    def test_resource_with_count_zero_is_checked(self) -> None:
        self.assertIn((IDS[0], False), _outcomes(_rds("count = 0", iam_auth="false")))

    def test_resource_turned_off_by_a_variable_is_checked(self) -> None:
        self.assertIn((IDS[0], False), _outcomes(_rds("count = var.on ? 1 : 0", iam_auth="false")))


class ExpressionGroupingTest(unittest.TestCase):
    def test_grouping_parentheses_are_kept(self) -> None:
        self.assertNotEqual(parse_expression("!(a && b)"), parse_expression("!a && b"))
        self.assertEqual(parse_expression("(p ? q : r) + d"), "${(p ? q : r) + d}")

    def test_parenthesized_structures_stay_structures(self) -> None:
        self.assertEqual(parse_expression("({k = 1})"), {"k": 1})
        self.assertEqual(parse_expression('jsonencode({A = ["s"]})'), {"A": ["s"]})


if __name__ == "__main__":
    unittest.main()
