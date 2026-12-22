# Environment variables - NO DEFAULTS

# ------------------------------------------------------------------------------
# General
# ------------------------------------------------------------------------------

variable "environment" {
  description = "Environment name (e.g., prod, dev)"
  type        = string
}

# Renderer-owned backend selection (PLAT-2005). Supplied at deploy time via a
# rendered cloud_provider.auto.tfvars (shifter-config render-runtime), never a
# committed terraform.tfvars literal. No default: a missing tfvar must fail
# the plan loudly instead of silently synthesizing "aws".
variable "cloud_provider" {
  description = "Backend identity ('aws', 'gcp', ...) threaded to the portal ec2 and engine-provisioner module calls. Rendered from shifter.yaml's settings.backend; must not be hardcoded or defaulted here."
  type        = string
}

variable "aws_region" {
  description = "AWS region"
  type        = string
}

variable "log_retention_days" {
  description = "CloudWatch log retention in days"
  type        = number
  default     = 365
}

variable "tags" {
  description = "Common tags to apply to all resources"
  type        = map(string)
  default     = {}
}

# ------------------------------------------------------------------------------
# VPC
# ------------------------------------------------------------------------------

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "eks_vpc_cidr" {
  description = "CIDR block of the EKS control-plane VPC, allowed to reach the portal RDS/Redis over the portal<->EKS VPC peering. The portal app + provisioner run as pods in the EKS VPC (the legacy in-VPC ECS/EC2 runtime was retired), so this is the data-plane ingress source. Must match the eks root's vpc_cidr."
  type        = string
  default     = "10.80.0.0/16"
}

variable "az_count" {
  description = "Number of availability zones to use"
  type        = number
  default     = 2
}

variable "enable_nat_gateway" {
  description = "Whether to create a NAT gateway for private subnet internet access"
  type        = bool
  default     = true
}

# ------------------------------------------------------------------------------
# RDS
# ------------------------------------------------------------------------------

variable "db_name" {
  description = "Name of the database to create"
  type        = string
  default     = "shifter"
}

variable "db_username" {
  description = "Master username for the database"
  type        = string
  default     = "shifter_admin"
}

variable "db_engine_version" {
  description = "PostgreSQL engine version"
  type        = string
  default     = "16"
}

variable "db_ca_cert_identifier" {
  description = "RDS CA certificate identifier for portal and provisioner database TLS."
  type        = string
  default     = "rds-ca-rsa2048-g1"
}

variable "db_instance_class" {
  description = "RDS instance class"
  type        = string
  default     = "db.t3.large"
}

variable "db_allocated_storage" {
  description = "Initial allocated storage in GB"
  type        = number
  default     = 20
}

variable "db_max_allocated_storage" {
  description = "Maximum storage for autoscaling in GB"
  type        = number
  default     = 100
}

variable "db_multi_az" {
  description = "Enable Multi-AZ deployment"
  type        = bool
  default     = true
}

variable "db_backup_retention_days" {
  description = "Number of days to retain backups"
  type        = number
  default     = 7
}

variable "db_deletion_protection" {
  description = "Enable deletion protection. scripts/bootstrap/aws_env_destroy.py sets it to false for an intended teardown."
  type        = bool
  default     = true
}

variable "db_skip_final_snapshot" {
  description = "Skip final snapshot on deletion"
  type        = bool
  default     = false
}

variable "redis_apply_immediately" {
  description = "Apply ElastiCache Redis modifications during the deploy instead of queueing them for the maintenance window."
  type        = bool
  default     = false
}

variable "db_apply_immediately" {
  description = "Apply portal RDS modifications during the deploy instead of queueing them for the maintenance window."
  type        = bool
  default     = false
}

# ECR values come from terraform_remote_state.foundation

variable "terraform_state_bucket" {
  description = "S3 bucket hosting Terraform state for this deployment instance"
  type        = string
}

variable "terraform_state_region" {
  description = "AWS region for the Terraform state bucket"
  type        = string
}

variable "cognito_deletion_protection" {
  description = "Protect the Cognito user pool from deletion. The destroy command lifts it for an intended teardown."
  type        = bool
  default     = true
}

