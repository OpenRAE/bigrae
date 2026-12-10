variable "aws_region" {
  description = "AWS region of the deployment."
  type        = string
}

variable "environment" {
  description = "Deployment name. It prefixes every resource name."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,18}[a-z0-9]$", var.environment))
    error_message = "environment must be 3-20 lowercase letters, digits, or hyphens, and start with a letter."
  }
}

data "aws_caller_identity" "current" {}

# S3 actions the deploy role needs to manage the buckets that Terraform owns
# (bucket, versioning, encryption, lifecycle, public access block, policy,
# CORS, notification, logging, tags) and the objects in them. Read and list
# actions use a wildcard because they cannot change data or access. Write
# actions are explicit, so ACL, replication, object lock, retention bypass,
# website, and access point changes are not granted (AWS-0345).
locals {
  terraform_s3_bucket_actions = [
    "s3:Get*",
    "s3:List*",
    "s3:CreateBucket",
    "s3:DeleteBucket",
    "s3:PutBucketPolicy",
    "s3:DeleteBucketPolicy",
    "s3:PutBucketVersioning",
    "s3:PutEncryptionConfiguration",
    "s3:PutLifecycleConfiguration",
    "s3:PutBucketPublicAccessBlock",
    "s3:PutBucketCORS",
    "s3:PutBucketNotification",
    "s3:PutBucketLogging",
    "s3:PutBucketOwnershipControls",
    "s3:PutBucketTagging",
    "s3:PutObject",
    "s3:DeleteObject",
    "s3:DeleteObjectVersion",
    "s3:AbortMultipartUpload",
  ]
}

# ------------------------------------------------------------------------------
# Deploy role
# ------------------------------------------------------------------------------
# The deploy, update, and destroy commands run as this role. Only the named
# operator principals in operator-access.tf can assume it (ADR-073). The
# repository holds no GitHub trust for an AWS deployment.
resource "aws_iam_role" "deploy" {
  name = "shifter-${var.environment}-deploy"

  max_session_duration = 21600

  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = local.deploy_trust_statements
  })

  tags = {
    Name        = "shifter-${var.environment}-deploy"
    Project     = "shifter"
    Environment = var.environment
  }
}

# ------------------------------------------------------------------------------

# Permissions boundary applied to every CI-created shifter-* role (#253).
# Standalone policy referenced by the security policy's iam:CreateRole condition;
# intentionally NOT attached to the deploy role.
resource "aws_iam_policy" "ci_role_permissions_boundary" {
  # This is a permissions BOUNDARY, not a principal grant. A boundary caps the MAX permissions of
  # the CI-created service roles it bounds; effective perms are the intersection of each role's own
  # identity policy AND this boundary. The Allow*/* sets the ceiling to "anything", which the
  # DenyIamEscalation below carves IAM out of, yielding "all except IAM escalation". Without the
  # Allow* the boundary permits nothing and cripples every bounded role (e.g. firehose:PutRecord on
  # the log-shipping role). The wildcard-policy checks below assume a grant policy and do not apply
  # to boundary semantics. Risk accepted, see #44.
  # checkov:skip=CKV_AWS_286:Boundary ceiling, not a principal grant; iam:* is denied so no escalation.
  # checkov:skip=CKV_AWS_287:Boundary, not a grant; it only caps effective perms, never exposes creds.
  # checkov:skip=CKV_AWS_288:Boundary, not a grant - no data-exfil risk; it only caps, never grants.
  # checkov:skip=CKV_AWS_62:Boundary ceiling, not an administrative grant to any principal.
  # checkov:skip=CKV_AWS_63:Action="*" is required for a boundary to permit non-IAM service actions.
  # checkov:skip=CKV2_AWS_40:DenyIamEscalation removes IAM; the boundary does not allow full IAM.
  name = "shifter-${var.environment}-ci-role-boundary"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # A permissions boundary must explicitly ALLOW an action for a bounded role to use it
        # (effective = identity policy ∩ boundary). This Allow* sets the ceiling to "anything",
        # which the DenyIamEscalation below then carves IAM back out of, yielding the intended
        # "all except IAM escalation" cap. It grants nothing on its own.
        Sid      = "AllowAllExceptDenied"
        Effect   = "Allow"
        Action   = "*"
        Resource = "*"
      },
      {
        # Deny every IAM action (the anti-escalation cap, #253) EXCEPT a scoped
        # iam:PassRole to the AWS services the platform legitimately hands roles
        # to at runtime. Without this carve-out a bounded, CI-created runtime role
        # (e.g. the portal EC2 role) cannot pass the provisioner's ECS execution
        # role on ecs:RunTask, so no range can launch (issue #1452). The condition
        # only relaxes the deny for iam:PassRole calls whose iam:PassedToService is
        # one of these services; every other iam:* call (CreateRole, AttachPolicy,
        # PutRolePolicy, PassRole to any other service, and — because those calls
        # do not populate iam:PassedToService, so StringNotEquals matches on the
        # absent key — all non-PassRole IAM mutation) stays denied. The service
        # list mirrors the deploy role's own IAMPassRole grant above.
        Sid    = "DenyIamEscalation"
        Effect = "Deny"
        Action = "iam:*"
        # Carve the exact runtime-managed role/profile namespaces OUT of this
        # blanket IAM deny so the provisioner can create them at range provision
        # time. Each CreateRole grant requires THIS boundary and neither runtime
        # path can strip it. The explicit tamper denies below keep that cap in
        # place as defense-in-depth. These are namespace exceptions to a deny,
        # not grants; the provisioner identity policy remains the allow boundary.
        NotResource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-${var.environment}-*-vpn-gateway",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:instance-profile/shifter-${var.environment}-*-vpn-gateway"
        ]
        Condition = {
          StringNotEquals = {
            "iam:PassedToService" = [
              "ec2.amazonaws.com",
              "ecs-tasks.amazonaws.com",
              "lambda.amazonaws.com",
              "monitoring.rds.amazonaws.com",
              "vpc-flow-logs.amazonaws.com",
              "firehose.amazonaws.com",
              "logs.amazonaws.com",
              "bedrock.amazonaws.com",
              "scheduler.amazonaws.com"
            ]
          }
        }
      },
      {
        # The VPN role and instance-profile namespaces are excluded from the
        # blanket IAM deny only so the provisioner can manage request-owned
        # gateways. Keep the role's mandatory boundary immutable after create.
        Sid    = "DenyVpnGatewayBoundaryTamper"
        Effect = "Deny"
        Action = [
          "iam:PutRolePermissionsBoundary",
          "iam:DeleteRolePermissionsBoundary"
        ]
        Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-${var.environment}-*-vpn-gateway"
      }
    ]
  })
}

