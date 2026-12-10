output "function_arn" {
  description = "ARN of the rotation function."
  value       = aws_lambda_function.rotation.arn
}

output "function_name" {
  description = "Name of the rotation function, for the caller's aws_lambda_permission."
  value       = aws_lambda_function.rotation.function_name
}