variable "secret_recovery_window_days" {
  description = "Secrets Manager recovery window for the portal app and DC secrets. 0 deletes immediately, which a disposable deployment needs to recreate the same names."
  type        = number
  default     = 7

  validation {
    condition     = var.secret_recovery_window_days == 0 || (var.secret_recovery_window_days >= 7 && var.secret_recovery_window_days <= 30)
    error_message = "secret_recovery_window_days must be 0 or 7-30."
  }
}

variable "dc_domain_password_rotation_days" {
  description = "Automatic rotation interval in days for the DC domain password secret (1-365). Set to null to disable automatic rotation (immediate rotation remains available)."
  type        = number
  default     = 30

  validation {
    condition     = var.dc_domain_password_rotation_days == null || (var.dc_domain_password_rotation_days >= 1 && var.dc_domain_password_rotation_days <= 365 && floor(var.dc_domain_password_rotation_days) == var.dc_domain_password_rotation_days)
    error_message = "dc_domain_password_rotation_days must be a whole number between 1 and 365, or null to disable automatic rotation."
  }
}

variable "db_master_password_rotation_days" {
  description = "Automatic rotation interval in days for the RDS-managed master password secret (1-365). Set to null to disable automatic rotation (immediate rotation remains available)."
  type        = number
  default     = 7

  validation {
    condition     = var.db_master_password_rotation_days == null || (var.db_master_password_rotation_days >= 1 && var.db_master_password_rotation_days <= 365 && floor(var.db_master_password_rotation_days) == var.db_master_password_rotation_days)
    error_message = "db_master_password_rotation_days must be a whole number between 1 and 365, or null to disable automatic rotation."
  }
}

variable "cognito_secret_rotation_days" {
  description = "Automatic rotation interval in days for the Cognito client secret (2-365 so daily consumer refresh completes between rotations). Set to null to disable automatic rotation (immediate rotation remains available)."
  type        = number
  default     = 30

  validation {
    condition     = var.cognito_secret_rotation_days == null || (var.cognito_secret_rotation_days >= 2 && var.cognito_secret_rotation_days <= 365 && floor(var.cognito_secret_rotation_days) == var.cognito_secret_rotation_days)
    error_message = "cognito_secret_rotation_days must be a whole number between 2 and 365, or null to disable automatic rotation."
  }
}

# ------------------------------------------------------------------------------
# ALB
# ------------------------------------------------------------------------------

variable "domain_name" {
  description = "Domain name for ACM certificate (e.g., shifter.example.com)"
  type        = string
}

# ------------------------------------------------------------------------------
# Cognito
# ------------------------------------------------------------------------------

variable "cognito_domain_prefix" {
  description = "Domain prefix for Cognito hosted UI (must be globally unique)"
  type        = string
}

variable "allowed_email_domains" {
  description = "List of allowed email domains for signup"
  type        = list(string)
  default     = []
}

variable "allowed_emails" {
  description = "List of specific allowed emails (for external users)"
  type        = list(string)
  default     = []
}

# ------------------------------------------------------------------------------
# S3
# ------------------------------------------------------------------------------

variable "user_storage_bucket" {
  description = "S3 bucket name for user file storage (must be globally unique)"
  type        = string
}

# ------------------------------------------------------------------------------
# Provisioner
# ------------------------------------------------------------------------------

# ------------------------------------------------------------------------------
# Autoscaling
# ------------------------------------------------------------------------------