# Compute: EC2, Auto Scaling, Lambda, ECS
# checkov:skip=CKV_AWS_355:CI/CD requires broad compute permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_290:CI/CD requires broad compute permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_289:CI/CD requires broad compute permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_287:CI/CD requires broad compute permissions for infrastructure management. Risk accepted, see #44
# NOTE: Not best practice. Project in rapid development - velocity impact of permissions errors
# and size of inline policies outweigh need for pure least privilege. Risk accepted.
resource "aws_iam_policy" "compute" {
  # checkov:skip=CKV_AWS_287:CI/CD requires broad compute permissions for infrastructure management. Risk accepted, see #44
  name = "shifter-${var.environment}-compute"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      # TODO: Scope down EC2 permissions - see GitHub issue for audit
      {
        Sid      = "EC2"
        Effect   = "Allow"
        Action   = ["ec2:*"]
        Resource = "*"
      },
      {
        Sid    = "SSMSessionManagerForPackerBuilds"
        Effect = "Allow"
        Action = [
          "ssm:StartSession",
          "ssm:TerminateSession",
          "ssm:ResumeSession"
        ]
        Resource = [
          "arn:aws:ec2:${var.aws_region}:${data.aws_caller_identity.current.account_id}:instance/*",
          "arn:aws:ssm:${var.aws_region}::document/AWS-StartSSHSession",
          "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:session/*"
        ]
      },
      {
        Sid    = "AutoScaling"
        Effect = "Allow"
        Action = [
          "autoscaling:CreateAutoScalingGroup",
          "autoscaling:DeleteAutoScalingGroup",
          "autoscaling:DescribeAutoScalingGroups",
          "autoscaling:UpdateAutoScalingGroup",
          "autoscaling:CreateLaunchConfiguration",
          "autoscaling:DeleteLaunchConfiguration",
          "autoscaling:DescribeLaunchConfigurations",
          "autoscaling:CreateOrUpdateTags",
          "autoscaling:DeleteTags",
          "autoscaling:DescribeTags",
          "autoscaling:PutScalingPolicy",
          "autoscaling:DeletePolicy",
          "autoscaling:DescribePolicies",
          "autoscaling:SetDesiredCapacity",
          "autoscaling:TerminateInstanceInAutoScalingGroup",
          "autoscaling:StartInstanceRefresh",
          "autoscaling:DescribeInstanceRefreshes",
          "autoscaling:DescribeScalingActivities",
          # Lifecycle hooks (launch + termination-drain) managed by
          # modules/portal/ec2. Describe is needed at plan/refresh time,
          # Put/Delete at apply time (including destroying hooks left in
          # state when enable_autoscaling is toggled off, as in dev).
          "autoscaling:DescribeLifecycleHooks",
          "autoscaling:PutLifecycleHook",
          "autoscaling:DeleteLifecycleHook",
          # Warm pool, managed by the same module's dynamic "warm_pool"
          # block when asg_warm_pool_min_size > 0.
          "autoscaling:DescribeWarmPool",
          "autoscaling:PutWarmPool",
          "autoscaling:DeleteWarmPool"
        ]
        Resource = "*"
      },
      {
        Sid    = "ApplicationAutoScaling"
        Effect = "Allow"
        Action = [
          "application-autoscaling:RegisterScalableTarget",
          "application-autoscaling:DeregisterScalableTarget",
          "application-autoscaling:DescribeScalableTargets",
          "application-autoscaling:PutScalingPolicy",
          "application-autoscaling:DeleteScalingPolicy",
          "application-autoscaling:DescribeScalingPolicies",
          "application-autoscaling:DescribeScalingActivities",
          "application-autoscaling:ListTagsForResource",
          "application-autoscaling:TagResource",
          "application-autoscaling:UntagResource"
        ]
        Resource = "*"
      },
      {
        Sid    = "Lambda"
        Effect = "Allow"
        Action = [
          "lambda:CreateFunction",
          "lambda:DeleteFunction",
          "lambda:GetFunction",
          "lambda:GetFunctionConfiguration",
          "lambda:GetFunctionCodeSigningConfig",
          "lambda:PutFunctionCodeSigningConfig",
          "lambda:DeleteFunctionCodeSigningConfig",
          "lambda:PutFunctionConcurrency",
          "lambda:DeleteFunctionConcurrency",
          "lambda:UpdateFunctionCode",
          "lambda:UpdateFunctionConfiguration",
          "lambda:ListVersionsByFunction",
          "lambda:PublishVersion",
          "lambda:AddPermission",
          "lambda:RemovePermission",
          "lambda:GetPolicy",
          "lambda:TagResource",
          "lambda:UntagResource",
          "lambda:ListTags",
          # Configuring Secrets Manager rotation (aws_secretsmanager_secret_rotation
          # for the Redis AUTH secret, #159) requires the caller to hold
          # lambda:InvokeFunction on the rotation function.
          "lambda:InvokeFunction"
        ]
        Resource = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:*"
      },
      {
        Sid    = "LambdaLayers"
        Effect = "Allow"
        Action = [
          "lambda:PublishLayerVersion",
          "lambda:GetLayerVersion",
          "lambda:DeleteLayerVersion",
          "lambda:ListLayerVersions"
        ]
        Resource = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:layer:*"
      },
      {
        Sid    = "ECS"
        Effect = "Allow"
        Action = [
          "ecs:*"
        ]
        Resource = "*"
      },
      {
        # Cloud Map service discovery (private DNS namespace + services) backing
        # ECS services. Namespace creation is async, so GetOperation is required
        # for Terraform to poll. Actions are not reliably ARN-addressable, so the
        # statement scopes by action and keeps Resource "*".
        Sid    = "ServiceDiscovery"
        Effect = "Allow"
        Action = [
          "servicediscovery:GetNamespace",
          "servicediscovery:ListNamespaces",
          "servicediscovery:CreatePrivateDnsNamespace",
          "servicediscovery:DeleteNamespace",
          "servicediscovery:GetService",
          "servicediscovery:ListServices",
          "servicediscovery:CreateService",
          "servicediscovery:UpdateService",
          "servicediscovery:DeleteService",
          "servicediscovery:GetOperation",
          "servicediscovery:ListTagsForResource",
          "servicediscovery:TagResource",
          "servicediscovery:UntagResource"
        ]
        Resource = "*"
      },
      {
        # Bedrock model-invocation logging configuration (account-level).
        Sid    = "Bedrock"
        Effect = "Allow"
        Action = [
          "bedrock:GetModelInvocationLoggingConfiguration",
          "bedrock:PutModelInvocationLoggingConfiguration",
          "bedrock:DeleteModelInvocationLoggingConfiguration"
        ]
        Resource = "*"
      },
      {
        # EventBridge Scheduler backing the Cognito client-secret rotation
        # reminder (portal cognito module, created when alarm_email is set so
        # enable_rotation_reminder is true). Scoped to the project/env schedule
        # name prefixes in the default schedule group.
        Sid    = "Scheduler"
        Effect = "Allow"
        Action = [
          "scheduler:CreateSchedule",
          "scheduler:GetSchedule",
          "scheduler:UpdateSchedule",
          "scheduler:DeleteSchedule",
          "scheduler:ListSchedules",
          "scheduler:TagResource",
          "scheduler:UntagResource",
          "scheduler:ListTagsForResource"
        ]
        Resource = [
          "arn:aws:scheduler:${var.aws_region}:${data.aws_caller_identity.current.account_id}:schedule/default/shifter-*",
          "arn:aws:scheduler:${var.aws_region}:${data.aws_caller_identity.current.account_id}:schedule/default/${var.environment}-*"
        ]
      }
    ]
  })
}

