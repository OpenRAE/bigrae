# Optional foundation-owned image network breaks the first-bake/platform cycle.
# It has no peering to runtime or runner networks and outlives platform teardown.
variable "project_id" {
  description = "Project that owns the isolated image-build network."
  type        = string
}

variable "region" {
  description = "Region for the image-build subnet and Cloud NAT."
  type        = string
}

variable "name_prefix" {
  description = "Stable foundation resource name prefix."
  type        = string
}

variable "packer_build_service_account_email" {
  description = "Build identity of the image export worker, which needs web egress."
  type        = string
}

variable "packer_builder_vm_service_account_email" {
  description = "Role-less identity of the builder VMs, which the IAP and egress rules select."
  type        = string
}

variable "enable_image_build_network" {
  description = "Create an isolated private image-build network before platform bootstrap."
  type        = bool
  default     = false
}

variable "image_build_subnet_cidr" {
  description = "Private subnet used only by disposable image builders and validators."
  type        = string
  default     = "10.201.0.0/24"
}

resource "google_compute_network" "image_build" {
  count                   = var.enable_image_build_network ? 1 : 0
  project                 = var.project_id
  name                    = "${var.name_prefix}-image-build"
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"

  lifecycle {
    precondition {
      condition = try(
        can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]@", var.packer_build_service_account_email)) &&
        endswith(var.packer_build_service_account_email, "@${var.project_id}.iam.gserviceaccount.com"),
        false,
      )
      error_message = "The enabled image network requires a build service account in the owning project."
    }
    precondition {
      condition = try(
        can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]@", var.packer_builder_vm_service_account_email)) &&
        endswith(var.packer_builder_vm_service_account_email, "@${var.project_id}.iam.gserviceaccount.com") &&
        var.packer_builder_vm_service_account_email != var.packer_build_service_account_email,
        false,
      )
      error_message = "The enabled image network requires a separate builder VM service account in the owning project."
    }
  }
}

resource "google_compute_subnetwork" "image_build" {
  count                    = var.enable_image_build_network ? 1 : 0
  project                  = var.project_id
  name                     = "${var.name_prefix}-image-build"
  region                   = var.region
  network                  = google_compute_network.image_build[0].id
  ip_cidr_range            = var.image_build_subnet_cidr
  private_ip_google_access = true
  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_router" "image_build" {
  count   = var.enable_image_build_network ? 1 : 0
  project = var.project_id
  name    = "${var.name_prefix}-image-build"
  region  = var.region
  network = google_compute_network.image_build[0].id
}

resource "google_compute_router_nat" "image_build" {
  count                              = var.enable_image_build_network ? 1 : 0
  project                            = var.project_id
  name                               = "${var.name_prefix}-image-build"
  region                             = var.region
  router                             = google_compute_router.image_build[0].name
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"
  subnetwork {
    name                    = google_compute_subnetwork.image_build[0].id
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }
  log_config {
    enable = true
    filter = "ERRORS_ONLY"
  }
}

resource "google_compute_firewall" "image_build_iap" {
  count                   = var.enable_image_build_network ? 1 : 0
  project                 = var.project_id
  name                    = "${var.name_prefix}-image-build-iap"
  network                 = google_compute_network.image_build[0].id
  direction               = "INGRESS"
  source_ranges           = ["35.235.240.0/20"] # Google IAP TCP forwarding.
  target_service_accounts = [var.packer_builder_vm_service_account_email]
  allow {
    protocol = "tcp"
    # Linux bake hosts expose their dedicated management SSH endpoint on 2222.
    # Keep the Windows build endpoint on 5986 and the standard SSH endpoint for
    # generic image tooling.
    ports = ["22", "2222", "5986"]
  }
  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_firewall" "image_validate_iap" {
  count         = var.enable_image_build_network ? 1 : 0
  project       = var.project_id
  name          = "${var.name_prefix}-image-validate-iap"
  network       = google_compute_network.image_build[0].id
  direction     = "INGRESS"
  source_ranges = ["35.235.240.0/20"] # Google IAP TCP forwarding.
  target_tags   = ["shifter-validation"]
  allow {
    protocol = "tcp"
    ports    = ["22", "389", "2222"]
  }
  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

# Egress (#2563). A low-precedence deny replaces the implied allow-all egress
# rule. Builders run as the role-less builder VM identity, and the image export
# worker runs as the Packer build identity. They reach OS package sources and
# Google APIs on TCP 80 and 443. Builders also reach Windows activation on
# kms.windows.googlecloud.com. Validation and SBOM scanner VMs have no service
# account, so they get no egress allow. Traffic to the metadata
# server bypasses VPC firewall rules. See ADR-004-R11 exception
# gcp-image-build-internet-egress.
#trivy:ignore:GCP-0035:exp:2027-05-29
resource "google_compute_firewall" "image_build_egress_web" {
  count                   = var.enable_image_build_network ? 1 : 0
  project                 = var.project_id
  name                    = "${var.name_prefix}-image-build-egress-web"
  network                 = google_compute_network.image_build[0].id
  direction               = "EGRESS"
  priority                = 1000
  destination_ranges      = ["0.0.0.0/0"]
  target_service_accounts = [var.packer_builder_vm_service_account_email, var.packer_build_service_account_email]
  allow {
    protocol = "tcp"
    ports    = ["80", "443"]
  }
}

resource "google_compute_firewall" "image_build_egress_windows_kms" {
  count                   = var.enable_image_build_network ? 1 : 0
  project                 = var.project_id
  name                    = "${var.name_prefix}-image-build-egress-kms"
  network                 = google_compute_network.image_build[0].id
  direction               = "EGRESS"
  priority                = 1000
  destination_ranges      = ["35.190.247.13/32"] # kms.windows.googlecloud.com
  target_service_accounts = [var.packer_builder_vm_service_account_email]
  allow {
    protocol = "tcp"
    ports    = ["1688"]
  }
}

resource "google_compute_firewall" "image_build_egress_deny_all" {
  count              = var.enable_image_build_network ? 1 : 0
  project            = var.project_id
  name               = "${var.name_prefix}-image-build-egress-deny-all"
  network            = google_compute_network.image_build[0].id
  direction          = "EGRESS"
  priority           = 65534
  destination_ranges = ["0.0.0.0/0"]
  deny {
    protocol = "all"
  }
  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
  # Create the deny only after every allow exists, so a partial apply cannot
  # block live build traffic.
  depends_on = [
    google_compute_firewall.image_build_egress_web,
    google_compute_firewall.image_build_egress_windows_kms,
  ]
}

output "image_build_network_name" {
  description = "GCP_PACKER_NETWORK and GCP_VALIDATE_NETWORK for first-project image jobs."
  value       = try(google_compute_network.image_build[0].name, "")
}

output "image_build_subnetwork_name" {
  description = "GCP_PACKER_SUBNETWORK and GCP_VALIDATE_SUBNETWORK for first-project image jobs."
  value       = try(google_compute_subnetwork.image_build[0].name, "")
}


output "image_build_network_id" {
  description = "Server-assigned numeric network ID used by protected image jobs."
  value       = try(google_compute_network.image_build[0].network_id, "")
}
