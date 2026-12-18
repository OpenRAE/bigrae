"""EC2 instance lifecycle IAM scope policies (CKV_SHIFTER_30 to CKV_SHIFTER_33)."""

from __future__ import annotations

import unittest

from ._harness import evaluated, reasons

PATH = "platform/terraform/modules/provisioner-iam/main.tf"
IDS = ("CKV_SHIFTER_30", "CKV_SHIFTER_31", "CKV_SHIFTER_32", "CKV_SHIFTER_33")

SCOPED = """
resource "aws_iam_role_policy" "ec2_provisioning" {
  policy = jsonencode({
    Statement = [
      {
        Sid = "EC2DescribeAndKeyPairOperations"
        Action = [
          "ec2:Describe*",
          "ec2:ImportKeyPair",
          "ec2:DeleteKeyPair"
        ]
        Resource = "*"
      },
      {
        Sid = "EC2TaggedInstanceLifecycle"
        Action = [
          "ec2:StartInstances",
          "ec2:StopInstances",
          "ec2:TerminateInstances",
          "ec2:ModifyInstanceAttribute",
          "ec2:ModifyInstanceMetadataOptions"
        ]
        Resource = "arn:aws:ec2:${local.region}:${local.account_id}:instance/*"
        Condition = {
          StringEquals = {
            "ec2:ResourceTag/shifter:system"      = "shifter"
            "ec2:ResourceTag/shifter:environment" = var.environment
            "ec2:ResourceTag/ManagedBy"           = "terraform"
          }
        }
      }
    ]
  })
}
"""


def _policy(statement: str, kind: str = "aws_iam_role_policy") -> str:
    return f"""
    resource "{kind}" "ec2_provisioning" {{
      policy = jsonencode({{
        Statement = [
          {statement}
        ]
      }})
    }}
    """


def _reasons(body: str) -> list[str]:
    return reasons({PATH: body}, *IDS)


class IamEc2ScopePolicyTest(unittest.TestCase):
    def test_wildcard_lifecycle_statement_is_rejected(self) -> None:
        found = _reasons(
            _policy(
                """
                {
                  Action = [
                    "ec2:StartInstances",
                    "ec2:StopInstances",
                    "ec2:TerminateInstances",
                    "ec2:Describe*"
                  ]
                  Resource = "*"
                }
                """
            )
        )
        self.assertTrue(any("must not use Resource=*" in reason for reason in found))
        self.assertTrue(any("must be scoped to EC2 instance ARNs" in reason for reason in found))
        self.assertTrue(any("ec2:ResourceTag/shifter:system" in reason for reason in found))
        self.assertTrue(any("Describe APIs must stay separate" in reason for reason in found))

    def test_scoped_lifecycle_statement_passes(self) -> None:
        results = evaluated({PATH: SCOPED}, *IDS)
        self.assertEqual(sorted((r.check_id, r.passed) for r in results), [(i, True) for i in IDS])

    def test_managed_policy_form_is_checked(self) -> None:
        body = SCOPED.replace("aws_iam_role_policy", "aws_iam_policy").replace(
            '"ec2:ResourceTag/ManagedBy"           = "terraform"', ""
        )
        self.assertTrue(any("ec2:ResourceTag/ManagedBy" in reason for reason in _reasons(body)))

    def test_wildcard_lifecycle_action_pattern_is_rejected(self) -> None:
        found = _reasons(_policy('{\n  Action = ["ec2:*Instances"]\n  Resource = "*"\n}'))
        self.assertTrue(any("wildcard action patterns" in reason for reason in found))
        self.assertTrue(any("must not use Resource=*" in reason for reason in found))

    def test_scalar_action_and_list_wildcard_resource_are_rejected(self) -> None:
        found = _reasons(_policy('{\n  Action = "ec2:StopInstances"\n  Resource = ["*"]\n}'))
        self.assertTrue(any("must not use Resource=*" in reason for reason in found))

    def test_tag_keys_under_a_negative_operator_are_rejected(self) -> None:
        body = SCOPED.replace("StringEquals = {", "StringNotEquals = {")
        self.assertTrue(any("ec2:ResourceTag/shifter:system" in reason for reason in _reasons(body)))

    def test_unreadable_policy_document_is_rejected(self) -> None:
        body = 'resource "aws_iam_policy" "ec2_provisioning" {\n  policy = data.aws_iam_policy_document.x.json\n}\n'
        self.assertTrue(any("could not be read" in reason for reason in _reasons(body)))

    def test_other_policies_are_not_in_scope(self) -> None:
        body = SCOPED.replace('"ec2_provisioning"', '"other"').replace(
            "arn:aws:ec2:${local.region}:${local.account_id}:instance/*", "*"
        )
        self.assertEqual(evaluated({PATH: body}, *IDS), [])


if __name__ == "__main__":
    unittest.main()