variable "enable_redis" {
  description = <<-EOT
    Wire Redis as the Django Channels backend for the portal runtime
    (ADR-018, #849). Environment-owned and INDEPENDENT of enable_autoscaling:
    a single-instance dev portal may use Redis, and an environment may disable
    Redis to save cost without changing ASG posture. When true, the Redis
    endpoint is published to SSM and the container runs with
    CHANNEL_LAYER_BACKEND=redis (fail-closed if the endpoint is missing); when
    false, the portal runs CHANNEL_LAYER_BACKEND=in_memory.
  EOT
  type        = bool
  default     = true
}

# Portal app-saturation autoscaling + observability (#940). Scale-out tracks ALB
# request-path saturation instead of average EC2 CPU.
variable "portal_capacity_metrics_enabled" {
  description = "Enable the per-worker Shifter/PortalCapacity metrics emitter (PORTAL_CAPACITY_METRICS_ENABLED)."
  type        = bool
  default     = false
}

variable "portal_worker_soft_concurrency" {
  description = "Busy-ratio denominator: soft concurrent in-flight HTTP request target per portal web worker (PORTAL_WORKER_SOFT_CONCURRENCY)."
  type        = number
  default     = 6
}

# ------------------------------------------------------------------------------
# Redis
# ------------------------------------------------------------------------------

variable "redis_node_type" {
  description = "ElastiCache Redis node type"
  type        = string
  default     = "cache.t3.medium"
}

variable "redis_engine_version" {
  description = "ElastiCache Redis engine version"
  type        = string
  default     = "7.1"
}

# ------------------------------------------------------------------------------
# Log Aggregation
# ------------------------------------------------------------------------------

variable "enable_log_aggregation" {
  description = "Enable log aggregation infrastructure (S3, SQS, Firehose)"
  type        = bool
  default     = true
}

# ------------------------------------------------------------------------------
# Phase 5: Additional Log Sources
# ------------------------------------------------------------------------------

variable "enable_alb_access_logs" {
  description = "Enable ALB access logs to S3"
  type        = bool
  default     = false
}

variable "enable_vpc_flow_logs" {
  description = "Enable VPC flow logs to CloudWatch"
  type        = bool
  default     = true
}

variable "enable_rds_log_exports" {
  description = "Enable RDS CloudWatch log exports"
  type        = bool
  default     = true
}

variable "enable_waf_logging" {
  description = "Enable WAF logging to Firehose"
  type        = bool
  default     = true
}

# ------------------------------------------------------------------------------
# Portal east-west inspection (#122)
# ------------------------------------------------------------------------------

variable "enable_portal_inspection" {
  description = "Insert an AWS Network Firewall east-west inspection boundary between the portal public (ALB) tier and the private services tier. Requires enable_log_aggregation = true."
  type        = bool
  default     = false
}

variable "firewall_log_retention_days" {
  description = "CloudWatch retention in days for portal Network Firewall FLOW / ALERT logs."
  type        = number
  default     = 365
}

variable "portal_inspection_delete_protection" {
  description = "Enable delete protection on the portal inspection Network Firewall. Dev sets false to allow intentional teardown; prod keeps true. Mirrors the db_deletion_protection convention."
  type        = bool
  default     = true
}

# ------------------------------------------------------------------------------
# Engine Provisioner
# ------------------------------------------------------------------------------

# The DC Administrator password is intentionally not a Terraform variable.
# It lives in aws_secretsmanager_secret.dc_domain_password (created by
# the engine-provisioner module) with the value managed out-of-band, and
# is plumbed to the engine task via ECS `secrets = [...]` and to the
# portal Django container via the portal/ssm + ec2 modules and
# entrypoint.sh.

# ------------------------------------------------------------------------------
# Guacamole
# ------------------------------------------------------------------------------

# ------------------------------------------------------------------------------
# Messaging (SNS/SQS)
# ------------------------------------------------------------------------------

variable "messaging_consumers" {
  description = "List of consumer names for SQS queues"
  type        = list(string)
  default     = ["cms", "engine", "mc"]
}

variable "messaging_visibility_timeout_seconds" {
  description = "SQS visibility timeout in seconds"
  type        = number
  default     = 60
}

variable "messaging_message_retention_seconds" {
  description = "SQS message retention period in seconds"
  type        = number
  default     = 86400
}

variable "messaging_enable_dlq" {
  description = "Enable dead letter queues for failed messages"
  type        = bool
  default     = true
}

variable "messaging_dlq_max_receive_count" {
  description = "Number of times a message can be received before moving to DLQ"
  type        = number
  default     = 3
}

variable "messaging_dlq_message_retention_seconds" {
  description = "DLQ message retention period in seconds"
  type        = number
  default     = 1209600
}

variable "messaging_enable_alarms" {
  description = "Enable CloudWatch alarms for queue monitoring"
  type        = bool
  default     = true
}

variable "messaging_alarm_queue_depth_threshold" {
  description = "Alarm threshold for approximate number of messages in queue"
  type        = number
  default     = 100
}

variable "messaging_alarm_message_age_threshold" {
  description = "Alarm threshold for oldest message age in seconds"
  type        = number
  default     = 300
}

variable "messaging_alarm_dlq_threshold" {
  description = "Alarm threshold for messages in DLQ"
  type        = number
  default     = 1
}

# ------------------------------------------------------------------------------
# SES
# ------------------------------------------------------------------------------

variable "email_backend" {
  description = "Django email backend"
  type        = string
  default     = "django_ses.SESBackend"
}

variable "ctf_from_email" {
  description = "From address for CTF emails"
  type        = string
  default     = "ctf@example.com"
}

# Portal runtime capacity tunables (#930). Forwarded to the portal/ssm module,
# which validates them; per-instance terminal cap = portal_web_workers *
# terminal_max_sessions. Set explicitly in terraform.tfvars so event capacity
# policy is visible in one place rather than hidden in the image defaults.
variable "portal_web_workers" {
  description = "Gunicorn/Uvicorn worker processes per portal instance (PORTAL_WEB_WORKERS), sized to instance vCPUs."
  type        = number
  default     = 4
}

variable "terminal_max_sessions" {
  description = "Active terminal SSH sessions per worker process (TERMINAL_MAX_SESSIONS)."
  type        = number
  default     = 200
}

variable "terminal_max_sessions_per_user" {
  description = "Active terminal SSH sessions per user, per worker process (TERMINAL_MAX_SESSIONS_PER_USER)."
  type        = number
  default     = 10
}

variable "terminal_idle_timeout_seconds" {
  description = "Idle terminal session timeout in seconds (TERMINAL_IDLE_TIMEOUT_SECONDS)."
  type        = number
  default     = 1800
}

variable "terminal_max_session_seconds" {
  description = "Hard ceiling on a terminal session lifetime in seconds (TERMINAL_MAX_SESSION_SECONDS)."
  type        = number
  default     = 28800
}

variable "terminal_read_poll_seconds" {
  description = "Idle terminal read-loop poll interval in seconds (TERMINAL_READ_POLL_SECONDS)."
  type        = number
  default     = 30
}

variable "ses_domain" {
  description = "Domain for SES email sending (e.g., example.com)"
  type        = string
}

# ------------------------------------------------------------------------------
# Alerting
# ------------------------------------------------------------------------------

variable "alarm_email" {
  description = "Email address for CloudWatch alarm notifications"
  type        = string
}

# ------------------------------------------------------------------------------
# Bedrock Logging
# ------------------------------------------------------------------------------

variable "enable_bedrock_logging" {
  description = "Enable Bedrock model invocation logging to CloudWatch"
  type        = bool
  default     = true
}

# ------------------------------------------------------------------------------
# Long-lived connection lifecycle (#931)
# ------------------------------------------------------------------------------
# Explicit, ordered timing for the portal's long-lived WebSocket / RDP / SSH
# workload. Dev uses shorter drain windows for faster iteration; the ordering
# ws_ping(20s) < idle_timeout, and graceful(30s) < docker_stop < dereg <=
# termination_drain is preserved.

variable "ctf_content_bucket_arn" {
  description = "Optional private S3 bucket ARN holding digest-pinned native CTF content bundles. Empty disables the portal grant."
  type        = string
  default     = ""
}

variable "ctf_content_prefix" {
  description = "Contained key prefix under the CTF content bucket the portal may read."
  type        = string
  default     = "ctf/content-bundles/"
}

variable "ctf_content_max_bytes" {
  description = "Maximum accepted native CTF content bundle size."
  type        = number
  default     = 8388608

  validation {
    condition     = var.ctf_content_max_bytes > 0 && var.ctf_content_max_bytes <= 8388608
    error_message = "ctf_content_max_bytes must be between 1 and 8388608."
  }
}
