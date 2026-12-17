variable "name" {
  description = "Function name prefix, for example the cluster or portal name prefix."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{0,40}$", var.name))
    error_message = "name must be 1-41 lowercase letters, digits, or hyphens."
  }
}

variable "iam_name_prefix" {
  description = "IAM role name prefix."
  type        = string
}

variable "aws_region" {
  description = "AWS region of the secrets."
  type        = string
}

variable "permissions_boundary_arn" {
  description = "Permissions boundary that the deploy role requires on every role it creates."
  type        = string
}

variable "lambda_code_signing" {
  description = "The signing output of the root's lambda-code-signing module (#2313)."
  type = object({
    bucket                  = string
    kms_key_arn             = string
    signing_profile_name    = string
    code_signing_config_arn = string
  })
}

variable "secrets" {
  description = "Secrets the function may rotate, keyed by a static name. Each strategy is django-staged, hex, or password."
  type = map(object({
    arn      = string
    strategy = string
  }))

  validation {
    condition     = alltrue([for secret in values(var.secrets) : contains(["django-staged", "hex", "password"], secret.strategy)])
    error_message = "Each strategy must be django-staged, hex, or password."
  }
}

variable "kms_key_arns" {
  description = "Customer managed keys that encrypt the secrets."
  type        = list(string)
}

variable "cloudwatch_logs_kms_key_arn" {
  description = "Customer managed key for the function log group."
  type        = string
}

variable "log_group_name" {
  description = "Log group name. Null selects /aws/lambda/<name>-secret-rotation. Set it when the log key policy limits the group names."
  type        = string
  default     = null
}

variable "tags" {
  description = "Tags for every resource."
  type        = map(string)
  default     = {}
}
