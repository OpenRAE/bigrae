"""IAM action semantics in the AWS IAM policies (#2878).

IAM action names are case-insensitive, only ``*`` and ``?`` are wildcards, and
an ``Allow`` statement with ``NotAction`` grants every action that it does not
exclude. Each policy must see such an equivalent grant.
"""

from __future__ import annotations

import unittest

from ._harness import reasons

PROVISIONER = "platform/terraform/modules/provisioner-iam/main.tf"
RANGE_IAM = "platform/terraform/modules/range/vpc/iam.tf"
CROSS_RANGE = '"arn:aws:ssm:us-east-2:123:parameter/shifter/*/range/*"'


def _policy(name: str, statement: str, kind: str = "aws_iam_role_policy") -> str:
    return f"""
    resource "{kind}" "{name}" {{
      role = aws_iam_role.example.id
      policy = jsonencode({{
        Version   = "2012-10-17"
        Statement = [
          {statement}
        ]
      }})
    }}
    """


def _allow(actions: str, resource: str = '"*"', key: str = "Action") -> str:
    return f'{{\n  Effect = "Allow"\n  {key} = {actions}\n  Resource = {resource}\n}}'


def _has(found: list[str], fragment: str) -> bool:
    return any(fragment in reason for reason in found)


class Ec2LifecycleActionSemanticsTest(unittest.TestCase):
    IDS = ("CKV_SHIFTER_30", "CKV_SHIFTER_31", "CKV_SHIFTER_32", "CKV_SHIFTER_33")

    def _reasons(self, statement: str) -> list[str]:
        return reasons({PROVISIONER: _policy("ec2_provisioning", statement)}, *self.IDS)

    def test_upper_case_action_is_a_lifecycle_grant(self) -> None:
        found = self._reasons(_allow('["EC2:StartInstances"]'))
        self.assertTrue(_has(found, "must not use Resource=*"), found)

    def test_question_mark_wildcard_is_not_enumerated(self) -> None:
        found = self._reasons(_allow('["ec2:Start?nstances"]'))
        self.assertTrue(_has(found, "not granted through wildcard action patterns (ec2:Start?nstances)"), found)

    def test_not_action_counts_as_every_action(self) -> None:
        found = self._reasons(_allow('["s3:*"]', key="NotAction"))
        self.assertTrue(_has(found, "wildcard action patterns (*)"), found)

    def test_bracket_is_not_an_iam_wildcard(self) -> None:
        self.assertEqual(self._reasons(_allow('["ec2:[S]tartInstances"]')), [])

    def test_upper_case_describe_mixes_with_lifecycle(self) -> None:
        found = self._reasons(_allow('["ec2:StartInstances", "EC2:DescribeInstances"]'))
        self.assertTrue(_has(found, "Describe APIs must stay separate"), found)


class ElbActionSemanticsTest(unittest.TestCase):
    def test_upper_case_gwlb_mutation_is_checked(self) -> None:
        statement = _allow('["ELASTICLOADBALANCING:DeleteLoadBalancer"]')
        found = reasons({PROVISIONER: _policy("gwlb", statement, "aws_iam_policy")}, "CKV_SHIFTER_100")
        self.assertTrue(_has(found, "mutable ELBv2 actions must not use Resource=*"), found)

    def test_question_mark_gwlb_mutation_is_not_enumerated(self) -> None:
        statement = _allow('["elasticloadbalancing:DeleteLoadBalance?"]')
        found = reasons({PROVISIONER: _policy("gwlb", statement, "aws_iam_policy")}, "CKV_SHIFTER_100")
        self.assertTrue(_has(found, "not granted through wildcard action patterns"), found)

    def test_upper_case_describe_counts_for_the_describe_contract(self) -> None:
        statement = _allow('["ELASTICLOADBALANCING:DescribeLoadBalancers"]')
        found = reasons({PROVISIONER: _policy("gwlb", statement, "aws_iam_policy")}, "CKV_SHIFTER_102")
        self.assertFalse(_has(found, "requires exactly one explicit read-only statement"), found)
        self.assertTrue(_has(found, "missing required actions"), found)
        self.assertFalse(_has(found, "unapproved actions"), found)


