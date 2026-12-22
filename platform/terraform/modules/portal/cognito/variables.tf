variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "iam_name_prefix" {
  description = "Prefix for IAM role and instance profile names (defaults to name_prefix)"
  type        = string
  default     = null
}

variable "environment" {
  description = "Environment name (e.g., prod, dev) - used for logging"
  type        = string
}

variable "log_retention_days" {
  description = "CloudWatch log retention in days"
  type        = number
}

variable "aws_region" {
  description = "AWS region"
  type        = string
}

variable "cognito_domain_prefix" {
  description = "Domain prefix for Cognito hosted UI (must be globally unique)"
  type        = string
}

variable "callback_urls" {
  description = "OAuth callback URLs"
  type        = list(string)
}

variable "logout_urls" {
  description = "OAuth logout URLs"
  type        = list(string)
}

variable "allowed_email_domains" {
  description = "List of allowed email domains for signup (e.g., paloaltonetworks.com)"
  type        = list(string)
}

variable "allowed_emails" {
  description = "List of specific allowed emails (for external users)"
  type        = list(string)
}

variable "deletion_protection" {
  description = "Enable deletion protection on user pool"
  type        = bool
  default     = true
}

variable "access_token_validity_hours" {
  description = "Access token validity in hours"
  type        = number
  default     = 1
}

variable "id_token_validity_hours" {
  description = "ID token validity in hours"
  type        = number
  default     = 1
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}

variable "secrets_kms_key_arn" {
  description = "ARN of the KMS CMK used to encrypt Secrets Manager secrets owned by this module (CKV_AWS_149). Required input — no default."
  type        = string
}

# Client-secret rotation (#159)

variable "rotation_days" {
  description = "Automatic rotation interval in days for the Cognito client secret (2-365 so daily consumer refresh completes between rotations). Set to null to disable automatic rotation (immediate rotation remains available)."
  type        = number
  default     = 30

  validation {
    condition     = var.rotation_days == null || (var.rotation_days >= 2 && var.rotation_days <= 365 && floor(var.rotation_days) == var.rotation_days)
    error_message = "rotation_days must be a whole number between 2 and 365, or null to disable automatic rotation."
  }
}

variable "permissions_boundary_arn" {
  description = "Permissions boundary ARN required on CI-created shifter-* roles"
  type        = string
}

variable "lambda_code_signing" {
  description = "The signing output of the portal root's lambda-code-signing module (#2313)."
  type = object({
    bucket                  = string
    kms_key_arn             = string
    signing_profile_name    = string
    code_signing_config_arn = string
  })
}
