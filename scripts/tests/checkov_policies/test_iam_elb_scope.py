"""ELBv2 IAM scope policies (CKV_SHIFTER_100, 102, 104, and 106 to 111).

The first two classes port every case of the retired check_tf_iam_elb_scope
tests. The last class covers the edges of the source-based port.
"""

from __future__ import annotations

import unittest

from ._harness import REPO_ROOT, evaluated, reasons

MAIN = "platform/terraform/modules/provisioner-iam/main.tf"
NATIVE = "platform/terraform/modules/provisioner-iam/native_ec2.tf"
LBC = "platform/terraform/modules/portal/eks/load_balancer_controller_iam.tf"
IDS = tuple(f"CKV_SHIFTER_{number}" for number in (100, 102, 104, *range(106, 112)))
_ELB_ARN = "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:"


def _reasons(files: dict[str, str]) -> list[str]:
    return reasons(files, *IDS)


def _live(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def _has(found: list[str], *fragments: str) -> bool:
    return any(all(fragment in reason for fragment in fragments) for reason in found)


class CheckTfIamElbScopeTest(unittest.TestCase):
    def test_wildcard_mutation_statement_is_rejected(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_role_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Action = [
                          "elasticloadbalancing:CreateLoadBalancer",
                          "elasticloadbalancing:DeleteLoadBalancer",
                          "elasticloadbalancing:ModifyTargetGroupAttributes",
                          "elasticloadbalancing:Describe*"
                        ]
                        Resource = "*"
                      }
                    ]
                  })
                }
                """
            }
        )
        self.assertTrue(_has(found, "must not use Resource=*"), found)
        self.assertTrue(_has(found, "must be scoped to GWLB ELBv2 ARNs"), found)
        self.assertTrue(_has(found, "elasticloadbalancing:ResourceTag/shifter:system"), found)
        self.assertTrue(_has(found, "Describe APIs must stay separate"), found)

    def test_wildcard_action_pattern_is_rejected(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_role_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Action = [
                          "elasticloadbalancing:*"
                        ]
                        Resource = "*"
                      }
                    ]
                  })
                }
                """
            }
        )
        self.assertTrue(_has(found, "wildcard action patterns"), found)
        self.assertTrue(_has(found, "must not use Resource=*"), found)

    def test_create_statement_missing_request_tags_is_rejected(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_role_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Sid = "GWLBCreate"
                        Action = [
                          "elasticloadbalancing:CreateLoadBalancer",
                          "elasticloadbalancing:CreateTargetGroup",
                          "elasticloadbalancing:CreateListener"
                        ]
                        Resource = [
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/gwy/*",
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:listener/gwy/*/*/*",
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*"
                        ]
                      }
                    ]
                  })
                }
                """
            }
        )
        self.assertIn("ELBv2 create actions must require aws:RequestTag/shifter:system", found)
        self.assertIn("ELBv2 create actions must require aws:RequestTag/ManagedBy", found)

    def test_create_statement_on_wildcard_resource_is_rejected(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_role_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Sid = "GWLBCreateWildcard"
                        Action = [
                          "elasticloadbalancing:CreateLoadBalancer",
                          "elasticloadbalancing:CreateTargetGroup",
                          "elasticloadbalancing:CreateListener"
                        ]
                        Resource = "*"
                        Condition = {
                          StringEquals = {
                            "aws:RequestTag/shifter:system"      = "shifter"
                            "aws:RequestTag/shifter:environment" = var.environment
                            "aws:RequestTag/ManagedBy"           = "terraform"
                          }
                        }
                      }
                    ]
                  })
                }
                """
            }
        )
        self.assertTrue(_has(found, "must not use Resource=*"), found)

    def test_addtags_missing_create_action_condition_is_rejected(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_role_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Sid = "GWLBTagOnCreate"
                        Action = [
                          "elasticloadbalancing:AddTags"
                        ]
                        Resource = [
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/gwy/*",
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:listener/gwy/*/*/*",
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*"
                        ]
                        Condition = {
                          StringEquals = {
                            "aws:RequestTag/shifter:system"      = "shifter"
                            "aws:RequestTag/shifter:environment" = var.environment
                            "aws:RequestTag/ManagedBy"           = "terraform"
                          }
                        }
                      }
                    ]
                  })
                }
                """
            }
        )
        self.assertTrue(_has(found, "AddTags must require elasticloadbalancing:CreateAction"), found)

    def test_addtags_missing_request_tag_is_rejected(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_role_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Sid = "GWLBTagOnCreateMissingTag"
                        Action = [
                          "elasticloadbalancing:AddTags"
                        ]
                        Resource = [
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/gwy/*",
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:listener/gwy/*/*/*",
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*"
                        ]
                        Condition = {
                          StringEquals = {
                            "elasticloadbalancing:CreateAction" = [
                              "CreateLoadBalancer"
                            ]
                          }
                        }
                      }
                    ]
                  })
                }
                """
            }
        )
        self.assertTrue(_has(found, "AddTags must require aws:RequestTag/shifter:system"), found)

    def test_scoped_statements_pass(self) -> None:
        self.assertEqual(_reasons({MAIN: _SCOPED_GWLB_POLICY}), [])

    def test_missing_gwy_resource_path_is_rejected(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_role_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Sid = "ELBMutateButWrongResourceType"
                        Action = [
                          "elasticloadbalancing:DeleteLoadBalancer",
                          "elasticloadbalancing:ModifyTargetGroupAttributes"
                        ]
                        Resource = [
                          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/app/*"
                        ]
                        Condition = {
                          StringEquals = {
                            "elasticloadbalancing:ResourceTag/shifter:system"      = "shifter"
                            "elasticloadbalancing:ResourceTag/shifter:environment" = var.environment
                            "elasticloadbalancing:ResourceTag/ManagedBy"           = "terraform"
                          }
                        }
                      }
                    ]
                  })
                }
                """
            }
        )
        self.assertTrue(_has(found, "must be scoped to GWLB ELBv2 ARNs"), found)

    def test_current_engine_provisioner_policy_scopes_mutable_elb_actions(self) -> None:
        source = _live(MAIN)
        # Without this assertion, a removed gwlb policy would leave nothing to
        # evaluate, and the test would pass vacuously.
        self.assertIn('resource "aws_iam_policy" "gwlb"', source)
        results = evaluated({MAIN: source}, *IDS)
        self.assertEqual([r.details for r in results if not r.passed], [])
        gwlb_ids = {r.check_id for r in results if r.resource == "aws_iam_policy.gwlb"}
        self.assertEqual(gwlb_ids, {"CKV_SHIFTER_100", "CKV_SHIFTER_102"})

    def test_current_policy_requires_listener_attributes_readback(self) -> None:
        source = _live(MAIN)
        required = '          "elasticloadbalancing:DescribeListenerAttributes",\n'
        self.assertEqual(source.count(required), 1)
        found = _reasons({MAIN: source.replace(required, "")})
        self.assertTrue(
            _has(found, "ELBv2 describe policy contract is missing required actions", "DescribeListenerAttributes"),
            found,
        )

    def test_describe_policy_rejects_wildcard_action(self) -> None:
        source = _live(MAIN)
        for action in (
            "DescribeLoadBalancers",
            "DescribeLoadBalancerAttributes",
            "DescribeTargetGroups",
            "DescribeTargetGroupAttributes",
            "DescribeTargetHealth",
            "DescribeListeners",
            "DescribeListenerAttributes",
            "DescribeTags",
        ):
            source = source.replace(f'          "elasticloadbalancing:{action}",\n', "")
            source = source.replace(f'          "elasticloadbalancing:{action}"\n', "")
        marker = "        Action = [\n        ]"
        self.assertIn(marker, source)
        source = source.replace(marker, '        Action = [\n          "elasticloadbalancing:Describe*"\n        ]', 1)
        found = _reasons({MAIN: source})
        self.assertTrue(_has(found, "ELBv2 describe policy contract contains unapproved actions", "Describe*"), found)

    def test_vpn_nlb_mutation_is_not_a_gwlb_grant(self) -> None:
        # The range VPN NLB was removed (#2878); a shifter-vpn grant has no exemption.
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_policy" "gwlb" {
                  policy = jsonencode({
                    Statement = [{
                      Effect   = "Allow"
                      Action   = ["elasticloadbalancing:DeleteLoadBalancer"]
                      Resource = ["VPN_NLB"]
                      Condition = {
                        StringEquals = {
                          "elasticloadbalancing:ResourceTag/shifter:system"      = "shifter"
                          "elasticloadbalancing:ResourceTag/shifter:environment" = var.environment
                          "elasticloadbalancing:ResourceTag/ManagedBy"           = "terraform"
                        }
                      }
                    }]
                  })
                }
                """.replace("VPN_NLB", _ELB_ARN + "loadbalancer/net/shifter-vpn-*/*")
            }
        )
        self.assertTrue(_has(found, "must be scoped to GWLB ELBv2 ARNs"), found)


