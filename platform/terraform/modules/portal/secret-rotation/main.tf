# ------------------------------------------------------------------------------
# Generated-secret rotation (#3032)
# ------------------------------------------------------------------------------
# One signed rotation function rotates a set of generated secrets. Each secret
# has a fixed strategy (lambda/secret_rotation.py). The function calls only the
# public Secrets Manager API and reaches no private network resource. The owner
# of each secret declares its aws_lambda_permission and
# aws_secretsmanager_secret_rotation next to the secret.

locals {
  strategies = { for name, secret in var.secrets : secret.arn => secret.strategy }
}

data "archive_file" "rotation" {
  type        = "zip"
  source_file = "${path.module}/lambda/secret_rotation.py"
  output_path = "${path.root}/.terraform/${var.name}-secret-rotation.zip"
}

resource "aws_cloudwatch_log_group" "rotation" {
  name              = coalesce(var.log_group_name, "/aws/lambda/${var.name}-secret-rotation")
  retention_in_days = 365
  kms_key_id        = var.cloudwatch_logs_kms_key_arn

  tags = merge(var.tags, { Name = "${var.name}-secret-rotation-logs" })
}

module "rotation_package" {
  source = "../../lambda-signed-package"

  signing      = var.lambda_code_signing
  name         = "${var.name}-secret-rotation"
  package_path = data.archive_file.rotation.output_path
}

# Deploys only code that the root's Signer profile signed (#2313).
resource "aws_lambda_function" "rotation" {
  # checkov:skip=CKV_AWS_115:Secrets Manager invokes the rotation function serially on a schedule; reserved concurrency is unnecessary.
  # checkov:skip=CKV_AWS_116:Secrets Manager owns the rotation retry and failure state; a dead-letter queue does not apply.
  # checkov:skip=CKV_AWS_117:The function calls only the public Secrets Manager API; a VPC config needs interface endpoints for no security gain.
  # checkov:skip=CKV_AWS_173:The only environment value is the map of secret ARNs to strategies; no secret value is an environment variable.
  function_name           = "${var.name}-secret-rotation"
  s3_bucket               = module.rotation_package.s3_bucket
  s3_key                  = module.rotation_package.s3_key
  code_signing_config_arn = module.rotation_package.code_signing_config_arn
  handler                 = "secret_rotation.handler"
  runtime                 = "python3.12"
  timeout                 = 60
  memory_size             = 128

  role = aws_iam_role.rotation.arn

  # Send trace data to X-Ray (CKV_AWS_50, AWS-0066).
  tracing_config {
    mode = "Active"
  }

  environment {
    variables = {
      SECRET_STRATEGIES = jsonencode(local.strategies)
    }
  }

  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.rotation.name
  }

  tags = merge(var.tags, { Name = "${var.name}-secret-rotation" })

  depends_on = [aws_cloudwatch_log_group.rotation, aws_iam_role_policy.rotation]
}

resource "aws_iam_role" "rotation" {
  name                 = "${var.iam_name_prefix}-${var.name}-secret-rotation"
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

# X-Ray put actions and GetRandomPassword do not support resource-level
# permissions, so those statements use "*".
resource "aws_iam_role_policy" "rotation" {
  name = "secret-rotation"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.rotation.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "secretsmanager:DescribeSecret",
          "secretsmanager:GetSecretValue",
          "secretsmanager:PutSecretValue",
          "secretsmanager:UpdateSecretVersionStage",
        ]
        Resource = [for secret in values(var.secrets) : secret.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetRandomPassword"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:GenerateDataKey"]
        Resource = var.kms_key_arns
        Condition = {
          StringEquals = { "kms:ViaService" = "secretsmanager.${var.aws_region}.amazonaws.com" }
        }
      },
    ]
  })
}
