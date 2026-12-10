# Generated-secret rotation function contract (#3032).
#
# Proves that each secret is bound to its fixed strategy, that the role may
# rotate only the named secrets, and that key use is limited to Secrets
# Manager. Credential-free: a mock provider synthesizes AWS and the signed
# package; the archive provider builds the real package.

mock_provider "aws" {
  override_during = plan
}

override_resource {
  target = aws_iam_role.rotation
  values = { arn = "arn:aws:iam::123456789012:role/shifter-example-example-secret-rotation" }
}

override_resource {
  target = aws_cloudwatch_log_group.rotation
  values = { arn = "arn:aws:logs:us-east-2:123456789012:log-group:/aws/lambda/example-secret-rotation" }
}

override_resource {
  target = module.rotation_package.aws_signer_signing_job.this
  values = {
    signed_object = [{ s3 = [{ bucket = "test-lambda-artifacts", key = "signed/example-secret-rotation/mock.zip" }] }]
  }
}

variables {
  name                     = "example"
  iam_name_prefix          = "shifter-example"
  aws_region               = "us-east-2"
  permissions_boundary_arn = "arn:aws:iam::123456789012:policy/shifter-example-ci-role-boundary"
  lambda_code_signing = {
    bucket                  = "test-lambda-artifacts"
    kms_key_arn             = "arn:aws:kms:us-east-2:123456789012:key/mock-artifacts"
    signing_profile_name    = "shifter_example_lambda"
    code_signing_config_arn = "arn:aws:lambda:us-east-2:123456789012:code-signing-config:csc-0123456789abcdef0"
  }
  kms_key_arns                = ["arn:aws:kms:us-east-2:123456789012:key/mock-secrets"]
  cloudwatch_logs_kms_key_arn = "arn:aws:kms:us-east-2:123456789012:key/mock-logs"
  secrets = {
    django = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:example-django", strategy = "django-staged" }
    dc     = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:example-dc", strategy = "password" }
  }
}

run "strategies_and_scope_are_fixed" {
  command = apply

  assert {
    condition = jsondecode(aws_lambda_function.rotation.environment[0].variables.SECRET_STRATEGIES) == {
      "arn:aws:secretsmanager:us-east-2:123456789012:secret:example-django" = "django-staged"
      "arn:aws:secretsmanager:us-east-2:123456789012:secret:example-dc"     = "password"
    }
    error_message = "Configuration, not secret content, binds each secret to its strategy."
  }

  assert {
    condition = toset(flatten([
      for statement in jsondecode(aws_iam_role_policy.rotation.policy).Statement :
      statement.Resource if contains(flatten([statement.Action]), "secretsmanager:PutSecretValue")
      ])) == toset([
      "arn:aws:secretsmanager:us-east-2:123456789012:secret:example-django",
      "arn:aws:secretsmanager:us-east-2:123456789012:secret:example-dc",
    ])
    error_message = "The function may write only the secrets it rotates."
  }

  assert {
    condition = alltrue([
      for statement in jsondecode(aws_iam_role_policy.rotation.policy).Statement :
      !contains(flatten([statement.Action]), "kms:Decrypt") || statement.Condition.StringEquals["kms:ViaService"] == "secretsmanager.us-east-2.amazonaws.com"
    ])
    error_message = "Key use must go through Secrets Manager."
  }

  assert {
    condition     = aws_iam_role.rotation.permissions_boundary == "arn:aws:iam::123456789012:policy/shifter-example-ci-role-boundary"
    error_message = "The role must carry the deploy permissions boundary."
  }
}

run "unknown_strategy_is_refused" {
  command = plan

  variables {
    secrets = {
      other = { arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:example-other", strategy = "plain" }
    }
  }

  expect_failures = [var.secrets]
}
