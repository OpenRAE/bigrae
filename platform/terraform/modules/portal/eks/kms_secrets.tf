data "aws_caller_identity" "current" {}

resource "aws_kms_key" "cluster" {
  description             = "EKS secrets and control-plane logs for ${var.cluster_name}"
  enable_key_rotation     = true
  deletion_window_in_days = 30

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableAccountAdministration"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "AllowCloudWatchLogs"
        Effect    = "Allow"
        Principal = { Service = "logs.${var.aws_region}.amazonaws.com" }
        Action = [
          "kms:Decrypt",
          "kms:Encrypt",
          "kms:GenerateDataKey*",
          "kms:ReEncrypt*",
        ]
        Resource = "*"
        Condition = {
          ArnLike = {
            "kms:EncryptionContext:aws:logs:arn" = [
              "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/eks/${var.cluster_name}/*",
              "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/vpc/${var.cluster_name}/*",
              "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:aws-waf-logs-${var.cluster_name}*",
            ]
          }
        }
      },
    ]
  })

  tags = merge(var.tags, {
    Name = "${var.cluster_name}-cluster"
  })
}

resource "aws_kms_alias" "cluster" {
  name          = "alias/${var.cluster_name}-cluster"
  target_key_id = aws_kms_key.cluster.key_id
}

resource "aws_kms_key" "secrets" {
  description             = "Secrets Manager payloads for ${var.cluster_name}"
  enable_key_rotation     = true
  deletion_window_in_days = 30

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableAccountAdministration"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "AllowAccountUseThroughSecretsManager"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action = [
          "kms:Decrypt",
          "kms:DescribeKey",
          "kms:Encrypt",
          "kms:GenerateDataKey*",
          "kms:ReEncrypt*",
          "kms:CreateGrant",
        ]
        Resource = "*"
        Condition = {
          StringEquals = {
            "kms:CallerAccount" = data.aws_caller_identity.current.account_id
            "kms:ViaService"    = "secretsmanager.${var.aws_region}.amazonaws.com"
          }
          StringLike = {
            "kms:EncryptionContext:SecretARN" = "arn:aws:secretsmanager:${var.aws_region}:${data.aws_caller_identity.current.account_id}:secret:shifter/${var.environment}/eks/*"
          }
        }
      },
    ]
  })

  tags = merge(var.tags, {
    Name = "${var.cluster_name}-secrets"
  })
}

resource "aws_kms_alias" "secrets" {
  name          = "alias/${var.cluster_name}-secrets"
  target_key_id = aws_kms_key.secrets.key_id
}

resource "aws_secretsmanager_secret" "platform" {
  for_each = var.secret_names

  name                    = "shifter/${var.environment}/eks/${each.value}"
  description             = "Platform secret ${each.value} for ${var.cluster_name}"
  kms_key_id              = aws_kms_key.secrets.arn
  recovery_window_in_days = 30

  tags = merge(var.tags, {
    Name = "${var.cluster_name}-${replace(each.value, "/", "-")}"
  })
}

# ------------------------------------------------------------------------------
# Canonical secrets (#3032)
# ------------------------------------------------------------------------------
# Each value has one secret. This module owns the platform secrets above. RDS
# owns the master credential. The portal stack owns the Cognito client and the
# Redis AUTH secrets and publishes their ARNs to Parameter Store. Workloads read
# each canonical secret directly; nothing copies a secret value.

data "aws_ssm_parameter" "portal_cognito_secret_arn" {
  name = "/shifter/${var.environment}/portal/cognito-secret-arn"
}

data "aws_ssm_parameter" "portal_cognito_rotation_lambda_arn" {
  name = "/shifter/${var.environment}/portal/cognito-rotation-lambda-arn"
}

data "aws_ssm_parameter" "portal_dc_domain_password_secret_arn" {
  name = "/shifter/${var.environment}/portal/dc-domain-password-secret-arn"
}

data "aws_ssm_parameter" "portal_dc_domain_password_rotation_lambda_arn" {
  name = "/shifter/${var.environment}/portal/dc-domain-password-rotation-lambda-arn"
}

data "aws_kms_alias" "portal_secrets" {
  name = "alias/shifter-${var.environment}-secrets-manager"
}

locals {
  secret_arns = merge(
    { for name, secret in aws_secretsmanager_secret.platform : name => secret.arn },
    {
      database = data.aws_db_instance.portal.master_user_secret[0].secret_arn
      cognito  = nonsensitive(data.aws_ssm_parameter.portal_cognito_secret_arn.value)
    },
    local.portal_redis_active ? { redis = nonsensitive(data.aws_ssm_parameter.portal_redis_secret_arn[0].value) } : {},
  )
  secret_kms_key_arns = [aws_kms_key.secrets.arn, data.aws_kms_alias.portal_secrets.target_key_arn]
}