class KmsActionSemanticsTest(unittest.TestCase):
    def test_upper_case_wildcard_decrypt_needs_via_service(self) -> None:
        found = reasons({PROVISIONER: _policy("reader", _allow('["KMS:Decrypt"]'))}, "CKV_SHIFTER_61")
        self.assertTrue(_has(found, "grants kms:Decrypt"), found)

    def test_not_action_wildcard_decrypt_needs_via_service(self) -> None:
        found = reasons({PROVISIONER: _policy("reader", _allow('["s3:*"]', key="NotAction"))}, "CKV_SHIFTER_61")
        self.assertTrue(_has(found, "grants kms:Decrypt"), found)

    def test_not_action_that_excludes_decrypt_passes(self) -> None:
        statement = _allow('["kms:*"]', key="NotAction")
        self.assertEqual(reasons({PROVISIONER: _policy("reader", statement)}, "CKV_SHIFTER_61"), [])

    def test_unreadable_policy_fails_closed(self) -> None:
        body = """
        resource "aws_iam_role_policy" "reader" {
          role   = aws_iam_role.example.id
          policy = data.aws_iam_policy_document.reader.json
        }
        """
        found = reasons({PROVISIONER: body}, "CKV_SHIFTER_61")
        self.assertTrue(_has(found, "could not be read as an IAM policy document"), found)


class PassRoleActionSemanticsTest(unittest.TestCase):
    def _reasons(self, statement: str) -> list[str]:
        return reasons({PROVISIONER: _policy("broad", statement, "aws_iam_policy")}, "CKV_SHIFTER_201")

    def test_not_action_grants_pass_role(self) -> None:
        found = self._reasons(_allow('["iam:GetRole"]', key="NotAction"))
        self.assertTrue(_has(found, "iam:PassRole grant must name a role namespace"), found)

    def test_wildcard_and_case_grant_pass_role(self) -> None:
        for action in ('["iam:Pass*"]', '["IAM:PASSROLE"]', '["iam:PassRol?"]', '"*"'):
            with self.subTest(action=action):
                found = self._reasons(_allow(action))
                self.assertTrue(_has(found, "iam:PassRole grant must name a role namespace"), found)

    def test_not_action_that_excludes_pass_role_passes(self) -> None:
        self.assertEqual(self._reasons(_allow('["iam:*"]', key="NotAction")), [])

    def test_deny_with_wildcard_is_not_a_grant(self) -> None:
        statement = '{\n  Effect = "Deny"\n  Action = "iam:*"\n  Resource = "*"\n}'
        self.assertEqual(self._reasons(statement), [])


class SsmRangeActionSemanticsTest(unittest.TestCase):
    def _reasons(self, statement: str) -> list[str]:
        return reasons({RANGE_IAM: _policy("range_instance_ssm_params", statement)}, "CKV_SHIFTER_50")

    def test_case_and_question_mark_grant_parameters(self) -> None:
        for action in ('["SSM:GetParameter"]', '["ssm:Get?arameter"]', '["ssm:*Parameter*"]'):
            with self.subTest(action=action):
                found = self._reasons(_allow(action, CROSS_RANGE))
                self.assertTrue(_has(found, "must not wildcard the environment segment"), found)

    def test_not_action_grants_parameters(self) -> None:
        found = self._reasons(_allow('["s3:*"]', CROSS_RANGE, key="NotAction"))
        self.assertTrue(_has(found, "must not wildcard the environment segment"), found)


class ComputedActionTest(unittest.TestCase):
    """A local action resolves to its value, and any other expression counts as ``*`` (#2878)."""

    # (policy file, policy name, resource type, check ID, statement resource, action, expected reason)
    CASES = (
        (
            PROVISIONER,
            "ec2_provisioning",
            "aws_iam_role_policy",
            "CKV_SHIFTER_32",
            '"*"',
            "ec2:TerminateInstances",
            "must require ec2:ResourceTag/shifter:system",
        ),
        (
            PROVISIONER,
            "gwlb",
            "aws_iam_policy",
            "CKV_SHIFTER_100",
            '"*"',
            "elasticloadbalancing:DeleteLoadBalancer",
            "mutable ELBv2 actions must not use Resource=*",
        ),
        (PROVISIONER, "reader", "aws_iam_role_policy", "CKV_SHIFTER_61", '"*"', "kms:Decrypt", "grants kms:Decrypt"),
        (
            PROVISIONER,
            "broad",
            "aws_iam_policy",
            "CKV_SHIFTER_201",
            '"*"',
            "iam:PassRole",
            "iam:PassRole grant must name a role namespace",
        ),
        (
            RANGE_IAM,
            "range_instance_ssm_params",
            "aws_iam_role_policy",
            "CKV_SHIFTER_50",
            CROSS_RANGE,
            "ssm:GetParameter",
            "must not wildcard the environment segment",
        ),
    )

    def test_local_action_resolves_to_its_value(self) -> None:
        for path, name, kind, check, resource, action, reason in self.CASES:
            with self.subTest(check=check):
                text = _policy(name, _allow("local.chained", resource), kind)
                text += f'\nlocals {{\n  acts    = ["{action}"]\n  chained = local.acts\n}}\n'
                found = reasons({path: text}, check)
                self.assertTrue(_has(found, reason), found)

    def test_local_action_in_a_sibling_file_resolves(self) -> None:
        sibling = PROVISIONER.replace("main.tf", "locals.tf")
        text = _policy("ec2_provisioning", _allow("local.acts"))
        found = reasons(
            {PROVISIONER: text, sibling: 'locals {\n  acts = ["ec2:TerminateInstances"]\n}\n'}, "CKV_SHIFTER_32"
        )
        self.assertTrue(_has(found, "must require ec2:ResourceTag/shifter:system"), found)

    def test_unresolved_action_counts_as_every_action(self) -> None:
        for path, name, kind, check, resource, _action, _reason in self.CASES:
            for action in ("var.actions", 'concat(local.missing, ["s3:GetObject"])'):
                with self.subTest(check=check, action=action):
                    found = reasons({path: _policy(name, _allow(action, resource), kind)}, check)
                    self.assertTrue(found, (check, action))


