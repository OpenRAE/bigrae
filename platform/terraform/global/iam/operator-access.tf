# ------------------------------------------------------------------------------
# Deploy role callers: named operators (ADR-073)
# ------------------------------------------------------------------------------
# Named operators assume the deploy role, like GCP impersonation principals
# (ADR-070). An IAM user needs MFA and a source identity equal to its user name.
# An IAM role, for example a federated workforce role, is trusted by exact ARN;
# its identity provider enforces MFA. Operators bring their own credentials;
# this root creates no human user.
# ------------------------------------------------------------------------------

variable "operator_principal_arns" {
  description = "Exact IAM user or role ARNs that may assume the deploy role. IAM users must sign in with MFA."
  type        = list(string)

  validation {
    condition     = length(var.operator_principal_arns) > 0
    error_message = "operator_principal_arns must name at least one principal, or no one can assume the deploy role."
  }

  validation {
    condition = alltrue([
      for arn in var.operator_principal_arns :
      can(regex("^arn:aws:iam::[0-9]{12}:(user|role)/([A-Za-z0-9+=,.@_-]+/)*[A-Za-z0-9+=,.@_-]+$", arn))
    ])
    error_message = "operator_principal_arns must contain exact IAM user or role ARNs without wildcards."
  }
}

locals {
  operator_users = [for arn in var.operator_principal_arns : arn if can(regex(":user/", arn))]
  operator_roles = [for arn in var.operator_principal_arns : arn if can(regex(":role/", arn))]

  operator_user_trust = length(local.operator_users) == 0 ? [] : [{
    Sid       = "NamedOperatorUsersWithMfa"
    Effect    = "Allow"
    Principal = { AWS = local.operator_users }
    Action    = ["sts:AssumeRole", "sts:SetSourceIdentity"]
    Condition = {
      Bool         = { "aws:MultiFactorAuthPresent" = "true" }
      StringEquals = { "sts:SourceIdentity" = "$${aws:username}" }
    }
  }]

  operator_role_trust = length(local.operator_roles) == 0 ? [] : [{
    Sid       = "NamedOperatorRoles"
    Effect    = "Allow"
    Principal = { AWS = local.operator_roles }
    Action    = ["sts:AssumeRole", "sts:SetSourceIdentity"]
  }]

  deploy_trust_statements = concat(local.operator_user_trust, local.operator_role_trust)
}

# Session Manager port forwarding to the private EKS API endpoint, following
# the AWS Session Manager sample policies. The deploy role may start sessions
# only on the instance that the EKS environment tags as this environment's
# operator access node, with the AWS port-forwarding document. It may open, end
# or resume only its own sessions.
resource "aws_iam_role_policy" "operator_access_tunnel" {
  name = "operator-access-tunnel"
  role = aws_iam_role.deploy.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "StartTunnelOnAccessNode"
        Effect   = "Allow"
        Action   = "ssm:StartSession"
        Resource = "arn:aws:ec2:${var.aws_region}:${data.aws_caller_identity.current.account_id}:instance/*"
        Condition = {
          StringEquals = { "ssm:resourceTag/shifter:operator-access" = var.environment }
        }
      },
      {
        Sid      = "PortForwardDocumentOnly"
        Effect   = "Allow"
        Action   = "ssm:StartSession"
        Resource = "arn:aws:ssm:${var.aws_region}::document/AWS-StartPortForwardingSessionToRemoteHost"
      },
      {
        Sid      = "OwnSessionsOnly"
        Effect   = "Allow"
        Action   = ["ssm:TerminateSession", "ssm:ResumeSession", "ssmmessages:OpenDataChannel"]
        Resource = "arn:aws:ssm:*:*:session/$${aws:userid}-*"
      },
    ]
  })
}

# Account-wide IAM outbound web identity federation (#2313). AWS principals use
# STS GetWebIdentityToken to obtain signed JWTs. The portal trusts only this
# account's issuer for service principal proof.
resource "aws_iam_outbound_web_identity_federation" "account" {}

output "service_token_issuer" {
  description = "Account issuer URL for STS outbound web identity tokens (AWS_SERVICE_TOKEN_ISSUER)."
  value       = aws_iam_outbound_web_identity_federation.account.issuer_identifier
}
