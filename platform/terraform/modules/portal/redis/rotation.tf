# ------------------------------------------------------------------------------
# Redis AUTH token automatic rotation (#159, #3032)
# ------------------------------------------------------------------------------
# A custom Secrets Manager rotation Lambda rotates the ElastiCache AUTH token on
# a schedule. ElastiCache is not a native Secrets Manager rotation target, so
# the Lambda (lambda/redis_rotation.py) drives the ElastiCache `ROTATE` update
# strategy: the previous token stays valid alongside the new one, and the new
# token is promoted to AWSCURRENT. The platform credential refresh restarts the
# consumers more often than the token rotates, so each pod holds a valid token.
locals {
  iam_name_prefix = coalesce(var.iam_name_prefix, var.name_prefix)
}

data "archive_file" "rotation" {
  type        = "zip"
  source_file = "${path.module}/lambda/redis_rotation.py"
  output_path = "${path.module}/lambda/redis_rotation.zip"
}

# Dedicated security group so the rotation Lambda can reach Redis (testSecret
# opens a TLS RESP AUTH check). Egress only; ingress to Redis is granted by the
# rule below on the Redis SG.
resource "aws_security_group" "rotation" {
  name        = "${var.name_prefix}-redis-rotation-sg"
  description = "Redis AUTH rotation Lambda"
  vpc_id      = var.vpc_id

  egress {
    description     = "HTTPS to the Secrets Manager and ElastiCache interface endpoints"
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    security_groups = [var.aws_endpoints_security_group_id]
  }

  egress {
    description     = "Redis TLS for the AUTH check"
    from_port       = 6379
    to_port         = 6379
    protocol        = "tcp"
    security_groups = [aws_security_group.this.id]
  }

  tags = merge(var.tags, {
    Name   = "${var.name_prefix}-redis-rotation-sg"
    Module = "redis"
  })
}

resource "aws_security_group_rule" "redis_from_rotation" {
  type                     = "ingress"
  from_port                = 6379
  to_port                  = 6379
  protocol                 = "tcp"
  source_security_group_id = aws_security_group.rotation.id
  security_group_id        = aws_security_group.this.id
  description              = "Redis AUTH rotation Lambda TLS auth check"
}

resource "aws_cloudwatch_log_group" "rotation" {
  name              = "/aws/lambda/${var.name_prefix}-redis-rotation"
  retention_in_days = 365
  # CloudWatch Logs cannot use the Secrets Manager CMK (its key policy is
  # scoped via kms:ViaService to secretsmanager only, so the logs service is
  # denied). Use the dedicated CloudWatch Logs CMK, whose key policy grants
  # the logs.<region> service principal.
  kms_key_id = var.cloudwatch_logs_kms_key_arn

  tags = merge(var.tags, {
    Name   = "${var.name_prefix}-redis-rotation-logs"
    Module = "redis"
  })
}

module "rotation_package" {
  source = "../../lambda-signed-package"

  signing      = var.lambda_code_signing
  name         = "redis-rotation"
  package_path = data.archive_file.rotation.output_path
}

# Deploys only code that the portal root's Signer profile signed (#2313).
resource "aws_lambda_function" "rotation" {
  # checkov:skip=CKV_AWS_115:Reserved concurrency is unnecessary; Secrets Manager invokes the rotation function serially on a schedule.
  # checkov:skip=CKV_AWS_116:DLQ does not apply; Secrets Manager owns the rotation retry/alarm lifecycle.
  # checkov:skip=CKV_AWS_173:Env vars are non-sensitive (replication-group id, Redis host/port); the AUTH token is read from Secrets Manager, never an env var.
  function_name           = "${var.name_prefix}-redis-rotation"
  s3_bucket               = module.rotation_package.s3_bucket
  s3_key                  = module.rotation_package.s3_key
  code_signing_config_arn = module.rotation_package.code_signing_config_arn
  handler                 = "redis_rotation.handler"
  runtime                 = "python3.12"
  timeout                 = 900
  memory_size             = 128

  role = aws_iam_role.rotation.arn

  tracing_config {
    mode = "Active"
  }

  vpc_config {
    subnet_ids         = var.subnet_ids
    security_group_ids = [aws_security_group.rotation.id]
  }

  environment {
    variables = {
      REPLICATION_GROUP_ID = "${var.name_prefix}-redis"
      REDIS_HOST           = aws_elasticache_replication_group.ha.primary_endpoint_address
      REDIS_PORT           = "6379"
    }
  }

  tags = merge(var.tags, {
    Name   = "${var.name_prefix}-redis-rotation"
    Module = "redis"
  })

  depends_on = [aws_cloudwatch_log_group.rotation, aws_iam_role_policy.rotation_xray]
}

resource "aws_lambda_permission" "rotation" {
  statement_id  = "AllowSecretsManagerInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.rotation.function_name
  principal     = "secretsmanager.amazonaws.com"
  source_arn    = aws_secretsmanager_secret.redis_auth.arn
}

resource "aws_secretsmanager_secret_rotation" "redis_auth" {
  # checkov:skip=CKV_AWS_304:Rotation is configured here; redis_auth_rotation_days is bounded to <=90 by variable validation, so the cadence is always within the 90-day window. Checkov cannot resolve the variable default to confirm it.
  secret_id           = aws_secretsmanager_secret.redis_auth.id
  rotation_lambda_arn = aws_lambda_function.rotation.arn

  rotation_rules {
    automatically_after_days = var.redis_auth_rotation_days
  }

  depends_on = [aws_lambda_permission.rotation]
}

# ------------------------------------------------------------------------------
# Rotation Lambda IAM
# ------------------------------------------------------------------------------

resource "aws_iam_role" "rotation" {
  name = "${local.iam_name_prefix}-redis-rotation-role"

  # The deploy role's iam:CreateRole is conditioned on this exact CI
  # permissions boundary; without it, creating this role is denied.
  permissions_boundary = var.permissions_boundary_arn != "" ? var.permissions_boundary_arn : null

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

# VPC ENI management for a VPC-attached Lambda. CreateNetworkInterface etc. do
# not support resource-level scoping, hence the "*" resource (AWS-documented).
resource "aws_iam_role_policy" "rotation_vpc" {
  name = "vpc-eni"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ec2:CreateNetworkInterface",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DeleteNetworkInterface",
      ]
      Resource = "*"
    }]
  })
}

resource "aws_iam_role_policy" "rotation_xray" {
  name = "xray"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      # X-Ray trace segments have no resource-level permissions.
      Effect   = "Allow"
      Action   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
      Resource = "*"
    }]
  })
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

resource "aws_iam_role_policy" "rotation_secrets" {
  name = "secrets"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue",
          "secretsmanager:PutSecretValue",
          "secretsmanager:UpdateSecretVersionStage",
          "secretsmanager:DescribeSecret",
        ]
        Resource = aws_secretsmanager_secret.redis_auth.arn
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:GenerateDataKey"]
        Resource = var.secrets_kms_key_arn
      },
    ]
  })
}

resource "aws_iam_role_policy" "rotation_elasticache" {
  name = "elasticache"
  role = aws_iam_role.rotation.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "elasticache:ModifyReplicationGroup",
        "elasticache:DescribeReplicationGroups",
      ]
      Resource = "arn:aws:elasticache:*:*:replicationgroup:${var.name_prefix}-redis"
    }]
  })
}
