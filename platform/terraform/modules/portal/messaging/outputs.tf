output "sns_topic_arn" {
  description = "ARN of the SNS topic for range events"
  value       = aws_sns_topic.range_events.arn
}

output "sqs_queue_urls" {
  description = "Map of consumer name to SQS queue URL"
  value       = { for k, v in aws_sqs_queue.tasks : k => v.url }
}