# Networking: VPC, ELB, ACM, WAFv2, Network Firewall
# checkov:skip=CKV_AWS_355:CI/CD requires broad networking permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_290:CI/CD requires broad networking permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_289:CI/CD requires broad networking permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_287:CI/CD requires broad networking permissions for infrastructure management. Risk accepted, see #44
# NOTE: Not best practice. Project in rapid development - velocity impact of permissions errors
# and size of inline policies outweigh need for pure least privilege. Risk accepted.
resource "aws_iam_policy" "networking" {
  name = "shifter-${var.environment}-networking"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "VPC"
        Effect = "Allow"
        Action = [
          "ec2:*Vpc*",
          "ec2:*Subnet*",
          "ec2:*RouteTable*",
          "ec2:*Route",
          "ec2:*InternetGateway*",
          "ec2:*NatGateway*",
          "ec2:*Address*",
          "ec2:*SecurityGroup*",
          "ec2:*Tags",
          "ec2:Describe*",
          "ec2:CreateTags",
          "ec2:DeleteTags",
          "ec2:CreateFlowLogs",
          "ec2:DeleteFlowLogs",
          "ec2:DescribeFlowLogs"
        ]
        Resource = "*"
      },
      {
        Sid      = "ELB"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:*"]
        Resource = "*"
      },
      {
        Sid      = "ACM"
        Effect   = "Allow"
        Action   = ["acm:*"]
        Resource = "*"
      },
      {
        Sid    = "WAFv2"
        Effect = "Allow"
        Action = [
          "wafv2:CreateWebACL",
          "wafv2:DeleteWebACL",
          "wafv2:GetWebACL",
          "wafv2:UpdateWebACL",
          "wafv2:ListWebACLs",
          "wafv2:AssociateWebACL",
          "wafv2:DisassociateWebACL",
          "wafv2:GetWebACLForResource",
          "wafv2:ListResourcesForWebACL",
          "wafv2:ListTagsForResource",
          "wafv2:TagResource",
          "wafv2:UntagResource",
          "wafv2:DescribeManagedRuleGroup",
          "wafv2:ListAvailableManagedRuleGroups",
          "wafv2:GetLoggingConfiguration",
          "wafv2:PutLoggingConfiguration",
          "wafv2:DeleteLoggingConfiguration",
          "wafv2:ListLoggingConfigurations"
        ]
        Resource = "*"
      },
      {
        Sid    = "NetworkFirewall"
        Effect = "Allow"
        Action = [
          "network-firewall:CreateFirewall",
          "network-firewall:DeleteFirewall",
          "network-firewall:DescribeFirewall",
          "network-firewall:UpdateFirewallDeleteProtection",
          "network-firewall:UpdateFirewallDescription",
          "network-firewall:UpdateFirewallPolicy",
          "network-firewall:UpdateFirewallPolicyChangeProtection",
          "network-firewall:UpdateSubnetChangeProtection",
          "network-firewall:AssociateFirewallPolicy",
          "network-firewall:DisassociateSubnets",
          "network-firewall:AssociateSubnets",
          "network-firewall:CreateFirewallPolicy",
          "network-firewall:DeleteFirewallPolicy",
          "network-firewall:DescribeFirewallPolicy",
          "network-firewall:UpdateFirewallPolicy",
          "network-firewall:CreateRuleGroup",
          "network-firewall:DeleteRuleGroup",
          "network-firewall:DescribeRuleGroup",
          "network-firewall:UpdateRuleGroup",
          "network-firewall:ListFirewalls",
          "network-firewall:ListFirewallPolicies",
          "network-firewall:ListRuleGroups",
          "network-firewall:TagResource",
          "network-firewall:UntagResource",
          "network-firewall:ListTagsForResource",
          "network-firewall:DescribeLoggingConfiguration",
          "network-firewall:UpdateLoggingConfiguration"
        ]
        Resource = "*"
      },
      {
        # Route 53 Resolver DNS Firewall + query logging for the range VPC
        # egress controls (#1171 zero-egress range, #1172 close DNS exfil,
        # modules/range/vpc/dns_resolver.tf). None of these APIs support
        # resource-level scoping, so the statement uses Resource "*".
        Sid    = "Route53ResolverDNSFirewall"
        Effect = "Allow"
        Action = [
          "route53resolver:CreateFirewallDomainList",
          "route53resolver:DeleteFirewallDomainList",
          "route53resolver:GetFirewallDomainList",
          "route53resolver:ListFirewallDomainLists",
          "route53resolver:UpdateFirewallDomains",
          "route53resolver:ListFirewallDomains",
          "route53resolver:ImportFirewallDomains",
          "route53resolver:CreateFirewallRuleGroup",
          "route53resolver:DeleteFirewallRuleGroup",
          "route53resolver:GetFirewallRuleGroup",
          "route53resolver:ListFirewallRuleGroups",
          "route53resolver:CreateFirewallRule",
          "route53resolver:DeleteFirewallRule",
          "route53resolver:UpdateFirewallRule",
          "route53resolver:ListFirewallRules",
          "route53resolver:AssociateFirewallRuleGroup",
          "route53resolver:DisassociateFirewallRuleGroup",
          "route53resolver:GetFirewallRuleGroupAssociation",
          "route53resolver:ListFirewallRuleGroupAssociations",
          "route53resolver:UpdateFirewallRuleGroupAssociation",
          "route53resolver:GetFirewallConfig",
          "route53resolver:UpdateFirewallConfig",
          "route53resolver:ListFirewallConfigs",
          "route53resolver:CreateResolverQueryLogConfig",
          "route53resolver:DeleteResolverQueryLogConfig",
          "route53resolver:GetResolverQueryLogConfig",
          "route53resolver:ListResolverQueryLogConfigs",
          "route53resolver:AssociateResolverQueryLogConfig",
          "route53resolver:DisassociateResolverQueryLogConfig",
          "route53resolver:GetResolverQueryLogConfigAssociation",
          "route53resolver:ListResolverQueryLogConfigAssociations",
          "route53resolver:TagResource",
          "route53resolver:UntagResource",
          "route53resolver:ListTagsForResource"
        ]
        Resource = "*"
      },
      {
        # Route53 hosted zones. Cloud Map / Service Discovery private DNS
        # namespaces (module.guacamole.aws_service_discovery_private_dns_namespace)
        # create a backing private hosted zone, so the CI role needs route53
        # hosted-zone actions in addition to servicediscovery:*. Only surfaces on
        # a from-zero standup: established accounts already have the namespace, so
        # no CreateHostedZone call is made (#1425). CreateHostedZone has no
        # resource-level scoping, so Resource = "*".
        Sid    = "Route53HostedZones"
        Effect = "Allow"
        Action = [
          "route53:CreateHostedZone",
          "route53:GetHostedZone",
          "route53:GetHostedZoneCount",
          "route53:ListHostedZones",
          "route53:ListHostedZonesByName",
          "route53:DeleteHostedZone",
          "route53:UpdateHostedZoneComment",
          "route53:AssociateVPCWithHostedZone",
          "route53:DisassociateVPCFromHostedZone",
          "route53:ChangeResourceRecordSets",
          "route53:ListResourceRecordSets",
          "route53:GetChange",
          "route53:ListTagsForResource",
          "route53:ChangeTagsForResource"
        ]
        Resource = "*"
      }
    ]
  })
}

