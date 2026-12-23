variable "project_id" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "common_labels" {
  type = map(string)
}

variable "runtime_secrets" {
  type = map(string)
}

variable "cloud_sql_private_ip" {
  type = string
}

variable "cloud_sql_platform_database_name" {
  type = string
}

variable "cloud_sql_runtime_user_name" {
  type = string
}

variable "cloud_sql_runtime_db_password" {
  type      = string
  sensitive = true
}

variable "cloud_sql_provisioner_user_name" {
  type = string
}

variable "cloud_sql_provisioner_db_password" {
  type      = string
  sensitive = true
}

variable "cloud_sql_migration_user_name" {
  type = string
}

variable "cloud_sql_migration_db_password" {
  type      = string
  sensitive = true
}

variable "cloud_sql_guacamole_database_name" {
  type = string
}

variable "cloud_sql_guacamole_user_name" {
  type = string
}

variable "cloud_sql_guacamole_db_password" {
  type      = string
  sensitive = true
}

variable "redis_auth_string" {
  type      = string
  sensitive = true
}

variable "redis_server_ca_cert" {
  type = string
}

variable "secret_rotation_days" {
  description = "Optional per-secret rotation interval overrides in whole days (1..365), or null to disable automatic rotation ('never')."
  type        = map(number)
  default     = {}

  validation {
    condition = alltrue([
      for key, days in var.secret_rotation_days :
      days == null || (days >= 1 && days <= 365 && floor(days) == days)
    ])
    error_message = "secret_rotation_days values must be null ('never') or whole numbers between 1 and 365."
  }
}

variable "rotation_topic_kms_key_name" {
  description = "Optional Cloud KMS crypto key ID used to encrypt the Secret Manager rotation notification topic."
  type        = string
  default     = ""
}

variable "rotation_next_time" {
  description = "Optional RFC3339 UTC timestamp for the initial next_rotation_time on scheduled secrets (at least 5 minutes in the future)."
  type        = string
  default     = ""
}
