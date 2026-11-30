# Portal-RDS Module - Customer-Managed KMS Key for storage + Performance Insights
#
# CMK for RDS storage encryption and Performance Insights (CKV_AWS_354).
# Distinct from the CloudWatch log groups CMK in kms.tf so the RDS service
# grant doesn't bleed into the log-group surface.

locals {
  iam_name_prefix = coalesce(var.iam_name_prefix, var.name_prefix)
}

resource "aws_kms_key" "rds" {
  description             = "CMK for shifter portal-rds storage + Performance Insights (CKV_AWS_354)"
  enable_key_rotation     = true
  deletion_window_in_days = 30

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableRootAccountAdmin"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.kms_account.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "AllowRDSService"
        Effect    = "Allow"
        Principal = { Service = "rds.amazonaws.com" }
        Action = [
          "kms:Encrypt",
          "kms:Decrypt",
          "kms:ReEncrypt*",
          "kms:GenerateDataKey*",
          "kms:DescribeKey",
          "kms:CreateGrant",
        ]
        Resource = "*"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = data.aws_caller_identity.kms_account.account_id
          }
        }
      },
    ]
  })

  tags = merge(var.tags, {
    Name   = "${var.name_prefix}-portal-rds-cmk"
    Module = "rds"
  })
}

resource "aws_kms_alias" "rds" {
  name          = "alias/${var.name_prefix}-portal-rds"
  target_key_id = aws_kms_key.rds.key_id
}

# Custom parameter group: connection, duration, and lock-wait logging without
# SQL text, plus force SSL. Statement text can hold submitted flags, search
# terms, and credentials, so no setting logs it (as on GCP, #2084). See the
# ADR-004-R11 exception for CKV2_AWS_30 (#537).
resource "aws_db_parameter_group" "this" {
  name        = "${var.name_prefix}-postgres-pg"
  family      = "postgres${split(".", var.engine_version)[0]}"
  description = "Custom parameter group for ${var.name_prefix} portal RDS (no-SQL-text logging + force SSL)"

  parameter {
    name  = "log_statement"
    value = "none"
  }

  parameter {
    name  = "log_min_duration_statement"
    value = "-1"
  }

  # Failed statements would otherwise log their SQL text at the default ERROR level.
  parameter {
    name  = "log_min_error_statement"
    value = "panic"
  }

  parameter {
    name  = "log_connections"
    value = "1"
  }

  parameter {
    name  = "log_disconnections"
    value = "1"
  }

  parameter {
    name  = "log_duration"
    value = "1"
  }

  parameter {
    name  = "log_lock_waits"
    value = "1"
  }

  # Encryption in transit (CKV2_AWS_69) - require SSL/TLS for all client
  # connections. rds.force_ssl=1 needs `pending-reboot` apply method.
  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }

  tags = merge(var.tags, {
    Name   = "${var.name_prefix}-postgres-pg"
    Module = "rds"
  })
}

# Enhanced monitoring role (CKV_AWS_118).
resource "aws_iam_role" "enhanced_monitoring" {
  name                 = "${local.iam_name_prefix}-rds-enhanced-monitoring"
  permissions_boundary = var.permissions_boundary_arn

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "monitoring.rds.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })

  tags = merge(var.tags, {
    Module = "rds"
  })
}

resource "aws_iam_role_policy_attachment" "enhanced_monitoring" {
  role       = aws_iam_role.enhanced_monitoring.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole"
}
