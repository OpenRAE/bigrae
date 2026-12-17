# Log Aggregation Module Outputs

output "logs_bucket_name" {
  description = "Name of the S3 bucket for logs"
  value       = var.enable_log_aggregation ? aws_s3_bucket.logs[0].id : ""
}

output "alb_logs_bucket_name" {
  description = "Name of the S3 bucket for ALB access logs"
  value       = var.enable_alb_access_logs ? aws_s3_bucket.alb_access_logs[0].id : ""
}
