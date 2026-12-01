# Redis module outputs

output "redis_endpoint" {
  description = "Redis primary endpoint address"
  value       = aws_elasticache_replication_group.ha.primary_endpoint_address
}

output "redis_port" {
  description = "Redis port"
  value       = aws_elasticache_replication_group.ha.port
}

output "security_group_id" {
  description = "ID of the Redis security group"
  value       = aws_security_group.this.id
}

output "redis_secret_arn" {
  description = "ARN of the Secrets Manager secret holding the Redis AUTH token (#938)."
  value       = aws_secretsmanager_secret.redis_auth.arn
}
