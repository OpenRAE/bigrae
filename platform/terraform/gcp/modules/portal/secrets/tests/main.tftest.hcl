mock_provider "google" {
  mock_data "google_project" {
    defaults = {
      number = "123456789012"
    }
  }
}

mock_provider "random" {}

variables {
  project_id                        = "shifter-test"
  name_prefix                       = "shifter-test"
  common_labels                     = { env = "test" }
  rotation_topic_kms_key_name       = "projects/shifter-test/locations/global/keyRings/ring/cryptoKeys/key"
  rotation_next_time                = "2027-01-01T00:00:00Z"
  cloud_sql_private_ip              = "10.0.0.10"
  cloud_sql_platform_database_name  = "shifter"
  cloud_sql_runtime_user_name       = "portal_runtime"
  cloud_sql_runtime_db_password     = "synthetic-runtime-password"
  cloud_sql_provisioner_user_name   = "provisioner_runtime"
  cloud_sql_provisioner_db_password = "synthetic-provisioner-password"
  cloud_sql_migration_user_name     = "platform_owner"
  cloud_sql_migration_db_password   = "synthetic-migration-password"
  cloud_sql_guacamole_database_name = "guacamole"
  cloud_sql_guacamole_user_name     = "guacamole_admin"
  cloud_sql_guacamole_db_password   = "synthetic-guac-password"
  redis_auth_string                 = "synthetic-redis-auth"
  redis_server_ca_cert              = "synthetic-ca-cert"
  runtime_secrets = {
    "app"                 = "app"
    "field-encryption"    = "field-encryption"
    "db"                  = "db"
    "db-provisioner"      = "db-provisioner"
    "db-migration"        = "db-migration"
    "guacamole-db"        = "guacamole-db"
    "guacamole-json-auth" = "guacamole-json-auth"
    "redis"               = "redis"
    "dc-domain-password"  = "dc-domain-password"
  }
}

run "defaults_match_approved_policy" {
  command = plan

  assert {
    condition     = google_pubsub_topic.secret_rotation.name == "shifter-test-secret-rotation"
    error_message = "Expected one dedicated Pub/Sub topic for secret rotation notifications."
  }

  assert {
    condition     = google_pubsub_subscription.secret_rotation.name == "shifter-test-secret-rotation-worker"
    error_message = "Expected one pull subscription for the platform rotation worker."
  }

  assert {
    condition     = google_pubsub_topic_iam_member.secret_rotation_publisher.role == "roles/pubsub.publisher"
    error_message = "Secret Manager service agent must receive roles/pubsub.publisher on the rotation topic only."
  }

  assert {
    condition     = google_pubsub_topic_iam_member.secret_rotation_publisher.member == "serviceAccount:service-123456789012@gcp-sa-secretmanager.iam.gserviceaccount.com"
    error_message = "Publisher IAM grant must target the Secret Manager service agent."
  }

  assert {
    condition     = google_secret_manager_secret.runtime["app"].rotation[0].rotation_period == "2592000s"
    error_message = "app secret must default to 30 days (2592000s)."
  }

  assert {
    condition     = google_secret_manager_secret.runtime["field-encryption"].rotation[0].rotation_period == "7776000s"
    error_message = "field-encryption secret must default to 90 days (7776000s)."
  }

  assert {
    condition     = google_secret_manager_secret.runtime["guacamole-json-auth"].rotation[0].rotation_period == "2592000s"
    error_message = "guacamole-json-auth secret must default to 30 days (2592000s)."
  }

  assert {
    condition     = google_secret_manager_secret.runtime["guacamole-db"].rotation[0].rotation_period == "2592000s"
    error_message = "guacamole-db secret must default to 30 days (2592000s)."
  }

  assert {
    condition     = length(google_secret_manager_secret.runtime["redis"].rotation) == 0
    error_message = "redis secret must default to never (no rotation block)."
  }

  assert {
    condition     = length(google_secret_manager_secret.runtime["db"].rotation) == 0
    error_message = "db secret must default to never under mandatory Cloud SQL IAM auth."
  }

  assert {
    condition     = length(google_secret_manager_secret.runtime["dc-domain-password"].rotation) == 0
    error_message = "dc-domain-password must default to never for live domain controllers."
  }
}

run "all_never_preserves_topic_and_subscription_for_runtime_enablement" {
  command = plan

  variables {
    secret_rotation_days = {
      "app"                 = null
      "field-encryption"    = null
      "guacamole-json-auth" = null
      "guacamole-db"        = null
    }
  }

  assert {
    condition     = length(google_secret_manager_secret.runtime["app"].rotation) == 0
    error_message = "app secret must omit rotation block when set to null ('never')."
  }

  assert {
    condition     = length(google_secret_manager_secret.runtime["app"].topics) == 1
    error_message = "app secret must retain its Pub/Sub topic attachment when deployed as never so the portal can enable rotation later."
  }

  assert {
    condition     = length(google_secret_manager_secret.runtime["field-encryption"].topics) == 1
    error_message = "field-encryption secret must retain its Pub/Sub topic attachment when deployed as never."
  }
}

run "custom_interval_override" {
  command = plan

  variables {
    secret_rotation_days = {
      "app"              = 14
      "field-encryption" = 60
    }
  }

  assert {
    condition     = google_secret_manager_secret.runtime["app"].rotation[0].rotation_period == "1209600s"
    error_message = "app secret should use 14 days (1209600s) when overridden."
  }

  assert {
    condition     = google_secret_manager_secret.runtime["field-encryption"].rotation[0].rotation_period == "5184000s"
    error_message = "field-encryption secret should use 60 days (5184000s) independently of app."
  }
}

run "rejects_out_of_range_interval" {
  command = plan

  variables {
    secret_rotation_days = {
      "app" = 400
    }
  }

  expect_failures = [var.secret_rotation_days]
}
