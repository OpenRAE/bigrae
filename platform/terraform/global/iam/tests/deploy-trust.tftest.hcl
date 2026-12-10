# Deploy role trust contract (ADR-073).
#
# Proves that only named operator principals can assume the deploy role, that
# an IAM user needs MFA and its own user name as source identity, and that the
# role holds no GitHub trust.

mock_provider "aws" {
  override_during = plan
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_resource "aws_iam_outbound_web_identity_federation" {
    defaults = { issuer_identifier = "https://11111111-2222-3333-4444-555555555555.tokens.sts.global.api.aws" }
  }
}

variables {
  environment = "example"
  aws_region  = "us-east-2"
  operator_principal_arns = [
    "arn:aws:iam::123456789012:user/synthetic-operator",
    "arn:aws:iam::123456789012:role/synthetic-workforce-admin",
  ]
}

run "named_operators_require_mfa_or_exact_role" {
  command = plan
  assert {
    condition     = aws_iam_role.deploy.name == "shifter-example-deploy"
    error_message = "The deploy role name must derive from the deployment name."
  }
  assert {
    condition = alltrue([
      for statement in jsondecode(aws_iam_role.deploy.assume_role_policy).Statement :
      statement.Sid != "NamedOperatorUsersWithMfa" || (
        statement.Principal.AWS == ["arn:aws:iam::123456789012:user/synthetic-operator"]
        && statement.Condition.Bool["aws:MultiFactorAuthPresent"] == "true"
        && statement.Condition.StringEquals["sts:SourceIdentity"] == "$${aws:username}"
      )
    ])
    error_message = "An IAM user operator must present MFA and its own user name as source identity."
  }
  assert {
    condition = length([
      for statement in jsondecode(aws_iam_role.deploy.assume_role_policy).Statement :
      statement if statement.Sid == "NamedOperatorRoles" && statement.Principal.AWS == ["arn:aws:iam::123456789012:role/synthetic-workforce-admin"]
    ]) == 1
    error_message = "A role operator must be trusted by its exact ARN only."
  }
  assert {
    condition = alltrue([
      for statement in jsondecode(aws_iam_role.deploy.assume_role_policy).Statement :
      !can(statement.Principal.Federated) && statement.Action != "sts:AssumeRoleWithWebIdentity"
    ])
    error_message = "The deploy role must hold no web identity federation trust."
  }
}

run "no_operator_is_refused" {
  command = plan
  variables {
    operator_principal_arns = []
  }
  expect_failures = [var.operator_principal_arns]
}

run "wildcard_operator_is_refused" {
  command = plan
  variables {
    operator_principal_arns = ["arn:aws:iam::123456789012:role/*"]
  }
  expect_failures = [var.operator_principal_arns]
}

run "tunnel_is_limited_to_the_tagged_access_node_and_port_forwarding" {
  command = plan
  assert {
    condition = toset(flatten([
      for statement in jsondecode(aws_iam_role_policy.operator_access_tunnel.policy).Statement : statement.Resource if contains(flatten([statement.Action]), "ssm:StartSession")
      ])) == toset([
      "arn:aws:ec2:us-east-2:123456789012:instance/*",
      "arn:aws:ssm:us-east-2::document/AWS-StartPortForwardingSessionToRemoteHost",
    ])
    error_message = "The deploy role may start only the port-forwarding document on instances."
  }
  assert {
    condition = alltrue([
      for statement in jsondecode(aws_iam_role_policy.operator_access_tunnel.policy).Statement :
      statement.Sid != "StartTunnelOnAccessNode" || statement.Condition.StringEquals["ssm:resourceTag/shifter:operator-access"] == "example"
    ])
    error_message = "Instance sessions must require this environment's operator access tag."
  }
}