# Data: ECR, S3, DynamoDB, Pulumi state, RDS, ElastiCache
# checkov:skip=CKV_AWS_355:CI/CD requires broad data-store permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_290:CI/CD requires broad data-store permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_289:CI/CD requires broad data-store permissions for infrastructure management. Risk accepted, see #44
# checkov:skip=CKV_AWS_287:CI/CD requires broad data-store permissions for infrastructure management. Risk accepted, see #44
# NOTE: Not best practice. Project in rapid development - velocity impact of permissions errors
# and size of inline policies outweigh need for pure least privilege. Risk accepted.
resource "aws_iam_policy" "data" {
  name = "shifter-${var.environment}-data"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # Each root's Lambda functions accept only code its Signer profile signed (#2313).
        Sid    = "LambdaCodeSigningConfigs"
        Effect = "Allow"
        Action = [
          "lambda:GetCodeSigningConfig",
          "lambda:UpdateCodeSigningConfig",
          "lambda:DeleteCodeSigningConfig",
          "lambda:TagResource",
          "lambda:UntagResource",
          "lambda:ListTags"
        ]
        Resource = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:code-signing-config:*"
      },
      {
        # A new configuration has no ARN until it exists.
        Sid      = "CreateLambdaCodeSigningConfigs"
        Effect   = "Allow"
        Action   = ["lambda:CreateCodeSigningConfig"]
        Resource = "*"
      },
      {
        Sid    = "SignLambdaPackages"
        Effect = "Allow"
        Action = [
          "signer:PutSigningProfile",
          "signer:GetSigningProfile",
          "signer:CancelSigningProfile",
          "signer:StartSigningJob",
          "signer:DescribeSigningJob",
          "signer:TagResource",
          "signer:ListTagsForResource"
        ]
        Resource = [
          "arn:aws:signer:${var.aws_region}:${data.aws_caller_identity.current.account_id}:/signing-profiles/*",
          "arn:aws:signer:${var.aws_region}:${data.aws_caller_identity.current.account_id}:/signing-jobs/*"
        ]
      },
      {
        Sid      = "ECR"
        Effect   = "Allow"
        Action   = ["ecr:*"]
        Resource = "arn:aws:ecr:${var.aws_region}:${data.aws_caller_identity.current.account_id}:repository/shifter-*"
      },
      {
        Sid      = "ECRAuth"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Sid    = "S3State"
        Effect = "Allow"
        Action = [
          "s3:ListBucket",
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject"
        ]
        Resource = [
          # Prod state bucket (shifter-infra-*) and per-environment state
          # buckets (shifter-dev-infra-*, shifter-proof-infra-*, ...).
          "arn:aws:s3:::shifter-infra-*",
          "arn:aws:s3:::shifter-infra-*/*",
          "arn:aws:s3:::shifter-*-infra-*",
          "arn:aws:s3:::shifter-*-infra-*/*"
        ]
      },
      {
        Sid    = "S3UserStorage"
        Effect = "Allow"
        Action = local.terraform_s3_bucket_actions
        Resource = [
          "arn:aws:s3:::shifter-user-storage-*",
          "arn:aws:s3:::shifter-*-user-storage-*"
        ]
      },
      {
        Sid    = "S3PortalBuckets"
        Effect = "Allow"
        Action = local.terraform_s3_bucket_actions
        Resource = [
          # Portal-owned buckets (logs, ALB access logs, etc.) named {env}-portal-*.
          "arn:aws:s3:::*-portal-*",
          "arn:aws:s3:::*-portal-*/*"
        ]
      },
      {
        Sid    = "DynamoDB"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:DeleteItem"
        ]
        Resource = "arn:aws:dynamodb:${var.aws_region}:${data.aws_caller_identity.current.account_id}:table/shifter-terraform-*"
      },
      {
        Sid    = "PulumiStateS3"
        Effect = "Allow"
        Action = local.terraform_s3_bucket_actions
        Resource = [
          # Bucket names carry an account-id suffix (e.g. proof-range-pulumi-state-<acct>),
          # so match the prefix with a trailing wildcard.
          "arn:aws:s3:::*-range-pulumi-state*",
          "arn:aws:s3:::*-range-pulumi-state*/*",
          # Range S3 server access log destination (modules/s3-access-logs, #2566).
          "arn:aws:s3:::*-range-s3-access-logs-*",
          "arn:aws:s3:::*-range-s3-access-logs-*/*"
        ]
      },
      {
        Sid    = "PulumiStateDynamoDB"
        Effect = "Allow"
        Action = [
          "dynamodb:CreateTable",
          "dynamodb:DeleteTable",
          "dynamodb:DescribeTable",
          "dynamodb:UpdateTable",
          "dynamodb:DescribeTimeToLive",
          "dynamodb:UpdateTimeToLive",
          "dynamodb:ListTagsOfResource",
          "dynamodb:TagResource",
          "dynamodb:UntagResource",
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:DeleteItem",
          "dynamodb:DescribeContinuousBackups",
          "dynamodb:UpdateContinuousBackups"
        ]
        Resource = "arn:aws:dynamodb:${var.aws_region}:${data.aws_caller_identity.current.account_id}:table/*-range-pulumi-locks"
      },
      {
        Sid    = "RDS"
        Effect = "Allow"
        Action = [
          "rds:CreateDBInstance",
          "rds:DeleteDBInstance",
          "rds:DescribeDBInstances",
          "rds:ModifyDBInstance",
          "rds:RebootDBInstance",
          "rds:StartDBInstance",
          "rds:StopDBInstance",
          "rds:CreateDBSubnetGroup",
          "rds:DeleteDBSubnetGroup",
          "rds:DescribeDBSubnetGroups",
          "rds:ModifyDBSubnetGroup",
          "rds:CreateDBParameterGroup",
          "rds:DeleteDBParameterGroup",
          "rds:DescribeDBParameterGroups",
          "rds:ModifyDBParameterGroup",
          "rds:DescribeDBParameters",
          "rds:AddTagsToResource",
          "rds:RemoveTagsFromResource",
          "rds:ListTagsForResource",
          "rds:DescribeDBEngineVersions",
          "rds:DescribeOrderableDBInstanceOptions",
          "rds:CreateEventSubscription",
          "rds:DeleteEventSubscription",
          "rds:ModifyEventSubscription",
          "rds:DescribeEventSubscriptions",
          "rds:AddSourceIdentifierToSubscription",
          "rds:RemoveSourceIdentifierFromSubscription"
        ]
        Resource = "*"
      },
      {
        # ElastiCache (Redis) replication groups, clusters, and subnet groups for
        # the portal. Describe/tag actions are not ARN-addressable, so the
        # statement scopes by action and keeps Resource "*".
        Sid    = "ElastiCache"
        Effect = "Allow"
        Action = [
          "elasticache:DescribeCacheClusters",
          "elasticache:DescribeReplicationGroups",
          "elasticache:DescribeCacheSubnetGroups",
          "elasticache:CreateCacheCluster",
          "elasticache:DeleteCacheCluster",
          "elasticache:ModifyCacheCluster",
          "elasticache:CreateReplicationGroup",
          "elasticache:DeleteReplicationGroup",
          "elasticache:ModifyReplicationGroup",
          "elasticache:CreateCacheSubnetGroup",
          "elasticache:DeleteCacheSubnetGroup",
          "elasticache:ModifyCacheSubnetGroup",
          "elasticache:ListTagsForResource",
          "elasticache:AddTagsToResource",
          "elasticache:RemoveTagsFromResource"
        ]
        Resource = "*"
      }
    ]
  })
}

