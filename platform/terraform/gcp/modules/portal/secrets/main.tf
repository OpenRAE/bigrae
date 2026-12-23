data "google_project" "current" {
  project_id = var.project_id
}

locals {
  rotatable_secret_keys = toset([
    "app",
    "field-encryption",
    "guacamole-json-auth",
    "guacamole-db",
  ])

  default_secret_rotation_days = {
    "app"                 = 30
    "field-encryption"    = 90
    "guacamole-json-auth" = 30
    "guacamole-db"        = 30
    "db"                  = null
    "db-provisioner"      = null
    "db-migration"        = null
    "redis"               = null
    "dc-domain-password"  = null
    "email"               = null
  }

  effective_secret_rotation_days = {
    for key in keys(var.runtime_secrets) :
    key => lookup(
      var.secret_rotation_days,
      key,
      lookup(local.default_secret_rotation_days, key, null)
    )
  }

  scheduled_secret_keys = toset([
    for key, days in local.effective_secret_rotation_days :
    key if days != null && contains(local.rotatable_secret_keys, key)
  ])
}

# Dedicated CMEK-encrypted Pub/Sub topic for Secret Manager rotation schedules (#3066).
# Always provisioned so secrets deployed with "never" can be enabled later from
# the portal UI without needing a Terraform re-apply (core-F8, security-F5).
resource "google_pubsub_topic" "secret_rotation" {
  name         = "${var.name_prefix}-secret-rotation"
  project      = var.project_id
  labels       = var.common_labels
  kms_key_name = var.rotation_topic_kms_key_name != "" ? var.rotation_topic_kms_key_name : null
}

# Exact-resource publisher grant for the Secret Manager service agent only.
resource "google_pubsub_topic_iam_member" "secret_rotation_publisher" {
  project = var.project_id
  topic   = google_pubsub_topic.secret_rotation.name
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-secretmanager.iam.gserviceaccount.com"
}

# Authenticated pull subscription consumed by the platform worker reconciler (#3066).
resource "google_pubsub_subscription" "secret_rotation" {
  name                       = "${var.name_prefix}-secret-rotation-worker"
  project                    = var.project_id
  topic                      = google_pubsub_topic.secret_rotation.id
  labels                     = var.common_labels
  ack_deadline_seconds       = 60
  message_retention_duration = "604800s"

  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }
}

resource "random_password" "django_secret_key" {
  length  = 64
  special = true
}

resource "random_id" "field_encryption_key" {
  byte_length = 32
}

resource "random_id" "guacamole_json_auth_secret" {
  byte_length = 32
}

# Prebaked Windows DC domain Administrator password, applied to the DC per
# range by the provisioner's set_admin_password step. Constrained to a
# PowerShell/AD-safe alphabet: the password is interpolated into a
# double-quoted ConvertTo-SecureString literal, so `"`, `$`, backtick, and `\`
# are excluded to avoid breaking the script, while the min_* floors guarantee
# AD default complexity (upper + lower + digit + symbol).
resource "random_password" "dc_domain_password" {
  length           = 24
  min_upper        = 2
  min_lower        = 2
  min_numeric      = 2
  min_special      = 2
  override_special = "!@#%^*_-=+"
}

resource "google_secret_manager_secret" "runtime" {
  for_each = var.runtime_secrets

  project   = var.project_id
  secret_id = "${var.name_prefix}-${each.key}"
  labels    = var.common_labels

  replication {
    auto {}
  }

  # Always attach the notification topic on rotatable secrets so enabling a
  # schedule later in the portal UI works even if deployed as "never".
  dynamic "topics" {
    for_each = contains(local.rotatable_secret_keys, each.key) ? [1] : []
    content {
      name = google_pubsub_topic.secret_rotation.id
    }
  }

  dynamic "rotation" {
    for_each = contains(local.scheduled_secret_keys, each.key) ? [local.effective_secret_rotation_days[each.key]] : []
    content {
      rotation_period = "${rotation.value * 86400}s"
      next_rotation_time = (
        var.rotation_next_time != ""
        ? var.rotation_next_time
        : timeadd(plantimestamp(), "${rotation.value * 24}h")
      )
    }
  }

  # Terraform establishes the initial deploy-time schedule; the portal owns
  # subsequent interval overrides and next_rotation_time advancement (core-F4).
  lifecycle {
    ignore_changes = [rotation]
  }

  depends_on = [google_pubsub_topic_iam_member.secret_rotation_publisher]
}

resource "google_secret_manager_secret_version" "runtime_seeded" {
  for_each = {
    app = jsonencode({
      django_secret_key    = random_password.django_secret_key.result
      field_encryption_key = random_id.field_encryption_key.b64_url
    })
    "field-encryption" = jsonencode({
      field_encryption_key           = random_id.field_encryption_key.b64_url
      field_encryption_key_fallbacks = []
    })
    db = jsonencode({
      host     = var.cloud_sql_private_ip
      port     = 5432
      dbname   = var.cloud_sql_platform_database_name
      username = var.cloud_sql_runtime_user_name
      password = var.cloud_sql_runtime_db_password
    })
    "db-provisioner" = jsonencode({
      host     = var.cloud_sql_private_ip
      port     = 5432
      dbname   = var.cloud_sql_platform_database_name
      username = var.cloud_sql_provisioner_user_name
      password = var.cloud_sql_provisioner_db_password
    })
    "db-migration" = jsonencode({
      host     = var.cloud_sql_private_ip
      port     = 5432
      dbname   = var.cloud_sql_platform_database_name
      username = var.cloud_sql_migration_user_name
      password = var.cloud_sql_migration_db_password
    })
    "guacamole-db" = jsonencode({
      host     = var.cloud_sql_private_ip
      port     = 5432
      dbname   = var.cloud_sql_guacamole_database_name
      username = var.cloud_sql_guacamole_user_name
      password = var.cloud_sql_guacamole_db_password
    })
    "guacamole-json-auth" = random_id.guacamole_json_auth_secret.hex
    "dc-domain-password"  = random_password.dc_domain_password.result
    redis = jsonencode({
      password       = var.redis_auth_string
      server_ca_cert = var.redis_server_ca_cert
    })
  }

  secret      = google_secret_manager_secret.runtime[each.key].id
  secret_data = each.value
}