class LoadBalancerControllerScopeTest(unittest.TestCase):
    def test_current_controller_policy_passes(self) -> None:
        results = evaluated({LBC: _live(LBC)}, *IDS)
        self.assertEqual([r.details for r in results if not r.passed], [])
        self.assertEqual(
            {r.check_id for r in results if r.passed},
            {f"CKV_SHIFTER_{number}" for number in range(106, 112)},
        )

    def test_controller_policy_rejects_unscoped_cluster_tag(self) -> None:
        mutated = _live(LBC).replace(
            '"aws:RequestTag/elbv2.k8s.aws/cluster" = var.cluster_name',
            '"aws:RequestTag/elbv2.k8s.aws/cluster" = "true"',
        )
        found = _reasons({LBC: mutated})
        self.assertTrue(_has(found, "Load Balancer Controller"), found)

    def test_controller_policy_rejects_waf_mutation_without_exact_acl(self) -> None:
        mutated = _live(LBC).replace("Resource = aws_wafv2_web_acl.ingress.arn", 'Resource = "*"')
        found = _reasons({LBC: mutated})
        self.assertTrue(_has(found, "exact module WAF ACL"), found)

    def test_controller_policy_rejects_security_group_mutation_without_ownership_tag(self) -> None:
        mutated = _live(LBC).replace(
            '"aws:ResourceTag/elbv2.k8s.aws/cluster" = var.cluster_name',
            '"aws:ResourceTag/elbv2.k8s.aws/cluster" = "unowned"',
        )
        found = _reasons({LBC: mutated})
        self.assertTrue(_has(found, "security-group mutations"), found)

    def test_controller_policy_rejects_create_sg_outside_cluster_vpc(self) -> None:
        # Without the cluster VPC ARN, the controller could create groups in any VPC.
        mutated = _live(LBC).replace("aws_vpc.this.arn,", "", 1)
        found = _reasons({LBC: mutated})
        self.assertTrue(_has(found, "cluster VPC ARN"), found)


