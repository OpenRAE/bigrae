output "runtime_secret_ids" {
  description = "Secret Manager secret resource IDs for runtime secret bundles."
  value = {
    for name, secret in google_secret_manager_secret.runtime :
    name => secret.id
  }
}

output "secret_rotation_topic_id" {
  description = "Pub/Sub topic ID receiving Secret Manager SECRET_ROTATE notifications."
  value       = google_pubsub_topic.secret_rotation.id
}

output "secret_rotation_subscription_id" {
  description = "Pub/Sub subscription ID consumed by the platform rotation worker."
  value       = google_pubsub_subscription.secret_rotation.id
}

output "secret_rotation_days" {
  description = "Effective deploy-time rotation intervals in days (null means 'never') for each runtime secret."
  value       = local.effective_secret_rotation_days
}
