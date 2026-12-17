variable "project_id" {
  type = string
}

variable "region" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "gke_subnet_cidr" {
  type = string
}

variable "gke_pods_cidr" {
  type = string
}

variable "gke_services_cidr" {
  type = string
}

variable "gke_provisioner_pods_cidr" {
  type = string
}

variable "gke_pods_secondary_range_name" {
  type = string
}

variable "gke_services_secondary_range_name" {
  type = string
}

variable "gke_provisioner_pods_secondary_range_name" {
  type = string
}

variable "gke_access_pods_cidr" {
  type = string
}

variable "gke_access_pods_secondary_range_name" {
  type = string
}

variable "private_service_range_prefix_length" {
  type = number
}

variable "operator_admin_cidrs" {
  type = list(string)
}

variable "gke_master_ipv4_cidr" {
  description = "Private GKE control-plane CIDR. Nodes reach it on TCP 443 and 8132."
  type        = string

  validation {
    condition     = try(cidrnetmask(var.gke_master_ipv4_cidr) == "255.255.255.240" && var.gke_master_ipv4_cidr == "${cidrhost(var.gke_master_ipv4_cidr, 0)}/28", false)
    error_message = "The GKE control plane must use a canonical IPv4 /28."
  }
}

variable "range_private_cidrs" {
  description = "Range VPC CIDRs that platform workloads reach over the peering: the range network and the OpenVPN pool subnet."
  type        = list(string)

  validation {
    condition = try(length(toset(var.range_private_cidrs)) == 2 && length(var.range_private_cidrs) == 2 && alltrue([
      for cidr in var.range_private_cidrs :
      can(cidrnetmask(cidr)) && tonumber(split("/", cidr)[1]) > 0 && cidr == "${cidrhost(cidr, 0)}/${split("/", cidr)[1]}"
    ]), false)
    error_message = "Supply two distinct canonical IPv4 range CIDRs with nonzero prefixes."
  }
}
