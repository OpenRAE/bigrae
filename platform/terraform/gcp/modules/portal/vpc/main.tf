resource "google_compute_network" "platform" {
  name                    = "${var.name_prefix}-platform"
  project                 = var.project_id
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "gke" {
  name                     = "${var.name_prefix}-gke"
  project                  = var.project_id
  region                   = var.region
  network                  = google_compute_network.platform.id
  ip_cidr_range            = var.gke_subnet_cidr
  private_ip_google_access = true

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }

  secondary_ip_range {
    range_name    = var.gke_pods_secondary_range_name
    ip_cidr_range = var.gke_pods_cidr
  }

  secondary_ip_range {
    range_name    = var.gke_services_secondary_range_name
    ip_cidr_range = var.gke_services_cidr
  }

  secondary_ip_range {
    range_name    = var.gke_provisioner_pods_secondary_range_name
    ip_cidr_range = var.gke_provisioner_pods_cidr
  }

  # Dedicated access-workload pod range (#1711): portal + guacd pods receive
  # alias IPs from this range on the exclusive access node pool, so the per-range
  # GCE ingress firewall can scope participant SSH/RDP to just these workloads
  # instead of the broad platform pod range. Disjoint from every other range.
  secondary_ip_range {
    range_name    = var.gke_access_pods_secondary_range_name
    ip_cidr_range = var.gke_access_pods_cidr
  }
}

resource "google_compute_router" "nat" {
  name    = "${var.name_prefix}-nat"
  project = var.project_id
  region  = var.region
  network = google_compute_network.platform.id
}

resource "google_compute_address" "nat" {
  name         = "${var.name_prefix}-nat-egress"
  project      = var.project_id
  region       = var.region
  address_type = "EXTERNAL"
}

resource "google_compute_router_nat" "nat" {
  name                               = "${var.name_prefix}-nat"
  project                            = var.project_id
  region                             = var.region
  router                             = google_compute_router.nat.name
  nat_ip_allocate_option             = "MANUAL_ONLY"
  nat_ips                            = [google_compute_address.nat.self_link]
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"

  # The whole platform (GKE nodes + every pod) egresses to the PUBLIC googleapis
  # endpoints through this NAT (there is no private-googleapis DNS path in this
  # VPC). A full rollout is a thundering herd: every pod opens gRPC connections
  # to Secret Manager and other googleapis IPs at once, and crashloop churn holds
  # source ports in TIME_WAIT. The default 64 static ports/VM exhaust under that
  # burst, so connections are dropped ("tcp handshaker shutdown" / connect
  # timeouts) and the Python pods crashloop on runtime-secret fetch. Enable
  # dynamic port allocation so the NAT scales ports per VM up to max under load
  # (requires endpoint-independent mapping OFF, which is the default here).
  enable_dynamic_port_allocation = true
  min_ports_per_vm               = 64
  max_ports_per_vm               = 32768
}

resource "google_compute_firewall" "platform_deny_external_ssh_rdp" {
  name        = "${var.name_prefix}-platform-deny-external-ssh-rdp"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: SSH/RDP from 0.0.0.0/0 is never allowed into the platform VPC."
  direction   = "INGRESS"
  priority    = 900

  source_ranges = ["0.0.0.0/0"]

  deny {
    protocol = "tcp"
    ports    = ["22", "3389"]
  }
}

resource "google_compute_firewall" "platform_allow_gke_health_checks" {
  name        = "${var.name_prefix}-platform-allow-gke-health-checks"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: Google LB health-check ranges reach GKE nodes; required for backend probes."
  direction   = "INGRESS"
  priority    = 1000

  source_ranges = [
    "35.191.0.0/16",
    "130.211.0.0/22",
  ]

  target_tags = ["gke"]

  allow {
    protocol = "tcp"
    ports    = ["80", "443", "8000", "8080", "30000-32767"]
  }
}

