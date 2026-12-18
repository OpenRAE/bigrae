"""Portal Secrets Manager CMK decrypt grant policies (CKV_SHIFTER_60, CKV_SHIFTER_61; #52)."""

from __future__ import annotations

import unittest

from ._harness import evaluated, reasons

PATH = "platform/terraform/modules/provisioner-iam/main.tf"
IDS = ("CKV_SHIFTER_60", "CKV_SHIFTER_61")
MISSING = "no attached aws_iam_role_policy satisfies"


def _role(name: str) -> str:
    return f'resource "aws_iam_role" "{name}" {{\n  name = "{name}"\n}}\n'


def _policy(name: str, role: str, statement: str) -> str:
    return f"""
    resource "aws_iam_role_policy" "{name}" {{
      role = aws_iam_role.{role}.id
      policy = jsonencode({{
        Version   = "2012-10-17"
        Statement = [{statement}]
      }})
    }}
    """


# An IAM statement that grants secretsmanager:GetSecretValue.
SM_READ = '{\n  Effect = "Allow"\n  Action = ["secretsmanager:GetSecretValue"]\n  Resource = "*"\n}'


def _kms(
    resource: str, condition: str = "StringEquals", service: str = "secretsmanager.${var.aws_region}.amazonaws.com"
) -> str:
    return f"""{{
      Effect   = "Allow"
      Action   = ["kms:Decrypt", "kms:DescribeKey"]
      Resource = {resource}
      Condition = {{
        {condition} = {{
          "kms:ViaService" = "{service}"
        }}
      }}
    }}"""


def _reasons(body: str) -> list[str]:
    return reasons({PATH: body}, *IDS)