# Security: IAM (scoped), Secrets Manager, KMS
# checkov:skip=CKV_AWS_355:CI/CD requires broad Secrets/KMS permissions. Risk accepted, see #44
# checkov:skip=CKV_AWS_290:CI/CD requires broad Secrets/KMS permissions. Risk accepted, see #44
# checkov:skip=CKV_AWS_289:CI/CD requires broad Secrets/KMS permissions. Risk accepted, see #44
# checkov:skip=CKV_AWS_287:CI/CD requires broad Secrets/KMS permissions. Risk accepted, see #44
# NOTE: Not best practice. Project in rapid development - velocity impact of permissions errors
# and size of inline policies outweigh need for pure least privilege. Risk accepted.
# IAM statements stay restricted to shifter-* naming after #253 role standardization.
# Every iam:PassRole grant here names a role namespace and a target service;
# check_tf_iam_role_naming enforces that. See ADR-004-R11 exception
# passrole-scoped-grants.
#trivy:ignore:AWS-0342:exp:2027-11-25
resource "aws_iam_policy" "security" {
  name = "shifter-${var.environment}-security"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "IAMCreateRoleWithBoundary"
        Effect = "Allow"
        Action = ["iam:CreateRole"]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.environment}-*"
        ]
        Condition = {
          StringEquals = {
            "iam:PermissionsBoundary" = aws_iam_policy.ci_role_permissions_boundary.arn
          }
        }
      },
      {
        Sid    = "IAMRoles"
        Effect = "Allow"
        Action = [
          "iam:DeleteRole",
          "iam:GetRole",
          "iam:UpdateRole",
          "iam:TagRole",
          "iam:UntagRole",
          "iam:ListRolePolicies",
          "iam:ListAttachedRolePolicies",
          "iam:ListInstanceProfilesForRole",
          "iam:PutRolePolicy",
          "iam:GetRolePolicy",
          "iam:DeleteRolePolicy"
        ]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.environment}-*"
        ]
      },
      {
        Sid    = "IAMAttachManagedPolicy"
        Effect = "Allow"
        Action = [
          "iam:AttachRolePolicy",
          "iam:DetachRolePolicy"
        ]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.environment}-*"
        ]
        Condition = {
          ArnEquals = {
            "iam:PolicyArn" = [
              "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
              "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
              "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
              "arn:aws:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole"
            ]
          }
        }
      },
      {
        # Attach/detach account-owned customer-managed policies (e.g. the
        # ${env}-portal-pulumi-* managed policies the provisioner roles use).
        # Scoped to roles and policies under the project/env name prefixes so
        # this cannot attach arbitrary AWS-managed policies (that path stays
        # gated by IAMAttachManagedPolicy's allow-list above).
        Sid    = "IAMAttachCustomerManagedPolicy"
        Effect = "Allow"
        Action = [
          "iam:AttachRolePolicy",
          "iam:DetachRolePolicy"
        ]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.environment}-*"
        ]
        Condition = {
          ArnLike = {
            "iam:PolicyArn" = [
              "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/shifter-*",
              "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/${var.environment}-*"
            ]
          }
        }
      },
      {
        Sid    = "IAMInstanceProfiles"
        Effect = "Allow"
        Action = [
          "iam:CreateInstanceProfile",
          "iam:DeleteInstanceProfile",
          "iam:GetInstanceProfile",
          "iam:AddRoleToInstanceProfile",
          "iam:RemoveRoleFromInstanceProfile",
          "iam:TagInstanceProfile",
          "iam:UntagInstanceProfile"
        ]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:instance-profile/shifter-*",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:instance-profile/${var.environment}-*"
        ]
      },
      {
        Sid    = "IAMPassRole"
        Effect = "Allow"
        Action = ["iam:PassRole"]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.environment}-*"
        ]
        Condition = {
          StringEquals = {
            "iam:PassedToService" = [
              "ec2.amazonaws.com",
              "ecs-tasks.amazonaws.com",
              "lambda.amazonaws.com",
              "monitoring.rds.amazonaws.com",
              "vpc-flow-logs.amazonaws.com",
              "firehose.amazonaws.com",
              "logs.amazonaws.com",
              "bedrock.amazonaws.com",
              "scheduler.amazonaws.com"
            ]
          }
        }
      },
      {
        # RDS enhanced-monitoring role pass. RDS ModifyDBInstance does NOT populate the
        # iam:PassedToService context key, so the conditional IAMPassRole statement above
        # never matches and enabling enhanced monitoring fails with PassRole AccessDenied.
        # Allow passing the enhanced-monitoring roles without that condition, but scope the
        # resource tightly to *-rds-enhanced-monitoring roles. Their trust policy only permits
        # monitoring.rds.amazonaws.com, so an unconditional pass of just these roles is safe.
        Sid    = "IAMPassRoleRdsMonitoring"
        Effect = "Allow"
        Action = ["iam:PassRole"]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-*-rds-enhanced-monitoring",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.environment}-*-rds-enhanced-monitoring"
        ]
      },
      {
        Sid      = "IAMServiceLinkedRoles"
        Effect   = "Allow"
        Action   = ["iam:CreateServiceLinkedRole"]
        Resource = "arn:aws:iam::*:role/aws-service-role/*"
      },
      {
        Sid    = "IAMManagedPolicies"
        Effect = "Allow"
        Action = [
          "iam:CreatePolicy",
          "iam:DeletePolicy",
          "iam:GetPolicy",
          "iam:GetPolicyVersion",
          "iam:ListPolicyVersions",
          "iam:CreatePolicyVersion",
          "iam:DeletePolicyVersion",
          "iam:ListEntitiesForPolicy",
          "iam:TagPolicy",
          "iam:UntagPolicy"
        ]
        Resource = [
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/shifter-*",
          "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/${var.environment}-*"
        ]
      },
      {
        Sid    = "SecretsManager"
        Effect = "Allow"
        Action = [
          "secretsmanager:CreateSecret",
          "secretsmanager:DeleteSecret",
          "secretsmanager:DescribeSecret",
          "secretsmanager:GetSecretValue",
          "secretsmanager:PutSecretValue",
          "secretsmanager:UpdateSecret",
          "secretsmanager:TagResource",
          "secretsmanager:UntagResource",
          "secretsmanager:GetResourcePolicy",
          "secretsmanager:PutResourcePolicy",
          "secretsmanager:DeleteResourcePolicy",
          # Enable/trigger managed rotation for the Redis AUTH secret
          # (modules/portal/redis aws_secretsmanager_secret_rotation, #159).
          "secretsmanager:RotateSecret",
          "secretsmanager:CancelRotateSecret"
        ]
        # Dash-namespaced secrets; slash-namespaced shifter/* live in eks policy.
        Resource = "arn:aws:secretsmanager:${var.aws_region}:${data.aws_caller_identity.current.account_id}:secret:shifter-*"
      },
      {
        Sid      = "SecretsManagerRandom"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetRandomPassword"]
        Resource = "*"
      },
      {
        Sid    = "KMS"
        Effect = "Allow"
        Action = [
          "kms:CreateKey",
          "kms:DescribeKey",
          "kms:CreateAlias",
          "kms:DeleteAlias",
          "kms:ListAliases",
          "kms:Encrypt",
          "kms:Decrypt",
          "kms:GenerateDataKey",
          "kms:TagResource",
          "kms:UntagResource",
          "kms:ScheduleKeyDeletion",
          "kms:GetKeyPolicy",
          "kms:PutKeyPolicy",
          "kms:EnableKeyRotation",
          "kms:GetKeyRotationStatus",
          "kms:ListResourceTags",
          # Grant management: ElastiCache (and other AWS services) create a
          # grant on the customer CMK when a resource with at-rest encryption
          # is created (e.g. the portal Redis replication group). CreateGrant
          # is also needed by the apply that provisions those resources.
          "kms:CreateGrant",
          "kms:ListGrants",
          "kms:RevokeGrant",
          "kms:ReEncrypt*",
          "kms:GenerateDataKeyWithoutPlaintext"
        ]
        Resource = "*"
      }
    ]
  })
}