class SourcePortEdgeTest(unittest.TestCase):
    def test_unreadable_gwlb_policy_fails_closed(self) -> None:
        found = _reasons(
            {
                MAIN: """
                resource "aws_iam_policy" "gwlb" {
                  policy = data.aws_iam_policy_document.gwlb.json
                }
                """
            }
        )
        expected = "aws_iam_policy.gwlb policy could not be read as a structured IAM document"
        # CKV_SHIFTER_100 and 102 each fail closed on the unreadable document.
        self.assertEqual(found.count(expected), 2, found)

    def test_unreadable_statement_fails_closed(self) -> None:
        source = _live(MAIN).replace("    Statement = [\n", "    Statement = [\n      local.extra_elb_statement,\n", 1)
        found = _reasons({MAIN: source})
        self.assertTrue(_has(found, "aws_iam_policy.ec2_provisioning policy statement could not be read"), found)

    def test_non_literal_action_fails_closed(self) -> None:
        found = _reasons(
            {
                NATIVE: """
                resource "aws_iam_policy" "native_ec2" {
                  policy = jsonencode({
                    Statement = [{ Effect = "Allow", Action = local.elb_actions, Resource = "*" }]
                  })
                }
                """
            }
        )
        self.assertIn("IAM statement actions must be literal strings", found)

    def test_mutable_statement_split_into_another_module_policy_is_checked(self) -> None:
        found = _reasons(
            {
                MAIN: _SCOPED_GWLB_POLICY,
                NATIVE: """
                resource "aws_iam_policy" "native_ec2" {
                  policy = jsonencode({
                    Statement = [
                      {
                        Effect   = "Allow"
                        Action   = ["elasticloadbalancing:DeleteLoadBalancer"]
                        Resource = "*"
                      }
                    ]
                  })
                }
                """,
            }
        )
        self.assertTrue(_has(found, "must not use Resource=*", "DeleteLoadBalancer"), found)

    def test_not_action_counts_as_a_wildcard_grant(self) -> None:
        source = _live(MAIN).replace(
            '        Action = ["elasticloadbalancing:AddTags"]', '        NotAction = ["iam:*"]', 1
        )
        found = _reasons({MAIN: source})
        self.assertTrue(_has(found, "wildcard action patterns (*)"), found)

    def test_condition_key_under_weaker_operator_is_not_accepted(self) -> None:
        source = _SCOPED_GWLB_POLICY.replace(
            '        Condition = {\n          StringEquals = {\n            "aws:RequestTag/shifter:system"',
            '        Condition = {\n          StringNotEquals = {\n            "aws:RequestTag/shifter:system"',
            1,
        )
        self.assertNotEqual(source, _SCOPED_GWLB_POLICY)
        found = _reasons({MAIN: source})
        self.assertIn("ELBv2 create actions must require aws:RequestTag/shifter:system", found)

    def test_extra_gwlb_resource_namespace_is_rejected(self) -> None:
        source = _SCOPED_GWLB_POLICY.replace(
            '"arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*"\n',
            '"arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*",\n'
            '          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/net/*"\n',
            1,
        )
        self.assertNotEqual(source, _SCOPED_GWLB_POLICY)
        found = _reasons({MAIN: source})
        self.assertTrue(_has(found, "must be scoped to GWLB ELBv2 ARNs"), found)

    def test_removed_gwlb_policy_fails_on_a_sibling_resource(self) -> None:
        results = evaluated(
            {MAIN: 'resource "aws_iam_role_policy_attachment" "other" {\n  role = var.role_name\n}\n'}, *IDS
        )
        self.assertEqual(
            [(r.check_id, r.passed, r.details) for r in results],
            [("CKV_SHIFTER_104", False, ("aws_iam_policy.gwlb is required",))],
        )

    def test_removed_controller_policy_fails_on_a_sibling_resource(self) -> None:
        source = _live(LBC)
        start = source.index('resource "aws_iam_role_policy" "load_balancer_controller"')
        end = source.index('resource "aws_ec2_tag"')
        results = evaluated({LBC: source[:start] + source[end:]}, *IDS)
        self.assertEqual(
            [(r.check_id, r.passed, r.details) for r in results],
            [
                (
                    "CKV_SHIFTER_106",
                    False,
                    ("Load Balancer Controller requires aws_iam_role_policy.load_balancer_controller",),
                )
            ],
        )

    def test_unreadable_controller_policy_fails_closed(self) -> None:
        found = _reasons(
            {
                LBC: """
                resource "aws_iam_role_policy" "load_balancer_controller" {
                  role   = aws_iam_role.workload["ingress"].id
                  policy = file("${path.module}/policy.json")
                }
                """
            }
        )
        expected = "aws_iam_role_policy.load_balancer_controller policy could not be read as a structured IAM document"
        self.assertEqual(found.count(expected), 5, found)

    def test_controller_cluster_tag_must_be_exact_in_every_statement(self) -> None:
        source = _live(LBC)
        marker = '"aws:ResourceTag/elbv2.k8s.aws/cluster" = var.cluster_name'
        at = source.rfind(marker)
        mutated = source[:at] + '"aws:ResourceTag/elbv2.k8s.aws/cluster" = "*"' + source[at + len(marker) :]
        found = _reasons({LBC: mutated})
        self.assertIn(
            'Load Balancer Controller policy must retain exact scope: "aws:ResourceTag/elbv2.k8s.aws/cluster"'
            "=var.cluster_name",
            found,
        )

    def test_controller_extra_wildcard_waf_statement_is_rejected(self) -> None:
        source = _live(LBC)
        extra = (
            '      {\n        Sid      = "AssociateAnyAcl"\n        Effect   = "Allow"\n'
            '        Action   = ["wafv2:AssociateWebACL"]\n        Resource = "*"\n      },\n'
        )
        mutated = source.replace("    Statement = [\n", "    Statement = [\n" + extra, 1)
        found = _reasons({LBC: mutated})
        self.assertIn(
            "wafv2:AssociateWebACL must be split across the exact module WAF ACL and cluster-owned ALBs", found
        )

    def test_controller_action_outside_the_inventory_is_rejected(self) -> None:
        source = _live(LBC)
        for label, grant in (
            ("unrelated read", 'Action   = ["secretsmanager:GetSecretValue"]'),
            ("not action", 'NotAction = ["iam:*"]'),
        ):
            with self.subTest(label=label):
                extra = (
                    '      {\n        Sid      = "Extra"\n        Effect   = "Allow"\n'
                    f'        {grant}\n        Resource = "*"\n      }},\n'
                )
                mutated = source.replace("    Statement = [\n", "    Statement = [\n" + extra, 1)
                found = _reasons({LBC: mutated})
                self.assertTrue(_has(found, "grants actions outside its reviewed inventory"), found)

    def test_controller_iam_action_is_rejected(self) -> None:
        mutated = _live(LBC).replace('"acm:ListCertificates",', '"acm:ListCertificates",\n          "iam:PassRole",', 1)
        found = _reasons({LBC: mutated})
        self.assertIn("Load Balancer Controller policy must not grant ELB wildcards or IAM actions", found)

    def test_controller_mutation_with_wildcard_resource_is_rejected(self) -> None:
        mutated = _live(LBC).replace(
            '        Action = ["elasticloadbalancing:CreateRule"]\n        Resource = [',
            '        Action = ["elasticloadbalancing:CreateRule"]\n        Resource = [\n          "*",',
            1,
        )
        found = _reasons({LBC: mutated})
        self.assertIn("Load Balancer Controller mutations must not use Resource=*", found)

    def test_gwlb_named_policy_outside_target_module_is_not_evaluated(self) -> None:
        results = evaluated({"platform/terraform/modules/other/main.tf": _SCOPED_GWLB_POLICY}, *IDS)
        self.assertEqual(results, [])

    def test_live_targets_pass_every_policy(self) -> None:
        results = evaluated({MAIN: _live(MAIN), NATIVE: _live(NATIVE), LBC: _live(LBC)}, *IDS)
        self.assertEqual([(r.check_id, r.resource, r.details) for r in results if not r.passed], [])
        self.assertEqual({r.check_id for r in results if r.passed}, set(IDS))