class KmsSecretsGrantPolicyTest(unittest.TestCase):
    def test_role_that_reads_secrets_manager_without_kms_grant_is_rejected(self) -> None:
        found = _reasons(_role("ecs_execution") + _policy("ecs_execution_secrets", "ecs_execution", SM_READ))
        self.assertTrue(any(MISSING in reason for reason in found), found)

    def test_role_that_does_not_read_secrets_manager_is_not_required_to_have_grant(self) -> None:
        logs = '{\n  Effect = "Allow"\n  Action = ["logs:PutLogEvents"]\n  Resource = "*"\n}'
        self.assertEqual(_reasons(_role("log_writer") + _policy("logs", "log_writer", logs)), [])

    def test_unconditioned_wildcard_kms_decrypt_is_rejected(self) -> None:
        statement = '{\n  Effect = "Allow"\n  Action = ["kms:Decrypt"]\n  Resource = "*"\n}'
        found = _reasons(_role("broken") + _policy("broken_kms", "broken", statement))
        self.assertTrue(any("kms:ViaService" in reason for reason in found), found)

    def test_wildcard_kms_action_on_wildcard_resource_is_rejected(self) -> None:
        statement = '{\n  Effect = "Allow"\n  Action = "kms:*"\n  Resource = ["*"]\n}'
        found = _reasons(_role("broken") + _policy("broken_kms", "broken", statement))
        self.assertTrue(any("kms:ViaService" in reason for reason in found), found)

    def test_specific_key_kms_decrypt_without_via_service_passes(self) -> None:
        statement = (
            '{\n  Effect = "Allow"\n  Action = ["kms:Encrypt", "kms:Decrypt"]\n'
            "  Resource = var.engine_secrets_kms_key_arn\n}"
        )
        self.assertEqual(_reasons(_role("engine") + _policy("engine_secrets_kms", "engine", statement)), [])

    def test_correctly_scoped_kms_decrypt_grant_passes(self) -> None:
        body = (
            _role("ecs_execution")
            + _policy("ecs_execution_secrets", "ecs_execution", SM_READ)
            + _policy("ecs_execution_kms", "ecs_execution", _kms("var.secrets_manager_kms_key_arn"))
        )
        results = evaluated({PATH: body}, *IDS)
        self.assertTrue(results)
        self.assertTrue(all(result.passed for result in results))

    def test_alternate_portal_cmk_variable_passes(self) -> None:
        body = (
            _role("ecs_execution")
            + _policy("s", "ecs_execution", SM_READ)
            + _policy("k", "ecs_execution", _kms("var.secrets_kms_key_arn"))
        )
        self.assertEqual(_reasons(body), [])

    def test_wildcard_resource_with_secretsmanager_via_service_passes(self) -> None:
        kms = _kms('"*"', service="secretsmanager.${local.region}.amazonaws.com")
        body = _role("ecs_task") + _policy("secrets_manager", "ecs_task", SM_READ) + _policy("kms", "ecs_task", kms)
        self.assertEqual(_reasons(body), [])

    def test_file_without_iam_role_definition_is_a_noop(self) -> None:
        body = """
        resource "aws_iam_role_policy_attachment" "x" {
          role       = aws_iam_role.somewhere_else.name
          policy_arn = "arn:aws:iam::aws:policy/SomePolicy"
        }
        """
        self.assertEqual(evaluated({PATH: body}, *IDS), [])

    def test_role_using_another_roles_grant_does_not_count(self) -> None:
        body = (
            _role("ecs_execution")
            + _role("ecs_task")
            + _policy("exec_secrets", "ecs_execution", SM_READ)
            + _policy("task_secrets", "ecs_task", SM_READ)
            + _policy("task_kms", "ecs_task", _kms("var.secrets_manager_kms_key_arn"))
        )
        found = _reasons(body)
        self.assertTrue(any("ecs_execution" in reason and MISSING in reason for reason in found), found)
        self.assertFalse(any("aws_iam_role.ecs_task " in reason for reason in found), found)

    def test_substring_var_name_does_not_satisfy(self) -> None:
        body = (
            _role("ecs_task")
            + _policy("secrets", "ecs_task", SM_READ)
            + _policy("wrong_cmk", "ecs_task", _kms("var.engine_secrets_kms_key_arn"))
        )
        self.assertTrue(any(MISSING in reason for reason in _reasons(body)))

    def test_via_service_substring_outside_condition_does_not_satisfy(self) -> None:
        statement = """{
          Sid      = "TODO: add kms:ViaService = secretsmanager.* condition"
          Effect   = "Allow"
          Action   = ["kms:Decrypt"]
          Resource = var.secrets_manager_kms_key_arn
        }"""
        body = (
            _role("ecs_execution") + _policy("s", "ecs_execution", SM_READ) + _policy("k", "ecs_execution", statement)
        )
        self.assertTrue(any(MISSING in reason for reason in _reasons(body)))

    def test_via_service_in_wrong_condition_operator_does_not_satisfy(self) -> None:
        kms = _kms("var.secrets_manager_kms_key_arn", condition="StringNotEquals")
        body = _role("ecs_execution") + _policy("s", "ecs_execution", SM_READ) + _policy("k", "ecs_execution", kms)
        self.assertTrue(any(MISSING in reason for reason in _reasons(body)))

    def test_via_service_for_another_service_does_not_satisfy(self) -> None:
        kms = _kms("var.secrets_manager_kms_key_arn", service="s3.${var.aws_region}.amazonaws.com")
        body = _role("ecs_execution") + _policy("s", "ecs_execution", SM_READ) + _policy("k", "ecs_execution", kms)
        self.assertTrue(any(MISSING in reason for reason in _reasons(body)))

    def test_decrypt_and_condition_in_different_statements_do_not_satisfy(self) -> None:
        split = (
            '{\n  Effect = "Allow"\n  Action = ["kms:Decrypt"]\n  Resource = var.secrets_manager_kms_key_arn\n},\n'
            + _kms('"arn:aws:kms:us-east-2:1:key/other"').replace('"kms:Decrypt", ', "")
        )
        body = _role("ecs_execution") + _policy("s", "ecs_execution", SM_READ) + _policy("k", "ecs_execution", split)
        self.assertTrue(any(MISSING in reason for reason in _reasons(body)))

    def test_module_outside_provisioner_iam_is_not_evaluated(self) -> None:
        body = _role("ecs_execution") + _policy("s", "ecs_execution", SM_READ)
        self.assertEqual(evaluated({"platform/terraform/modules/portal/x/main.tf": body}, *IDS), [])

    def test_unreadable_attached_policy_is_rejected(self) -> None:
        unreadable = """
        resource "aws_iam_role_policy" "opaque" {
          role   = aws_iam_role.ecs_execution.id
          policy = data.aws_iam_policy_document.opaque.json
        }
        """
        body = _role("ecs_execution") + _policy("s", "ecs_execution", SM_READ) + unreadable
        self.assertTrue(any("could not be read" in reason for reason in _reasons(body)))


if __name__ == "__main__":
    unittest.main()
