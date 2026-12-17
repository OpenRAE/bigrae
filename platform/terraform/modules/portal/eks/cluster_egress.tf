locals {
  primary_https_cidrs = setunion(var.provider_api_cidrs, var.public_https_egress_cidrs)
  primary_egress_rule_ids = concat(
    [aws_vpc_security_group_egress_rule.primary_endpoints.id, aws_vpc_security_group_egress_rule.primary_s3.id, aws_vpc_security_group_egress_rule.primary_range.id],
    [for rule in aws_vpc_security_group_egress_rule.primary_portal : rule.id],
    [for rule in aws_vpc_security_group_egress_rule.primary_https : rule.id],
  )
}

# The deployer can bootstrap this boundary before it applies the node groups.
resource "terraform_data" "primary_group_egress" {
  input = {
    cluster_name = aws_eks_cluster.this.name
    vpc_id       = aws_vpc.this.id
    group_id     = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
    rule_ids     = local.primary_egress_rule_ids
  }
  depends_on = [aws_vpc_endpoint.interface, aws_route_table_association.private]
}

resource "aws_vpc_security_group_egress_rule" "primary_endpoints" {
  security_group_id            = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  description                  = "HTTPS to private AWS service endpoints"
  referenced_security_group_id = aws_security_group.interface_endpoints.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  tags                         = var.tags
}

resource "aws_vpc_security_group_egress_rule" "primary_s3" {
  security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  description       = "HTTPS to regional S3 for ECR layers and object storage"
  prefix_list_id    = aws_vpc_endpoint.s3.prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  tags              = var.tags
}

resource "aws_vpc_security_group_egress_rule" "primary_portal" {
  for_each = {
    database = data.aws_db_instance.portal.port
    redis    = 6379
  }

  security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  description       = "TCP to the portal VPC for ${each.key}"
  cidr_ipv4         = data.aws_vpc.portal.cidr_block
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
  tags              = var.tags
}

# The broker and range jobs use scenario-defined ports. The peered range VPC
# CIDR is the boundary here. Kubernetes and range-side policies filter traffic.
resource "aws_vpc_security_group_egress_rule" "primary_range" {
  security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  description       = "Connections to the peered range VPC"
  cidr_ipv4         = local.range_network["vpc_cidr"]
  ip_protocol       = "-1"
  tags              = var.tags

  lifecycle {
    precondition {
      condition     = can(cidrnetmask(local.range_network["vpc_cidr"])) && try(tonumber(split("/", local.range_network["vpc_cidr"])[1]) > 0, false)
      error_message = "The range egress destination must be a scoped IPv4 CIDR."
    }
  }
}

resource "aws_vpc_security_group_egress_rule" "primary_https" {
  for_each = local.primary_https_cidrs

  security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  description       = "HTTPS to an approved deployment destination"
  cidr_ipv4         = each.key
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  tags              = var.tags
}