resource "google_compute_firewall" "platform_allow_operator_admin_ssh" {
  count = length(var.operator_admin_cidrs) > 0 ? 1 : 0

  name        = "${var.name_prefix}-platform-allow-operator-admin-ssh"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: break-glass direct SSH onto GKE platform nodes from the operator-admin CIDR allowlist (not IAP)."
  direction   = "INGRESS"
  priority    = 800

  source_ranges = var.operator_admin_cidrs
  target_tags   = ["gke"]

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}

# Platform egress (#2563). A low-precedence deny replaces the implied allow-all
# egress rule. The allows below name each destination class that GKE nodes and
# pods use. Traffic to the metadata server, which includes DNS and NTP, bypasses
# VPC firewall rules.

locals {
  internal_egress_cidrs = concat(
    [
      var.gke_subnet_cidr,
      var.gke_pods_cidr,
      var.gke_services_cidr,
      var.gke_provisioner_pods_cidr,
      var.gke_access_pods_cidr,
    ],
    var.range_private_cidrs,
  )
}

# GKE nodes, pods, and services, and the peered range VPC. GKE needs all
# protocols and ports among cluster nodes and pods. Range management ports
# change per range; the range VPC ingress rules enforce them (ADR-008-R4). See
# ADR-004-R11 exception gcp-platform-internal-egress.
#trivy:ignore:GCP-0072:exp:2027-05-29
resource "google_compute_firewall" "platform_egress_internal" {
  name        = "${var.name_prefix}-platform-egress-internal"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: platform egress to its own GKE ranges and the peered range VPC."
  direction   = "EGRESS"
  priority    = 1000

  destination_ranges = local.internal_egress_cidrs

  depends_on = [google_compute_global_address.services]

  allow {
    protocol = "all"
  }
}

# Cloud SQL (PostgreSQL 5432, Cloud SQL connector 3307) and Memorystore (6379,
# TLS 6378) in the private services range.
resource "google_compute_firewall" "platform_egress_private_services" {
  name        = "${var.name_prefix}-platform-egress-private-services"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: platform egress to Cloud SQL and Memorystore on their service ports."
  direction   = "EGRESS"
  priority    = 1000

  destination_ranges = ["${google_compute_global_address.services.address}/${google_compute_global_address.services.prefix_length}"]

  allow {
    protocol = "tcp"
    ports    = ["3307", "5432", "6378", "6379"]
  }
}

resource "google_compute_firewall" "platform_egress_control_plane" {
  name        = "${var.name_prefix}-platform-egress-control-plane"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: GKE nodes reach the private control plane on TCP 443 and Konnectivity on TCP 8132."
  direction   = "EGRESS"
  priority    = 1000

  destination_ranges = [var.gke_master_ipv4_cidr]

  allow {
    protocol = "tcp"
    ports    = ["443", "8132"]
  }
}

# Public HTTPS for image pulls, Google APIs, and the CTF content-egress proxy.
# The platform NetworkPolicies limit public egress to the designated egress
# proxies (ADR-006-R3). See ADR-004-R11 exception gcp-platform-https-egress.
#trivy:ignore:GCP-0035:exp:2027-05-29
resource "google_compute_firewall" "platform_egress_https" {
  name        = "${var.name_prefix}-platform-egress-https"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: platform egress to public HTTPS only."
  direction   = "EGRESS"
  priority    = 1000

  destination_ranges = ["0.0.0.0/0"]

  allow {
    protocol = "tcp"
    ports    = ["443"]
  }
}

resource "google_compute_firewall" "platform_egress_deny_all" {
  name        = "${var.name_prefix}-platform-egress-deny-all"
  project     = var.project_id
  network     = google_compute_network.platform.name
  description = "ADR-008-R4: deny platform egress that no higher-precedence rule allows."
  direction   = "EGRESS"
  priority    = 65534

  destination_ranges = ["0.0.0.0/0"]

  deny {
    protocol = "all"
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }

  # Create the deny only after every allow exists, so a partial apply cannot
  # block live platform traffic.
  depends_on = [
    google_compute_firewall.platform_egress_internal,
    google_compute_firewall.platform_egress_private_services,
    google_compute_firewall.platform_egress_control_plane,
    google_compute_firewall.platform_egress_https,
  ]
}

