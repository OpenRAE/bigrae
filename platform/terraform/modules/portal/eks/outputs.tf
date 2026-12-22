output "cluster_name" {
  description = "EKS cluster name."
  value       = aws_eks_cluster.this.name
}

output "cluster_endpoint" {
  description = "Private EKS API endpoint."
  value       = aws_eks_cluster.this.endpoint
}

output "cluster_ca_certificate" {
  description = "Base64-encoded cluster CA data used to create short-lived kubeconfigs."
  value       = aws_eks_cluster.this.certificate_authority[0].data
  sensitive   = true
}

output "workload_role_arns" {
  description = "IAM role ARN keyed by process-specific workload identity, including the dedicated cluster-autoscaler role."
  value = merge(
    { for name, role in aws_iam_role.workload : name => role.arn },
    { "cluster-autoscaler" = aws_iam_role.cluster_autoscaler.arn },
  )
}

output "workload_role_names" {
  description = "IAM role name keyed by process-specific workload identity (for downstream policy attachment)."
  value       = { for name, role in aws_iam_role.workload : name => role.name }
}

output "workload_role_ids" {
  description = "IAM role id keyed by process-specific workload identity (for downstream inline-policy attachment)."
  value       = { for name, role in aws_iam_role.workload : name => role.id }
}

output "workload_identity_subjects" {
  description = "Exact Kubernetes subjects keyed by process."
  value = {
    for name, identity in var.workload_identities :
    name => "system:serviceaccount:${identity.namespace}:${identity.service_account}"
  }
}

output "vpc_id" {
  description = "EKS-owned VPC ID."
  value       = aws_vpc.this.id
}

output "portal_vpc_cidr" {
  description = "CIDR of the peered portal VPC that hosts the shared RDS/Redis data plane (ADR-044-R6)."
  value       = data.aws_vpc.portal.cidr_block
}

output "portal_db_address" {
  description = "Endpoint address of the shared portal RDS instance (guacamole PostgreSQL host)."
  value       = data.aws_db_instance.portal.address
}

output "portal_db_instance_id" {
  description = "DBInstanceIdentifier of the shared portal RDS instance."
  value       = data.aws_db_instance.portal.db_instance_identifier
}

output "portal_db_port" {
  description = "Endpoint port of the shared portal RDS instance."
  value       = data.aws_db_instance.portal.port
}

output "private_subnet_ids" {
  description = "Private node and pod subnet IDs."
  value       = [for subnet in aws_subnet.private : subnet.id]
}

output "service_ipv4_cidr" {
  description = "Cluster service (ClusterIP) CIDR. In-cluster clients reach the Kubernetes API at the kubernetes.default ClusterIP in this range, so it is the launcher's real API-egress target and the range the broad provider-API egress must exclude (#1826)."
  value       = aws_eks_cluster.this.kubernetes_network_config[0].service_ipv4_cidr
}

output "secret_arns" {
  description = "Canonical secret ARNs keyed by logical name."
  value       = local.secret_arns
}

output "platform_secret_rotation_lambda_arn" {
  description = "ARN of the platform secret rotation Lambda function (Django and Guacamole JSON-auth)."
  value       = module.platform_secret_rotation.function_arn
}

output "cognito_rotation_lambda_arn" {
  description = "ARN of the Cognito client-secret rotation Lambda function (#3032)."
  value       = nonsensitive(data.aws_ssm_parameter.portal_cognito_rotation_lambda_arn.value)
}

output "dc_domain_password_secret_arn" {
  description = "ARN of the DC domain Administrator password secret (#3032)."
  value       = nonsensitive(data.aws_ssm_parameter.portal_dc_domain_password_secret_arn.value)
}

output "dc_domain_password_rotation_lambda_arn" {
  description = "ARN of the DC domain password rotation Lambda function (#3032)."
  value       = nonsensitive(data.aws_ssm_parameter.portal_dc_domain_password_rotation_lambda_arn.value)
}

output "ingress_certificate_arn" {
  description = "Regional ACM certificate ARN for ingress."
  value       = aws_acm_certificate.ingress.arn
}

output "ingress_certificate_validation_records" {
  description = "DNS records that must be published to validate the ingress certificate."
  value = [
    for option in aws_acm_certificate.ingress.domain_validation_options : {
      name  = option.resource_record_name
      type  = option.resource_record_type
      value = option.resource_record_value
    }
  ]
}

output "ingress_waf_acl_arn" {
  description = "Regional WAF ACL ARN for the ingress load balancer."
  value       = aws_wafv2_web_acl.ingress.arn
}

output "runtime_plugin_node_group_asg" {
  description = "Auto Scaling group of the runtime-plugin pool; the trusted labeler labels only its nodes. Empty when the pool is disabled."
  value       = var.enable_runtime_plugins ? aws_eks_node_group.runtime_plugins[0].resources[0].autoscaling_groups[0].name : ""
}

output "openfga_datastore_secret_arns" {
  description = "OpenFGA datastore login secrets by duty (runtime, admin, migrator)."
  value       = local.openfga_secret_arns
}

output "openfga_rotation_scheduled" {
  description = "Whether the database login rotation schedules exist (OpenFGA and Guacamole)."
  value = alltrue([
    for rotations in [
      aws_secretsmanager_secret_rotation.openfga_runtime,
      aws_secretsmanager_secret_rotation.openfga_admin,
      aws_secretsmanager_secret_rotation.openfga_migrator,
      aws_secretsmanager_secret_rotation.guacamole_db,
    ] : length(rotations) == 1
  ])
}

output "operator_access_instance_id" {
  description = "Session Manager target that relays operator traffic to the private EKS API."
  value       = aws_instance.operator_access.id
}

output "service_token_issuer" {
  description = "Account issuer URL for STS outbound web identity tokens (AWS_SERVICE_TOKEN_ISSUER)."
  value       = data.aws_iam_outbound_web_identity_federation.account.issuer_identifier
}

output "channel_runtime_env" {
  description = "Django Channels posture for the EKS runtime env, read from the portal stack's SSM parameters (ADR-018, ADR-072). Non-secret: the Redis AUTH token flows only as the REDIS_SECRET_ID reference."
  value       = local.channel_runtime_env
}


output "primary_group_egress" {
  description = "Primary group and scoped rules that the deployer verifies before removing the EKS default."
  value       = terraform_data.primary_group_egress.output
}
