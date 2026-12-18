"""Range-instance SSM parameter IAM scope policy (CKV_SHIFTER_50; #1178)."""

from __future__ import annotations

import unittest

from ._harness import evaluated, reasons

PATH = "platform/terraform/modules/range/vpc/iam.tf"
ID = "CKV_SHIFTER_50"
CONCRETE = "arn:aws:ssm:us-east-2:123:parameter/shifter/${var.environment}/range/${var.range_id}/*"
ENV_RANGE_WILDCARD = "arn:aws:ssm:us-east-2:123:parameter/shifter/${var.environment}/range/*"
CROSS = "arn:aws:ssm:us-east-2:123:parameter/shifter/*/range/*"


def _policy(action: str, resource: str, name: str = "range_instance_ssm_params", role: str = "range_instance") -> str:
    return f"""
    resource "aws_iam_role_policy" "{name}" {{
      role = aws_iam_role.{role}.id
      policy = jsonencode({{
        Statement = [
          {{
            Action   = {action}
            Resource = {resource}
          }}
        ]
      }})
    }}
    """


def _reasons(body: str) -> list[str]:
    return reasons({PATH: body}, ID)


class IamSsmRangeScopePolicyTest(unittest.TestCase):
    def test_env_and_range_wildcard_on_range_instance_rejected(self) -> None:
        resource = (
            '"arn:aws:ssm:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:'
            'parameter/shifter/*/range/*"'
        )
        found = _reasons(_policy('["ssm:PutParameter", "ssm:GetParameter", "ssm:DeleteParameter"]', resource))
        self.assertTrue(any("wildcard the environment" in r for r in found))
        self.assertTrue(any("concrete range id" in r for r in found))

    def test_env_scoped_range_wildcard_on_range_instance_rejected(self) -> None:
        found = _reasons(_policy('["ssm:GetParameter"]', f'"{ENV_RANGE_WILDCARD}"'))
        self.assertTrue(any("concrete range id" in r for r in found))
        self.assertFalse(any("wildcard the environment" in r for r in found))

    def test_concrete_range_scope_passes(self) -> None:
        results = evaluated({PATH: _policy('["ssm:GetParameter", "ssm:GetParameters"]', f'"{CONCRETE}"')}, ID)
        self.assertEqual([r.passed for r in results], [True])

    def test_provisioner_orchestrator_role_is_ignored(self) -> None:
        body = _policy(
            '["ssm:PutParameter", "ssm:GetParameter"]', f'"{ENV_RANGE_WILDCARD}"', "ssm_parameters", "ecs_task"
        )
        self.assertEqual(_reasons(body), [])

    def test_non_ssm_statement_passes(self) -> None:
        self.assertEqual(_reasons(_policy('["s3:GetObject"]', '"arn:aws:s3:::bucket/*"', "range_instance_s3")), [])

    def test_ssm_wildcard_action_with_cross_range_resource_rejected(self) -> None:
        found = _reasons(_policy('["ssm:Get*"]', f'"{CROSS}"'))
        self.assertTrue(any("wildcard the environment" in r for r in found))

    def test_resource_list_form_rejected(self) -> None:
        found = _reasons(_policy('["ssm:GetParameter"]', f'["{CONCRETE}", "{CROSS}"]'))
        self.assertTrue(any("wildcard the environment" in r for r in found))

    def test_ssm_parameter_action_with_resource_star_rejected(self) -> None:
        self.assertTrue(any("Resource=*" in r for r in _reasons(_policy('["ssm:GetParameter"]', '"*"'))))

    def test_full_wildcard_action_with_resource_star_rejected(self) -> None:
        self.assertTrue(any("Resource=*" in r for r in _reasons(_policy('"*"', '"*"', "range_instance_admin"))))

    def test_full_wildcard_action_with_cross_range_resource_rejected(self) -> None:
        found = _reasons(_policy('"*"', f'"{CROSS}"', "range_instance_admin"))
        self.assertTrue(any("wildcard the environment" in r for r in found))

    def test_non_ssm_action_with_resource_star_passes(self) -> None:
        self.assertEqual(_reasons(_policy('["s3:GetObject"]', '"*"', "range_instance_s3")), [])

    def test_full_wildcard_action_with_concrete_range_resource_passes(self) -> None:
        self.assertEqual(_reasons(_policy('"*"', f'"{CONCRETE}"', "range_instance_admin")), [])

    def test_managed_policy_naming_the_role_is_checked(self) -> None:
        body = _policy('["ssm:GetParameter"]', '"*"', "guest_params").replace("aws_iam_role_policy", "aws_iam_policy")
        body = body.replace("role = aws_iam_role.range_instance.id", 'description = "range_instance parameters"')
        self.assertTrue(any("Resource=*" in r for r in _reasons(body)))

    def test_expression_that_only_mentions_range_id_is_rejected(self) -> None:
        for arn in (
            ENV_RANGE_WILDCARD + '${replace(var.range_id, var.range_id, "")}',
            "arn:aws:ssm:us-east-2:123:parameter/shifter/${var.environment}/range/*/${var.range_id}",
            "arn:aws:ssm:us-east-2:123:parameter/shifter/${var.environment}/range/${var.range_id}*",
            "arn:aws:ssm:us-east-2:123:parameter/shifter/${var.environment}/${var.range_id}",
            "arn:aws:ssm:*:123:parameter/shifter/${var.environment}/range/${var.range_id}/*",
        ):
            with self.subTest(arn=arn):
                found = _reasons(_policy('["ssm:GetParameter"]', f'"{arn}"'))
                self.assertTrue(any("must use the exact ARN" in r for r in found), found)

    def test_unreadable_policy_document_is_rejected(self) -> None:
        body = 'resource "aws_iam_role_policy" "x" {\n  role   = aws_iam_role.range_instance.id\n  policy = var.p\n}\n'
        self.assertTrue(any("could not be read" in r for r in _reasons(body)))


if __name__ == "__main__":
    unittest.main()