resource "google_compute_global_address" "services" {
  name          = "${var.name_prefix}-services"
  project       = var.project_id
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = var.private_service_range_prefix_length
  network       = google_compute_network.platform.id

  lifecycle {
    postcondition {
      # Two IPv4 CIDRs overlap if the network addresses match at the shorter prefix.
      condition = alltrue([
        for cidr in concat(local.internal_egress_cidrs, [var.gke_master_ipv4_cidr]) :
        cidrhost("${self.address}/${min(self.prefix_length, tonumber(split("/", cidr)[1]))}", 0) !=
        cidrhost("${cidrhost(cidr, 0)}/${min(self.prefix_length, tonumber(split("/", cidr)[1]))}", 0)
      ])
      error_message = "The allocated private services CIDR overlaps a GKE or range destination."
    }
  }
}

resource "google_service_networking_connection" "services" {
  network                 = google_compute_network.platform.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.services.name]

  # The default delete call is refused while the service producer still holds
  # the peering, even after Cloud SQL and Memorystore are gone. REMOVE_PEERING
  # deletes the VPC peering itself so the platform network can then be deleted.
  # Safe only because destroy ordering removes every producer (Cloud SQL,
  # Memorystore) that depends on this connection before it is deleted.
  deletion_policy = "REMOVE_PEERING"
}

# Private Google Access DNS for the platform network. The access node pool is
# containment-isolated from public internet egress (#1711/#1295), so platform
# pods that land there (e.g. portal-web, which must sit in the access pod range to
# dial range guests - ADR-039-R9) cannot reach the PUBLIC googleapis endpoints.
# They can reach the private.googleapis.com VIP (199.36.153.8/30), and the
# platform NetworkPolicy allow-platform-google-apis-egress only permits that VIP.
# Without this zone platform pods resolve *.googleapis.com to public IPs and fail
# (Secret Manager fetch times out on the access pool). Resolve *.googleapis.com to
# the VIP so ALL platform pods use Private Google Access, matching the range VPC
# (modules/range/vpc) and the egress policy. The subnet already has
# private_ip_google_access = true; the explicit route pins the VIP to Google's
# fabric rather than the Cloud NAT default route.
resource "google_compute_route" "platform_private_googleapis" {
  name             = "${var.name_prefix}-platform-private-googleapis"
  project          = var.project_id
  network          = google_compute_network.platform.name
  description      = "Private Google Access: route the private.googleapis.com VIP over Google's internal fabric for platform pods."
  dest_range       = "199.36.153.8/30"
  next_hop_gateway = "default-internet-gateway"
  priority         = 1000
}

resource "google_dns_managed_zone" "platform_private_googleapis" {
  name        = "${var.name_prefix}-platform-googleapis"
  project     = var.project_id
  dns_name    = "googleapis.com."
  description = "Private Google Access: resolve *.googleapis.com to the private.googleapis.com VIP for platform pods."

  visibility = "private"

  private_visibility_config {
    networks {
      network_url = google_compute_network.platform.id
    }
  }
}

resource "google_dns_record_set" "platform_private_googleapis_a" {
  project      = var.project_id
  managed_zone = google_dns_managed_zone.platform_private_googleapis.name
  name         = "private.googleapis.com."
  type         = "A"
  ttl          = 300
  rrdatas      = ["199.36.153.8", "199.36.153.9", "199.36.153.10", "199.36.153.11"]
}

resource "google_dns_record_set" "platform_private_googleapis_wildcard" {
  project      = var.project_id
  managed_zone = google_dns_managed_zone.platform_private_googleapis.name
  name         = "*.googleapis.com."
  type         = "CNAME"
  ttl          = 300
  rrdatas      = ["private.googleapis.com."]
}
