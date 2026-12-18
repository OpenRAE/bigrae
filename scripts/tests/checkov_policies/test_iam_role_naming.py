"""IAM naming, PassRole scope, and deploy-role policies (CKV_SHIFTER_200, 201, 203-207).

The first four classes port every case of the retired check_tf_iam_role_naming
tests with the same names. ``IamRoleNamingEdgeTest`` covers new edges.
"""

from __future__ import annotations

import unittest

from ._harness import REPO_ROOT, evaluated, reasons

NAMING = "CKV_SHIFTER_200"
PASSROLE = "CKV_SHIFTER_201"
IAM_SCOPED = "CKV_SHIFTER_203"
ATTACHMENT_CAP = "CKV_SHIFTER_204"
POLICY_SIZE = "CKV_SHIFTER_205"
EKS = "CKV_SHIFTER_206"
BOUNDARY = "CKV_SHIFTER_207"
IDS = (NAMING, PASSROLE, IAM_SCOPED, ATTACHMENT_CAP, POLICY_SIZE, EKS, BOUNDARY)

DEPLOY_ROLE = "platform/terraform/global/iam/deploy-role.tf"
MODULE_MAIN = "platform/terraform/modules/portal/vpc/main.tf"
MODULE_IAM = "platform/terraform/modules/range/vpc/iam.tf"
PROVISIONER_IAM = "platform/terraform/modules/provisioner-iam/main.tf"
BOUNDARY_REQUIRED = (
    "CI role permissions boundary aws_iam_policy.ci_role_permissions_boundary is required on its canonical "
    "repository path"
)
BOUNDARY_RESOURCE = "CI role permissions boundary must deny iam:* on Resource=* with no NotResource carve-out"
BOUNDARY_NOT_RESOURCE = "CI role permissions boundary DenyIamEscalation must not use NotResource"