_SCOPED_GWLB_POLICY = """
resource "aws_iam_role_policy" "gwlb" {
  policy = jsonencode({
    Statement = [
      {
        Sid = "GWLBDescribe"
        Action = [
          "elasticloadbalancing:DescribeLoadBalancers",
          "elasticloadbalancing:DescribeLoadBalancerAttributes",
          "elasticloadbalancing:DescribeTargetGroups",
          "elasticloadbalancing:DescribeTargetGroupAttributes",
          "elasticloadbalancing:DescribeTargetHealth",
          "elasticloadbalancing:DescribeListeners",
          "elasticloadbalancing:DescribeListenerAttributes",
          "elasticloadbalancing:DescribeTags"
        ]
        Resource = "*"
      },
      {
        Sid = "GWLBCreate"
        Action = [
          "elasticloadbalancing:CreateLoadBalancer",
          "elasticloadbalancing:CreateTargetGroup",
          "elasticloadbalancing:CreateListener"
        ]
        Resource = [
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/gwy/*",
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:listener/gwy/*/*/*",
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*"
        ]
        Condition = {
          StringEquals = {
            "aws:RequestTag/shifter:system"      = "shifter"
            "aws:RequestTag/shifter:environment" = var.environment
            "aws:RequestTag/ManagedBy"           = "terraform"
          }
        }
      },
      {
        Sid = "GWLBMutateOwned"
        Action = [
          "elasticloadbalancing:DeleteLoadBalancer",
          "elasticloadbalancing:DeleteTargetGroup",
          "elasticloadbalancing:DeleteListener",
          "elasticloadbalancing:RegisterTargets",
          "elasticloadbalancing:DeregisterTargets",
          "elasticloadbalancing:ModifyLoadBalancerAttributes",
          "elasticloadbalancing:ModifyTargetGroup",
          "elasticloadbalancing:ModifyTargetGroupAttributes",
          "elasticloadbalancing:RemoveTags"
        ]
        Resource = [
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/gwy/*",
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:listener/gwy/*/*/*",
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*"
        ]
        Condition = {
          StringEquals = {
            "elasticloadbalancing:ResourceTag/shifter:system"      = "shifter"
            "elasticloadbalancing:ResourceTag/shifter:environment" = var.environment
            "elasticloadbalancing:ResourceTag/ManagedBy"           = "terraform"
          }
        }
      },
      {
        Sid = "GWLBTagOnCreate"
        Action = [
          "elasticloadbalancing:AddTags"
        ]
        Resource = [
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:loadbalancer/gwy/*",
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:listener/gwy/*/*/*",
          "arn:aws:elasticloadbalancing:${local.region}:${local.account_id}:targetgroup/*"
        ]
        Condition = {
          StringEquals = {
            "elasticloadbalancing:CreateAction" = [
              "CreateLoadBalancer",
              "CreateTargetGroup",
              "CreateListener"
            ]
            "aws:RequestTag/shifter:system"      = "shifter"
            "aws:RequestTag/shifter:environment" = var.environment
            "aws:RequestTag/ManagedBy"           = "terraform"
          }
        }
      }
    ]
  })
}
"""


if __name__ == "__main__":
    unittest.main()