def _conditioned(actions: str, resource: str, condition: str) -> str:
    return f'{{\n  Effect = "Allow"\n  Action = {actions}\n  Resource = {resource}\n  Condition = {condition}\n}}'


def _tags(prefix: str, environment: str = "var.environment", operator: str = "StringEquals") -> str:
    return (
        f'{{\n  {operator} = {{\n    "{prefix}/shifter:system" = "shifter"\n'
        f'    "{prefix}/shifter:environment" = {environment}\n    "{prefix}/ManagedBy" = "terraform"\n  }}\n}}'
    )


class ConditionBoundTest(unittest.TestCase):
    """Only exact, wildcard-free condition values bound a grant (#2878)."""

    def test_pass_role_service_must_be_exact(self) -> None:
        role = '"arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"'
        cases = {
            '{ StringLike = { "iam:PassedToService" = "*" } }': False,
            '{ StringLike = { "iam:PassedToService" = "ec2.*" } }': False,
            '{ Null = { "iam:PassedToService" = "false" } }': False,
            '{ StringEquals = { "iam:PassedToService" = "attacker.example.com" } }': False,
            '{ StringEquals = { "iam:PassedToService" = "ec2.amazonaws.com" } }': True,
        }
        for condition, passes in cases.items():
            with self.subTest(condition=condition):
                statement = _conditioned('["iam:PassRole"]', role, condition)
                found = reasons({PROVISIONER: _policy("pass", statement, "aws_iam_policy")}, "CKV_SHIFTER_201")
                self.assertEqual(found == [], passes, found)

    def test_ec2_ownership_tags_must_be_exact(self) -> None:
        resource = '"arn:aws:ec2:${local.region}:${local.account_id}:instance/*"'
        for environment, operator in (('"*"', "StringLike"), ('"prod"', "StringEquals"), ('"dev?"', "StringLike")):
            with self.subTest(environment=environment):
                statement = _conditioned(
                    '["ec2:StartInstances"]', resource, _tags("ec2:ResourceTag", environment, operator)
                )
                found = reasons({PROVISIONER: _policy("ec2_provisioning", statement)}, "CKV_SHIFTER_32")
                self.assertTrue(_has(found, "ec2:ResourceTag/shifter:environment"), found)
        statement = _conditioned('["ec2:StartInstances"]', resource, _tags("ec2:ResourceTag"))
        self.assertEqual(reasons({PROVISIONER: _policy("ec2_provisioning", statement)}, "CKV_SHIFTER_32"), [])

    def test_elb_ownership_tags_must_be_exact(self) -> None:
        resource = '["arn:aws:elasticloadbalancing:x:loadbalancer/gwy/*", "listener/gwy/", "targetgroup/"]'
        condition = _tags("elasticloadbalancing:ResourceTag", '"*"', "StringLike")
        statement = _conditioned('["elasticloadbalancing:DeleteLoadBalancer"]', resource, condition)
        found = reasons({PROVISIONER: _policy("gwlb", statement, "aws_iam_policy")}, "CKV_SHIFTER_100")
        self.assertTrue(_has(found, "must require elasticloadbalancing:ResourceTag/shifter:environment"), found)

    def test_kms_via_service_must_be_exact(self) -> None:
        for service in ('"*"', '"secretsmanager.*"', '"attacker.example.com"'):
            with self.subTest(service=service):
                statement = _conditioned(
                    '["kms:Decrypt"]', '"*"', f'{{ StringLike = {{ "kms:ViaService" = {service} }} }}'
                )
                found = reasons({PROVISIONER: _policy("reader", statement)}, "CKV_SHIFTER_61")
                self.assertTrue(_has(found, "grants kms:Decrypt"), found)


if __name__ == "__main__":
    unittest.main()
