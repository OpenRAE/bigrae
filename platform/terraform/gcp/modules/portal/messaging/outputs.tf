output "messaging_kms_key_id" {
  description = "Customer-managed Cloud KMS crypto key ID encrypting platform Pub/Sub topics."
  value       = google_kms_crypto_key.messaging.id
}

output "platform_events_topic_id" {
  description = "Shared Pub/Sub topic for platform lifecycle events."
  value       = google_pubsub_topic.platform_events.id
}

output "platform_event_subscriptions" {
  description = "Pub/Sub subscriptions keyed by worker role."
  value = {
    for name, subscription in google_pubsub_subscription.platform_events :
    name => subscription.id
  }
}