# EKS lifecycle and its tightly coupled IAM seams. Kept separate from the
# security category because that managed policy is already near AWS's 6,144
# character document limit; the deploy role remains at the repository's
# six-attachment cap.
# Every iam:PassRole grant here names a role namespace and a target service;
# check_tf_iam_role_naming enforces that. See ADR-004-R11 exception
# passrole-scoped-grants.
#trivy:ignore:AWS-0342:exp:2027-11-25
resource "aws_iam_policy" "eks" {
  name = "shifter-${var.environment}-eks"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ManageEnvironmentEks"
        Effect = "Allow"
        Action = [
          "eks:AssociateAccessPolicy",
          "eks:CreateAccessEntry",
          "eks:CreateAddon",
          "eks:CreateCluster",
          "eks:CreateNodegroup",
          "eks:DeleteAccessEntry",
          "eks:DeleteAddon",
          "eks:DeleteCluster",
          "eks:DeleteNodegroup",
          "eks:DescribeAccessEntry",
          "eks:DescribeAddon",
          "eks:DescribeCluster",
          "eks:DescribeNodegroup",
          "eks:DisassociateAccessPolicy",
          "eks:ListAssociatedAccessPolicies",
          "eks:TagResource",
          "eks:UntagResource",
          "eks:UpdateAccessEntry",
          "eks:UpdateAddon",
          "eks:UpdateClusterConfig",
          "eks:UpdateClusterVersion",
          "eks:UpdateNodegroupConfig",
          "eks:UpdateNodegroupVersion"
        ]
        Resource = [
          "arn:aws:eks:${var.aws_region}:${data.aws_caller_identity.current.account_id}:access-entry/shifter-${var.environment}-eks/*/*",
          "arn:aws:eks:${var.aws_region}:${data.aws_caller_identity.current.account_id}:addon/shifter-${var.environment}-eks/*/*",
          "arn:aws:eks:${var.aws_region}:${data.aws_caller_identity.current.account_id}:cluster/shifter-${var.environment}-eks",
          "arn:aws:eks:${var.aws_region}:${data.aws_caller_identity.current.account_id}:nodegroup/shifter-${var.environment}-eks/*/*"
        ]
      },
      {
        Sid    = "ReadEksCatalogAndOperations"
        Effect = "Allow"
        Action = [
          "eks:DescribeAddonConfiguration",
          "eks:DescribeAddonVersions",
          "eks:DescribeUpdate",
          "eks:ListAccessEntries",
          "eks:ListAddons",
          "eks:ListClusters",
          "eks:ListNodegroups",
          "eks:ListTagsForResource",
          "eks:ListUpdates"
        ]
        Resource = "*"
      },
      {
        Sid    = "ManageEksOidcProvider"
        Effect = "Allow"
        Action = [
          "iam:CreateOpenIDConnectProvider",
          "iam:DeleteOpenIDConnectProvider",
          "iam:GetOpenIDConnectProvider",
          "iam:ListOpenIDConnectProviderTags",
          "iam:TagOpenIDConnectProvider",
          "iam:UntagOpenIDConnectProvider",
          "iam:UpdateOpenIDConnectProviderThumbprint"
        ]
        Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:oidc-provider/oidc.eks.${var.aws_region}.amazonaws.com/id/*"
      },
      {
        Sid    = "AttachEksManagedPolicies"
        Effect = "Allow"
        Action = [
          "iam:AttachRolePolicy",
          "iam:DetachRolePolicy"
        ]
        Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-${var.environment}-eks-*"
        Condition = {
          ArnEquals = {
            "iam:PolicyArn" = [
              "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly",
              "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy",
              "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy",
              "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",
              "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy",
              "arn:aws:iam::aws:policy/service-role/AmazonEFSCSIDriverPolicy"
            ]
          }
        }
      },
      {
        Sid      = "PassEksRolesOnlyToEks"
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/shifter-${var.environment}-eks-*"
        Condition = {
          StringEquals = {
            # Cluster role -> eks.amazonaws.com; managed node-group node role ->
            # eks-nodegroup.amazonaws.com (checked by EKS on CreateNodegroup).
            "iam:PassedToService" = [
              "eks.amazonaws.com",
              "eks-nodegroup.amazonaws.com"
            ]
          }
        }
      },
      {
        # EKS creates/validates its service-linked roles on cluster + node-group
        # creation (e.g. AWSServiceRoleForAmazonEKSNodegroup): CreateNodegroup
        # calls iam:GetRole on the SLR, and CreateCluster/CreateNodegroup create
        # the SLR when absent. Scoped to the aws-service-role EKS namespace only.
        Sid    = "EksServiceLinkedRoles"
        Effect = "Allow"
        Action = [
          "iam:GetRole",
          "iam:CreateServiceLinkedRole"
        ]
        Resource = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/aws-service-role/eks*.amazonaws.com/AWSServiceRoleForAmazonEKS*"
      },
      {
        # Slash-namespaced deploy secrets on the EKS path: the eks root creates
        # and manages shifter/<env>/eks/* (modules/portal/eks/kms_secrets.tf) and
        # the deploy reads shifter/<env>/{app,cognito}. Kept in this category, not
        # security, which is at the AWS managed-policy size ceiling (#254).
        Sid    = "ManageEksDeploySecrets"
        Effect = "Allow"
        Action = [
          "secretsmanager:CreateSecret",
          "secretsmanager:DeleteSecret",
          "secretsmanager:DescribeSecret",
          "secretsmanager:GetSecretValue",
          "secretsmanager:PutSecretValue",
          "secretsmanager:UpdateSecret",
          "secretsmanager:TagResource",
          "secretsmanager:UntagResource",
          "secretsmanager:GetResourcePolicy",
          # OpenFGA datastore login rotation schedules (#2313).
          "secretsmanager:RotateSecret",
          "secretsmanager:CancelRotateSecret"
        ]
        Resource = "arn:aws:secretsmanager:${var.aws_region}:${data.aws_caller_identity.current.account_id}:secret:shifter/*"
      },
      {
        # The EKS root's signed Lambda package bucket (#2313).
        Sid    = "ManageEksLambdaArtifacts"
        Effect = "Allow"
        Action = local.terraform_s3_bucket_actions
        Resource = [
          "arn:aws:s3:::shifter-${var.environment}-eks-*",
          "arn:aws:s3:::shifter-${var.environment}-eks-*/*"
        ]
      },
      {
        # The EKS root's OpenFGA rotation dead-letter queue (#2313).
        Sid    = "ManageEksQueues"
        Effect = "Allow"
        Action = [
          "sqs:CreateQueue",
          "sqs:DeleteQueue",
          "sqs:GetQueueAttributes",
          "sqs:SetQueueAttributes",
          "sqs:ListQueueTags",
          "sqs:TagQueue",
          "sqs:UntagQueue"
        ]
        Resource = "arn:aws:sqs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:shifter-${var.environment}-eks-*"
      },
      {
        # The EKS root reads the account's STS token issuer (#2313). The API
        # names no resource, so it takes "*"; it is read-only.
        Sid      = "ReadOutboundWebIdentityIssuer"
        Effect   = "Allow"
        Action   = ["iam:GetOutboundWebIdentityFederationInfo"]
        Resource = "*"
      }
    ]
  })
}

