# ------------------------------------------------------------------------------
# Cognito client-secret rotation (#159, #3032)
# ------------------------------------------------------------------------------
# Secrets Manager rotates the OIDC bundle every rotation_days. The function
# adds a second client secret with AddUserPoolClientSecret and stages it. The
# previous secret stays valid until the next rotation, so pods that started
# before the rotation keep signing in. The client ID does not change.

data "archive_file" "rotation" {
  type        = "zip"
  source_file = "${path.module}/lambda/cognito_rotation.py"
  output_path = "${path.module}/lambda/cognito_rotation.zip"
}

resource "aws_cloudwatch_log_group" "rotation" {
  name              = "/aws/lambda/${var.name_prefix}-cognito-rotation"
  retention_in_days = 365
  kms_key_id        = aws_kms_key.cloudwatch_logs.arn

  tags = merge(var.tags, { Name = "${var.name_prefix}-cognito-rotation-logs" })
}

module "rotation_package" {
  source = "../../lambda-signed-package"

  signing      = var.lambda_code_signing
  name         = "cognito-rotation"
  package_path = data.archive_file.rotation.output_path
}

# Deploys only code that the portal root's Signer profile signed (#2313).
resource "aws_lambda_function" "rotation" {
  # checkov:skip=CKV_AWS_115:Secrets Manager invokes the rotation function serially on a schedule; reserved concurrency is unnecessary.
  # checkov:skip=CKV_AWS_116:Secrets Manager owns the rotation retry and failure state; a dead-letter queue does not apply.
  # checkov:skip=CKV_AWS_117:Calls only the public Cognito and Secrets Manager APIs; a VPC config needs interface endpoints for no security gain.
  function_name           = "${var.name_prefix}-cognito-rotation"
  s3_bucket               = module.rotation_package.s3_bucket
  s3_key                  = module.rotation_package.s3_key
  code_signing_config_arn = module.rotation_package.code_signing_config_arn
  handler                 = "cognito_rotation.handler"
  runtime                 = "python3.12"
  timeout                 = 120
  memory_size             = 128

  role = aws_iam_role.rotation.arn

  # Send trace data to X-Ray (CKV_AWS_50, AWS-0066).
  tracing_config {
    mode = "Active"
  }

  tags = merge(var.tags, { Name = "${var.name_prefix}-cognito-rotation" })

  depends_on = [aws_cloudwatch_log_group.rotation, aws_iam_role_policy.rotation_xray]
}

# ------------------------------------------------------------------------------
# Rotation Lambda IAM
# ------------------------------------------------------------------------------

resource "aws_iam_role" "rotation" {
  name                 = "${local.iam_name_prefix}-cognito-rotation-role"
  permissions_boundary = var.permissions_boundary_arn

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })

  tags = var.tags
}

resource "aws_iam_role_policy" "rotation_logs" {
  name = "logs"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.rotation.arn}:*"
    }]
  })
}

# X-Ray write access for active tracing. The X-Ray put actions do not
# support resource-level permissions, so the resource is "*".
resource "aws_iam_role_policy" "rotation_xray" {
  name = "xray"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
      Resource = "*"
    }]
  })
}

resource "aws_iam_role_policy" "rotation_secrets" {
  name = "secrets"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue", "secretsmanager:DescribeSecret", "secretsmanager:UpdateSecretVersionStage"]
        Resource = aws_secretsmanager_secret.cognito_client.arn
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:GenerateDataKey"]
        Resource = var.secrets_kms_key_arn
      },
    ]
  })
}

resource "aws_iam_role_policy" "rotation_cognito" {
  name = "cognito"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "cognito-idp:AddUserPoolClientSecret",
        "cognito-idp:DeleteUserPoolClientSecret",
        "cognito-idp:ListUserPoolClientSecrets",
      ]
      Resource = aws_cognito_user_pool.main.arn
    }]
  })
}

resource "aws_lambda_permission" "rotation" {
  statement_id  = "AllowSecretsManagerInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.rotation.function_name
  principal     = "secretsmanager.amazonaws.com"
  source_arn    = aws_secretsmanager_secret.cognito_client.arn
}

resource "aws_secretsmanager_secret_rotation" "cognito_client" {
  # checkov:skip=CKV_AWS_304:Default is 30 days; ADR-073 allows operator-configured intervals (2-365 days) or explicit never opt-out.
  count = var.rotation_days == null ? 0 : 1

  secret_id           = aws_secretsmanager_secret.cognito_client.id
  rotation_lambda_arn = aws_lambda_function.rotation.arn
  # The first rotation waits for the schedule; Terraform wrote the first secret.
  rotate_immediately = false

  rotation_rules {
    automatically_after_days = var.rotation_days
  }

  lifecycle {
    # Portal UI owns schedule overrides after initial creation (#3032).
    ignore_changes = [rotation_rules]
  }

  depends_on = [
    aws_lambda_permission.rotation,
    aws_iam_role_policy.rotation_secrets,
    aws_iam_role_policy.rotation_cognito,
    aws_secretsmanager_secret_version.cognito_client,
  ]
}
