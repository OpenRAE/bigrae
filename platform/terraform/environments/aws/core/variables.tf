variable "environment" {
  description = "Deployment name. It prefixes every resource name."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,18}[a-z0-9]$", var.environment))
    error_message = "environment must be 3-20 lowercase letters, digits, or hyphens, and start with a letter."
  }
}

variable "aws_region" {
  description = "AWS region of the deployment."
  type        = string
}

variable "budget_alert_email" {
  description = "Email address for AWS Budget S3 cost alerts. Empty disables the notification."
  type        = string
  default     = ""

  validation {
    condition     = var.budget_alert_email == "" || can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.budget_alert_email))
    error_message = "budget_alert_email must be empty or a valid email address."
  }
}