# Management: SSM, Cognito, CloudWatch (Logs + Alarms), SNS, EventBridge
# checkov:skip=CKV_AWS_355:CI/CD requires broad SSM/Cognito/observability permissions. Risk accepted, see #44
# checkov:skip=CKV_AWS_290:CI/CD requires broad SSM/Cognito/observability permissions. Risk accepted, see #44
# checkov:skip=CKV_AWS_289:CI/CD requires broad SSM/Cognito/observability permissions. Risk accepted, see #44
# checkov:skip=CKV_AWS_287:CI/CD requires broad SSM/Cognito/observability permissions. Risk accepted, see #44
# NOTE: Not best practice. Project in rapid development - velocity impact of permissions errors
# and size of inline policies outweigh need for pure least privilege. Risk accepted.
resource "aws_iam_policy" "management" {
  # checkov:skip=CKV_AWS_287:CI/CD requires broad SSM/Cognito/observability permissions. Risk accepted, see #44
  name = "shifter-${var.environment}-management"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "SSMRunCommand"
        Effect = "Allow"
        Action = [
          "ssm:SendCommand",
          "ssm:GetCommandInvocation",
          "ssm:ListCommandInvocations",
          "ssm:DescribeInstanceInformation",
          # DescribeParameters is a list action that does not support
          # resource-level scoping; it must be granted on "*".
          "ssm:DescribeParameters"
        ]
        Resource = "*"
      },
      {
        Sid    = "SSMParameterStore"
        Effect = "Allow"
        Action = [
          "ssm:PutParameter",
          "ssm:GetParameter",
          "ssm:GetParameters",
          # The EKS provisioner-env + range peering read the range topology
          # contract at /shifter/<env>/range/ with a by-path lookup (ADR-044-R6).
          "ssm:GetParametersByPath",
          "ssm:DeleteParameter",
          "ssm:DescribeParameters",
          "ssm:AddTagsToResource",
          "ssm:RemoveTagsFromResource",
          "ssm:ListTagsForResource"
        ]
        Resource = [
          # All shifter-namespaced parameters: range DC config, AMI IDs, and
          # per-environment portal parameters (/shifter/<env>/portal/*).
          "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/shifter/*"
        ]
      },
      {
        Sid    = "SSMPublicServiceParametersRead"
        Effect = "Allow"
        Action = [
          "ssm:GetParameter",
          "ssm:GetParameters"
        ]
        Resource = [
          "arn:aws:ssm:${var.aws_region}::parameter/aws/service/*"
        ]
      },
      {
        Sid      = "Cognito"
        Effect   = "Allow"
        Action   = ["cognito-idp:*"]
        Resource = "*"
      },
      {
        # CloudWatch Logs (log groups, streams, metric/subscription filters) for
        # the portal/range/firehose log pipelines. Action set is scoped to the
        # lifecycle Terraform exercises for these resources; log data is
        # operational, not secret. Describe/List/Put actions do not support
        # resource-level constraints, so Resource stays "*".
        Sid    = "CloudWatchLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:DeleteLogGroup",
          "logs:DescribeLogGroups",
          "logs:PutRetentionPolicy",
          "logs:CreateLogStream",
          "logs:DeleteLogStream",
          "logs:DescribeLogStreams",
          "logs:PutMetricFilter",
          "logs:DeleteMetricFilter",
          "logs:DescribeMetricFilters",
          "logs:PutSubscriptionFilter",
          "logs:DeleteSubscriptionFilter",
          "logs:DescribeSubscriptionFilters",
          "logs:AssociateKmsKey",
          "logs:DisassociateKmsKey",
          "logs:ListTagsForResource",
          "logs:TagResource",
          "logs:UntagResource",
          "logs:PutResourcePolicy",
          "logs:DeleteResourcePolicy",
          "logs:DescribeResourcePolicies",
          "logs:ListLogDeliveries",
          "logs:GetLogDelivery",
          "logs:CreateLogDelivery",
          "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery"
        ]
        Resource = "*"
      },
      {
        # CloudWatch metric alarms for portal/range. PutMetricAlarm and
        # DeleteAlarms accept a resource ARN, but DescribeAlarms does not, so the
        # statement keeps Resource "*" and scopes by action instead.
        Sid    = "CloudWatchAlarms"
        Effect = "Allow"
        Action = [
          "cloudwatch:DescribeAlarms",
          "cloudwatch:PutMetricAlarm",
          "cloudwatch:DeleteAlarms",
          "cloudwatch:ListTagsForResource",
          "cloudwatch:TagResource",
          "cloudwatch:UntagResource",
          # CloudWatch dashboards (portal capacity dashboard, modules/portal/ec2
          # observability.tf). Dashboard APIs do not support resource-level
          # scoping, so they share the statement's Resource "*".
          "cloudwatch:PutDashboard",
          "cloudwatch:GetDashboard",
          "cloudwatch:DeleteDashboards",
          "cloudwatch:ListDashboards"
        ]
        Resource = "*"
      },
      {
        Sid    = "SNS"
        Effect = "Allow"
        Action = [
          "sns:CreateTopic",
          "sns:DeleteTopic",
          "sns:GetTopicAttributes",
          "sns:SetTopicAttributes",
          "sns:ListTagsForResource",
          "sns:TagResource",
          "sns:UntagResource",
          "sns:Subscribe",
          "sns:Unsubscribe",
          "sns:GetSubscriptionAttributes",
          # RDS CreateEventSubscription runs a connectivity test-publish to the
          # target topic authorized with the *caller's* identity, so the deploy
          # role must hold sns:Publish on the managed topics or the backup-alerts
          # event subscription create fails with SNSNoAuthorization.
          "sns:Publish"
        ]
        Resource = [
          "arn:aws:sns:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*-portal-*",
          "arn:aws:sns:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*-range-*"
        ]
      },
      {
        Sid    = "SQS"
        Effect = "Allow"
        Action = ["sqs:*"]
        Resource = [
          "arn:aws:sqs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*-portal-*",
          "arn:aws:sqs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*-range-*"
        ]
      },
      {
        # SES domain identity + DKIM for portal transactional email. Identity
        # actions are not ARN-addressable, so the statement scopes by action and
        # keeps Resource "*".
        Sid    = "SES"
        Effect = "Allow"
        Action = [
          "ses:VerifyDomainIdentity",
          "ses:VerifyDomainDkim",
          "ses:DeleteIdentity",
          "ses:GetIdentityVerificationAttributes",
          "ses:GetIdentityDkimAttributes",
          "ses:SetIdentityDkimEnabled",
          "ses:GetIdentityMailFromDomainAttributes",
          "ses:GetIdentityNotificationAttributes",
          "ses:ListIdentities"
        ]
        Resource = "*"
      },
      {
        # Kinesis Firehose delivery streams for WAF / portal log pipelines.
        Sid    = "Firehose"
        Effect = "Allow"
        Action = ["firehose:*"]
        Resource = [
          "arn:aws:firehose:${var.aws_region}:${data.aws_caller_identity.current.account_id}:deliverystream/*-portal-*",
          "arn:aws:firehose:${var.aws_region}:${data.aws_caller_identity.current.account_id}:deliverystream/aws-waf-logs-*"
        ]
      },
      {
        Sid    = "EventBridge"
        Effect = "Allow"
        Action = [
          "events:PutRule",
          "events:DeleteRule",
          "events:DescribeRule",
          "events:EnableRule",
          "events:DisableRule",
          "events:PutTargets",
          "events:RemoveTargets",
          "events:ListTargetsByRule",
          "events:ListTagsForResource",
          "events:TagResource",
          "events:UntagResource"
        ]
        Resource = "arn:aws:events:${var.aws_region}:${data.aws_caller_identity.current.account_id}:rule/*-portal-*"
      },
      {
        Sid    = "Budgets"
        Effect = "Allow"
        Action = [
          "budgets:ViewBudget",
          "budgets:ModifyBudget",
          "budgets:ListTagsForResource",
          "budgets:TagResource",
          "budgets:UntagResource"
        ]
        Resource = "arn:aws:budgets::${data.aws_caller_identity.current.account_id}:budget/shifter-*"
      }
    ]
  })
}

# ------------------------------------------------------------------------------
# Policy Attachments
# ------------------------------------------------------------------------------

resource "aws_iam_role_policy_attachment" "compute" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.compute.arn
}

resource "aws_iam_role_policy_attachment" "networking" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.networking.arn
}

resource "aws_iam_role_policy_attachment" "data" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.data.arn
}

resource "aws_iam_role_policy_attachment" "security" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.security.arn
}

resource "aws_iam_role_policy_attachment" "management" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.management.arn
}

resource "aws_iam_role_policy_attachment" "eks" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.eks.arn
}

# ------------------------------------------------------------------------------
# Outputs
# ------------------------------------------------------------------------------

output "deploy_role_arn" {
  description = "ARN of the deploy role that the deploy, update, and destroy commands assume."
  value       = aws_iam_role.deploy.arn
}