def _source(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def _scan(path: str, body: str, *ids: str) -> list[str]:
    return reasons({path: body}, *(ids or IDS))


def _results(path: str, body: str, check_id: str) -> list[bool]:
    return [result.passed for result in evaluated({path: body}, check_id)]


def _attachments(count: int) -> str:
    return "\n".join(
        f'resource "aws_iam_role_policy_attachment" "p{n}" {{\n'
        "  role       = aws_iam_role.github_actions.name\n"
        f"  policy_arn = aws_iam_policy.p{n}.arn\n"
        "}\n"
        for n in range(count)
    )


class CheckTfIamRoleNamingTest(unittest.TestCase):
    def test_iam_role_using_name_prefix_is_rejected(self) -> None:
        found = _scan(
            MODULE_MAIN,
            """
            resource "aws_iam_role" "this" {
              name = "${var.name_prefix}-ec2-role"
            }
            """,
        )
        self.assertTrue(any("iam_name_prefix" in reason for reason in found), found)

    def test_iam_role_using_iam_name_prefix_passes(self) -> None:
        body = """
            resource "aws_iam_role" "this" {
              name = "${local.iam_name_prefix}-ec2-role"
            }
            """
        self.assertEqual(_scan(MODULE_MAIN, body), [])
        self.assertEqual(_results(MODULE_MAIN, body, NAMING), [True])

    def test_non_tf_inputs_are_ignored(self) -> None:
        results = evaluated({"platform/terraform/modules/portal/vpc/lambda.zip": "\x00\x8a\xff"}, *IDS)
        self.assertEqual(results, [])

    def test_github_oidc_legacy_patterns_rejected(self) -> None:
        found = _scan(
            DEPLOY_ROLE,
            """
            resource "aws_iam_policy" "iam_scoped" {
              policy = jsonencode({
                Statement = [{
                  Resource = ["arn:aws:iam::123:role/dev-portal-*"]
                }]
              })
            }
            """,
        )
        self.assertTrue(any("legacy dev-portal" in reason for reason in found), found)

    def test_github_oidc_too_many_attachments_rejected(self) -> None:
        found = _scan(DEPLOY_ROLE, _attachments(7))
        self.assertTrue(any("at most" in reason for reason in found), found)

    def test_github_oidc_attachments_within_cap_pass(self) -> None:
        found = _scan(DEPLOY_ROLE, _attachments(5))
        self.assertFalse(any("at most" in reason for reason in found), found)
        self.assertEqual(_results(DEPLOY_ROLE, _attachments(5), ATTACHMENT_CAP), [True])

    def test_github_oidc_oversized_policy_doc_rejected(self) -> None:
        actions = ",\n".join(f'"service:VeryLongActionName{n:04d}"' for n in range(300))
        found = _scan(
            DEPLOY_ROLE,
            f"""
            resource "aws_iam_policy" "management" {{
              policy = jsonencode({{
                Statement = [{{
                  Action = [
                    {actions}
                  ]
                  Resource = "*"
                }}]
              }})
            }}
            """,
        )
        self.assertTrue(any("size limit" in reason for reason in found), found)

    def test_github_oidc_policy_doc_within_limit_pass(self) -> None:
        body = """
            resource "aws_iam_policy" "management" {
              policy = jsonencode({
                Statement = [{
                  Action   = ["logs:CreateLogGroup", "logs:DeleteLogGroup"]
                  Resource = "*"
                }]
              })
            }
            """
        found = _scan(DEPLOY_ROLE, body)
        self.assertFalse(any("size limit" in reason for reason in found), found)
        self.assertEqual(_results(DEPLOY_ROLE, body, POLICY_SIZE), [True])

    def test_github_oidc_shifter_pattern_with_attach_allowlist_passes(self) -> None:
        # The fixture is on the canonical path, so the boundary resource is
        # required there. The retired checker scanned a non-canonical copy.
        found = _scan(
            DEPLOY_ROLE,
            """
            resource "aws_iam_policy" "iam_scoped" {
              policy = jsonencode({
                Statement = [
                  {
                    Action = ["iam:PutRolePolicy"]
                    Resource = "arn:aws:iam::123:role/shifter-*"
                  },
                  {
                    Action = ["iam:AttachRolePolicy"]
                    Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"
                    Condition = {
                      ArnEquals = {
                        "iam:PolicyArn" = [
                          "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
                          "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
                          "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
                          "arn:aws:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole",
                          "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly",
                          "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy",
                          "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy",
                          "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",
                          "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy",
                          "arn:aws:iam::aws:policy/service-role/AmazonEFSCSIDriverPolicy"
                        ]
                      }
                    }
                  }
                ]
              })
            }
            """,
        )
        self.assertEqual(found, [BOUNDARY_REQUIRED])

    def test_current_eks_deploy_policy_is_scoped(self) -> None:
        source = _source(DEPLOY_ROLE)
        self.assertEqual(_scan(DEPLOY_ROLE, source, EKS), [])
        self.assertEqual(_results(DEPLOY_ROLE, source, EKS), [True])

    def test_eks_deploy_policy_rejects_missing_cluster_create(self) -> None:
        mutated = _source(DEPLOY_ROLE).replace('          "eks:CreateCluster",\n', "", 1)
        found = _scan(DEPLOY_ROLE, mutated)
        self.assertTrue(any("EKS deploy policy" in reason for reason in found), found)


BOUNDARY_CONDITION = """{
  StringNotEquals = {
    "iam:PassedToService" = [
      "ec2.amazonaws.com", "ecs-tasks.amazonaws.com", "lambda.amazonaws.com",
      "monitoring.rds.amazonaws.com", "vpc-flow-logs.amazonaws.com", "firehose.amazonaws.com",
      "logs.amazonaws.com", "bedrock.amazonaws.com", "scheduler.amazonaws.com"
    ]
  }
}"""


class CiRoleBoundaryIamDenyTest(unittest.TestCase):
    """The CI role permissions boundary denies IAM on every resource (#253, #2878)."""

    def _boundary(self, body: str) -> list[str]:
        return _scan(DEPLOY_ROLE, body, BOUNDARY)

    @staticmethod
    def _deny(target: str) -> str:
        return (
            (
                """
            resource "aws_iam_policy" "ci_role_permissions_boundary" {
              policy = jsonencode({
                Statement = [{
                  Sid    = "DenyIamEscalation"
                  Effect = "Deny"
                  Action = "iam:*"
                  TARGET
                  Condition = CONDITION
                }]
              })
            }
            """
            )
            .replace("TARGET", target)
            .replace("CONDITION", BOUNDARY_CONDITION)
        )

    def test_deny_condition_must_be_exact(self) -> None:
        reason = "DenyIamEscalation condition must be exactly StringNotEquals iam:PassedToService"
        services = '"ec2.amazonaws.com"'
        cases = {
            "operator flipped": BOUNDARY_CONDITION.replace("StringNotEquals", "StringEquals"),
            "key changed": BOUNDARY_CONDITION.replace("iam:PassedToService", "aws:RequestedRegion"),
            "service added": BOUNDARY_CONDITION.replace(services, services + ', "iam.amazonaws.com"'),
            "service removed": BOUNDARY_CONDITION.replace(services + ", ", ""),
            "extra clause": BOUNDARY_CONDITION.replace(
                "StringNotEquals = {", 'Bool = { "aws:MultiFactorAuthPresent" = "true" }\n  StringNotEquals = {'
            ),
            "no condition": "{}",
        }
        for label, condition in cases.items():
            with self.subTest(label=label):
                text = self._deny('Resource = "*"').replace(BOUNDARY_CONDITION, condition)
                found = self._boundary(text)
                self.assertTrue(any(reason in item for item in found), found)

    def test_not_resource_carveout_is_rejected(self) -> None:
        found = self._boundary(
            self._deny(
                'NotResource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*-vpn-gateway"'
            )
        )
        self.assertEqual(found, [BOUNDARY_RESOURCE, BOUNDARY_NOT_RESOURCE])

    def test_narrowed_resource_is_rejected(self) -> None:
        found = self._boundary(self._deny('Resource = "arn:aws:iam::*:role/shifter-*"'))
        self.assertEqual(found, [BOUNDARY_RESOURCE])

    def test_allow_effect_is_rejected(self) -> None:
        found = self._boundary(self._deny('Resource = "*"').replace('Effect = "Deny"', 'Effect = "Allow"'))
        self.assertEqual(found, [BOUNDARY_RESOURCE])

    def test_full_iam_deny_passes(self) -> None:
        self.assertEqual(self._boundary(self._deny('Resource = "*"')), [])

    def test_canonical_boundary_resource_is_required(self) -> None:
        found = _scan(DEPLOY_ROLE, 'resource "aws_iam_role" "github_actions" {}\n')
        self.assertTrue(
            any("ci_role_permissions_boundary" in reason and "required" in reason for reason in found), found
        )

    def test_unrelated_fixture_without_boundary_resource_remains_optional(self) -> None:
        found = _scan("fixtures/iam/deploy-role.tf", 'resource "aws_iam_role" "fixture" {}\n')
        self.assertFalse(any("ci_role_permissions_boundary" in reason and "required" in reason for reason in found))

    def test_current_boundary_passes(self) -> None:
        source = _source(DEPLOY_ROLE)
        self.assertEqual(self._boundary(source), [])
        results = _results(DEPLOY_ROLE, source, BOUNDARY)
        self.assertTrue(results)
        self.assertTrue(all(results))


class CheckTfPassRoleScopeTest(unittest.TestCase):
    """#2566: every iam:PassRole allow names a role namespace and a target service."""

    def _reasons(self, body: str) -> list[str]:
        return _scan(MODULE_MAIN, body, PASSROLE)

    def test_passrole_resource_must_be_an_approved_namespace(self) -> None:
        account = "arn:aws:iam::${data.aws_caller_identity.current.account_id}"
        for resource in (
            f'"{account}:role/*"',
            '"arn:aws:iam::*:role/shifter-*"',
            f'"{account}:role/admin/*"',
            "var.any_role_arn",
            f'"{account}:role/shifter-${{var.suffix}}"',
        ):
            with self.subTest(resource=resource):
                body = f"""
                resource "aws_iam_policy" "pass" {{
                  policy = jsonencode({{
                    Statement = [{{
                      Effect    = "Allow"
                      Action    = ["iam:PassRole"]
                      Resource  = {resource}
                      Condition = {{ StringEquals = {{ "iam:PassedToService" = "ec2.amazonaws.com" }} }}
                    }}]
                  }})
                }}
                """
                found = reasons({PROVISIONER_IAM: body}, "CKV_SHIFTER_201")
                self.assertTrue(any("approved role namespace" in item for item in found), found)

    def test_current_passrole_grants_are_scoped(self) -> None:
        for path in (DEPLOY_ROLE, PROVISIONER_IAM):
            source = _source(path)
            self.assertEqual(_scan(path, source, PASSROLE), [], path)
            self.assertEqual(_results(path, source, PASSROLE), [True], path)

    def test_service_filtered_passrole_passes(self) -> None:
        body = """
            resource "aws_iam_policy" "this" {
              policy = jsonencode({
                Statement = [
                  {
                    Effect   = "Allow"
                    Action   = ["iam:PassRole"]
                    Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"
                    Condition = {
                      StringEquals = {
                        "iam:PassedToService" = "ec2.amazonaws.com"
                      }
                    }
                  }
                ]
              })
            }
            """
        self.assertEqual(self._reasons(body), [])
        self.assertEqual(_results(MODULE_MAIN, body, PASSROLE), [True])

    def test_passrole_without_service_condition_rejected(self) -> None:
        found = self._reasons(
            """
            resource "aws_iam_policy" "this" {
              policy = jsonencode({
                Statement = [
                  {
                    Effect   = "Allow"
                    Action   = ["iam:PassRole"]
                    Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"
                  }
                ]
              })
            }
            """
        )
        self.assertTrue(any("iam:PassedToService" in reason for reason in found), found)

    def test_passrole_on_every_role_rejected(self) -> None:
        found = self._reasons(
            """
            resource "aws_iam_policy" "this" {
              policy = jsonencode({
                Statement = [
                  {
                    Effect   = "Allow"
                    Action   = "iam:PassRole"
                    Resource = "*"
                    Condition = {
                      StringEquals = {
                        "iam:PassedToService" = "ec2.amazonaws.com"
                      }
                    }
                  }
                ]
              })
            }
            """
        )
        self.assertTrue(any("wildcard" in reason for reason in found), found)

    def test_rds_monitoring_grant_may_omit_service_condition(self) -> None:
        # RDS does not set iam:PassedToService; the grant names only monitoring roles.
        self.assertEqual(
            self._reasons(
                """
                resource "aws_iam_policy" "this" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Sid    = "IAMPassRoleRdsMonitoring"
                        Effect = "Allow"
                        Action = ["iam:PassRole"]
                        Resource = [
                          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*-rds-enhanced-monitoring"
                        ]
                      }
                    ]
                  })
                }
                """
            ),
            [],
        )

    def test_rds_monitoring_exception_does_not_cover_other_roles(self) -> None:
        found = self._reasons(
            """
            resource "aws_iam_policy" "this" {
              policy = jsonencode({
                Statement = [
                  {
                    Effect = "Allow"
                    Action = ["iam:PassRole"]
                    Resource = [
                      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*-rds-enhanced-monitoring",
                      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"
                    ]
                  }
                ]
              })
            }
            """
        )
        self.assertTrue(any("iam:PassedToService" in reason for reason in found), found)

    def test_deny_passrole_is_not_a_grant(self) -> None:
        self.assertEqual(
            self._reasons(
                """
                resource "aws_iam_policy" "this" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Effect   = "Deny"
                        Action   = ["iam:PassRole"]
                        Resource = "*"
                      }
                    ]
                  })
                }
                """
            ),
            [],
        )


class IamRoleNamingEdgeTest(unittest.TestCase):
    """Edges of the structured port that the retired checker did not test."""

    def test_bare_function_and_nested_name_prefix_references_are_rejected(self) -> None:
        body = """
            resource "aws_iam_role" "bare" {
              name = var.name_prefix
            }
            resource "aws_iam_instance_profile" "formatted" {
              name_prefix = format("%s-profile", var.name_prefix)
            }
            resource "aws_iam_role" "inline" {
              name = "${local.iam_name_prefix}-ok"
              inline_policy {
                name = "${var.name_prefix}-inline"
              }
            }
            """
        self.assertEqual(_results(MODULE_MAIN, body, NAMING), [False, False, False])

    def test_similar_variable_name_is_not_the_legacy_prefix(self) -> None:
        body = 'resource "aws_iam_role" "this" {\n  name = "${var.name_prefix_extra}-role"\n}\n'
        self.assertEqual(_results(MODULE_MAIN, body, NAMING), [True])

    def test_naming_rule_is_limited_to_the_iam_module_targets(self) -> None:
        body = 'resource "aws_iam_role" "this" {\n  name = "${var.name_prefix}-role"\n}\n'
        self.assertEqual(evaluated({"platform/terraform/modules/portal/ecs/main.tf": body}, NAMING), [])

    def test_single_statement_and_data_document_passrole_are_checked(self) -> None:
        found = self._passrole(
            """
            resource "aws_iam_policy" "single" {
              policy = jsonencode({
                Statement = [{
                  Action   = "iam:PassRole"
                  Resource = "*"
                }]
              })
            }
            data "aws_iam_policy_document" "doc" {
              statement {
                sid       = "DocPass"
                actions   = ["iam:PassRole"]
                resources = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"]
              }
            }
            """
        )
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any("wildcard" in reason for reason in found), found)
        self.assertTrue(any("iam:PassedToService" in reason and "DocPass" in reason for reason in found), found)

    def test_data_document_with_service_condition_passes(self) -> None:
        found = self._passrole(
            """
            resource "aws_iam_role" "this" {
              name               = "${local.iam_name_prefix}-role"
              assume_role_policy = data.aws_iam_policy_document.doc.json
            }
            data "aws_iam_policy_document" "doc" {
              statement {
                effect    = "Allow"
                actions   = ["iam:PassRole"]
                resources = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"]
                condition {
                  test     = "StringEquals"
                  variable = "iam:PassedToService"
                  values   = ["ec2.amazonaws.com"]
                }
              }
            }
            """
        )
        self.assertEqual(found, [])

    def test_negated_service_condition_does_not_name_a_service(self) -> None:
        found = self._passrole(
            """
            resource "aws_iam_policy" "this" {
              policy = jsonencode({
                Statement = [{
                  Action    = "iam:PassRole"
                  Resource  = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"
                  Condition = { StringNotEquals = { "iam:PassedToService" = "ec2.amazonaws.com" } }
                }]
              })
            }
            """
        )
        self.assertTrue(any("iam:PassedToService" in reason for reason in found), found)

    def test_passrole_in_a_sibling_file_without_resources_is_checked(self) -> None:
        files = {
            MODULE_MAIN: 'resource "aws_iam_role" "this" {\n  name = "${local.iam_name_prefix}-x"\n}\n',
            "platform/terraform/modules/portal/vpc/policies.tf": """
                locals {
                  pass = { Action = ["iam:PassRole"], Resource = "*" }
                }
                """,
        }
        found = reasons(files, PASSROLE)
        self.assertTrue(any("wildcard" in reason and "policies.tf" in reason for reason in found), found)

    def test_passrole_in_an_unreadable_expression_fails_closed(self) -> None:
        found = self._passrole(
            """
            resource "aws_iam_policy" "merged" {
              policy = jsonencode(merge(local.base, {
                Statement = [{ Action = "iam:PassRole", Resource = "*" }]
              }))
            }
            """
        )
        self.assertTrue(any("could not be read" in reason for reason in found), found)

    def test_non_literal_effect_is_evaluated_as_a_grant(self) -> None:
        found = self._passrole(
            """
            resource "aws_iam_policy" "this" {
              policy = jsonencode({
                Statement = [{ Effect = var.effect, Action = "iam:PassRole", Resource = "*" }]
              })
            }
            """
        )
        self.assertTrue(any("wildcard" in reason for reason in found), found)

    def test_boundary_resource_removed_from_canonical_file_fails(self) -> None:
        source = _source(DEPLOY_ROLE)
        start = source.index('resource "aws_iam_policy" "ci_role_permissions_boundary"')
        end = source.index('resource "aws_iam_policy" "compute"')
        found = _scan(DEPLOY_ROLE, source[:start] + source[end:], BOUNDARY)
        self.assertEqual(found, [BOUNDARY_REQUIRED])

    def test_boundary_policy_that_is_not_a_document_fails_closed(self) -> None:
        found = _scan(
            DEPLOY_ROLE,
            'resource "aws_iam_policy" "ci_role_permissions_boundary" {\n  policy = file("boundary.json")\n}\n',
            BOUNDARY,
        )
        self.assertEqual(found, ["CI role permissions boundary could not be read as a structured document"])

    def test_eks_policy_that_is_not_a_document_fails_closed(self) -> None:
        found = _scan(DEPLOY_ROLE, 'resource "aws_iam_policy" "eks" {\n  policy = local.eks\n}\n', EKS)
        self.assertEqual(found, ["EKS deploy policy could not be read as a structured document (#1826)"])

    def test_eks_policy_rejects_service_wildcard(self) -> None:
        source = _source(DEPLOY_ROLE).replace('"eks:ListUpdates"', '"eks:*"', 1)
        found = _scan(DEPLOY_ROLE, source, EKS)
        self.assertEqual(found, ["EKS deploy policy must not use eks:* or AdministratorAccess (#1826)"])

    def test_eks_actions_on_a_wildcard_resource_are_not_scoped(self) -> None:
        source = _source(DEPLOY_ROLE).replace('          "eks:CreateCluster",\n', "", 1)
        source = source.replace('"eks:ListUpdates"', '"eks:ListUpdates",\n          "eks:CreateCluster"', 1)
        found = _scan(DEPLOY_ROLE, source, EKS)
        self.assertEqual(found, ["EKS deploy policy must retain scoped eks:CreateCluster authorization (#1826)"])

    def test_attach_role_policy_without_policy_arn_condition_is_rejected(self) -> None:
        source = _source(DEPLOY_ROLE)
        anchor = '        Sid      = "IAMServiceLinkedRoles"\n'
        extra = (
            '        Sid      = "UnconstrainedAttach"\n'
            '        Effect   = "Allow"\n'
            '        Action   = "iam:AttachRolePolicy"\n'
            '        Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*"\n'
            "      },\n"
            "      {\n"
        )
        self.assertEqual(source.count(anchor), 1)
        found = _scan(DEPLOY_ROLE, source.replace(anchor, extra + anchor), IAM_SCOPED)
        self.assertEqual(len(found), 1, found)
        self.assertIn("must constrain iam:AttachRolePolicy with iam:PolicyArn allowlist", found[0])
        self.assertIn("UnconstrainedAttach", found[0])

    def test_each_attach_grant_is_inside_the_closed_allowlist(self) -> None:
        source = _source(DEPLOY_ROLE)
        anchor = '        Sid      = "IAMServiceLinkedRoles"\n'
        account = "arn:aws:iam::${data.aws_caller_identity.current.account_id}"
        cases = {
            "admin policy": (
                f'"{account}:role/shifter-*"',
                "ArnEquals",
                '"arn:aws:iam::aws:policy/AdministratorAccess"',
            ),
            "any role": ('"*"', "ArnEquals", '"arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"'),
            "foreign role": (
                f'"{account}:role/other-*"',
                "ArnEquals",
                '"arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"',
            ),
            "wildcard policy": (f'"{account}:role/shifter-*"', "ArnLike", '"arn:aws:iam::aws:policy/*"'),
            "negative operator": (
                f'"{account}:role/shifter-*"',
                "ArnNotEquals",
                '"arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"',
            ),
        }
        for label, (resource, operator, arn) in cases.items():
            with self.subTest(label=label):
                extra = (
                    '        Sid      = "ExtraAttach"\n'
                    '        Effect   = "Allow"\n'
                    '        Action   = "iam:AttachRolePolicy"\n'
                    f"        Resource = {resource}\n"
                    f'        Condition = {{ {operator} = {{ "iam:PolicyArn" = {arn} }} }}\n'
                    "      },\n"
                    "      {\n"
                )
                found = _scan(DEPLOY_ROLE, source.replace(anchor, extra + anchor), IAM_SCOPED)
                self.assertTrue(found, label)
                self.assertTrue(all("ExtraAttach" in reason for reason in found), found)

    def test_allowlist_entry_only_in_a_comment_is_rejected(self) -> None:
        source = _source(DEPLOY_ROLE).replace(
            '              "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",\n',
            "              # arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy\n",
            1,
        )
        found = _scan(DEPLOY_ROLE, source, IAM_SCOPED)
        self.assertEqual(found, ["deploy-role iam_scoped allowlist must include AmazonEKS_CNI_Policy"])

    def test_current_deploy_role_contracts_pass(self) -> None:
        source = _source(DEPLOY_ROLE)
        for check_id in (NAMING, IAM_SCOPED, ATTACHMENT_CAP, POLICY_SIZE):
            results = _results(DEPLOY_ROLE, source, check_id)
            self.assertTrue(results, check_id)
            self.assertTrue(all(results), check_id)

    def test_attachment_with_for_each_fails_closed(self) -> None:
        body = (
            'resource "aws_iam_role_policy_attachment" "many" {\n'
            "  for_each   = toset(var.policies)\n"
            "  role       = aws_iam_role.deploy.name\n"
            "  policy_arn = each.value\n"
            "}\n"
        )
        found = _scan(DEPLOY_ROLE, body, ATTACHMENT_CAP)
        self.assertTrue(any("cannot be verified" in reason for reason in found), found)

    def test_policy_size_counts_comments_in_the_block(self) -> None:
        comment = "\n".join(f"  # {'x' * 70}" for _ in range(100))
        body = f'resource "aws_iam_policy" "management" {{\n{comment}\n  policy = jsonencode({{}})\n}}\n'
        found = _scan(DEPLOY_ROLE, body, POLICY_SIZE)
        self.assertTrue(any("size limit" in reason and '"management"' in reason for reason in found), found)

    def _passrole(self, body: str) -> list[str]:
        return _scan(MODULE_MAIN, body, PASSROLE)


if __name__ == "__main__":
    unittest.main()
