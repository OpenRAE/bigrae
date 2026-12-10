# Portal VPC private-services-access teardown contract test.
#
# Proves the Service Networking connection uses deletion_policy REMOVE_PEERING.
# Without it, `terraform destroy` fails on the connection with "Producer
# services (e.g. CloudSQL, Cloud Memstore, etc.) are still using this
# connection" even after Cloud SQL and Memorystore are deleted, and the
# platform network cannot be removed. ABANDON is not an acceptable substitute:
# it leaves the peering in place, which still blocks deleting the network.
#
# Credential-free: mock_provider synthesizes the google provider; `command =
# plan` is sufficient because deletion_policy is a configuration-known value.
# Run with:
#   terraform -chdir=platform/terraform/gcp/modules/portal/vpc test

mock_provider "google" {}

variables {
  project_id                                = "shifter-test"
  region                                    = "us-central1"
  name_prefix                               = "shifter-test"
  gke_subnet_cidr                           = "10.0.0.0/20"
  gke_pods_cidr                             = "10.4.0.0/14"
  gke_services_cidr                         = "10.8.0.0/20"
  gke_provisioner_pods_cidr                 = "10.40.0.0/20"
  gke_pods_secondary_range_name             = "pods"
  gke_services_secondary_range_name         = "services"
  gke_provisioner_pods_secondary_range_name = "provisioner-pods"
  gke_access_pods_cidr                      = "10.48.0.0/20"
  gke_access_pods_secondary_range_name      = "access-pods"
  private_service_range_prefix_length       = 16
  operator_admin_cidrs                      = []
  gke_master_ipv4_cidr                      = "172.16.0.0/28"
  range_private_cidrs                       = ["10.50.0.0/16", "10.49.0.0/24"]
}

run "service_networking_connection_removes_peering_on_destroy" {
  command = plan

  assert {
    condition = alltrue([
      for rule in [
        google_compute_firewall.platform_egress_internal,
        google_compute_firewall.platform_egress_private_services,
        google_compute_firewall.platform_egress_control_plane,
        google_compute_firewall.platform_egress_https,
        google_compute_firewall.platform_egress_deny_all,
        ] : (
        rule.project == var.project_id
        && rule.network == google_compute_network.platform.name
        && rule.direction == "EGRESS"
        && rule.target_tags == null
        && rule.target_service_accounts == null
      )
    ])
    error_message = "Every egress rule must apply to the owning network and intended targets."
  }

  assert {
    condition     = one(google_compute_firewall.platform_egress_deny_all.log_config).metadata == "INCLUDE_ALL_METADATA"
    error_message = "The default egress deny must log denied connections."
  }

  assert {
    condition     = google_service_networking_connection.services.deletion_policy == "REMOVE_PEERING"
    error_message = "The private-services-access connection must use deletion_policy REMOVE_PEERING so destroy releases the producer-held peering and the platform network can be deleted."
  }
}

# Platform egress contract (#2563). The deny rule replaces the implied allow-all
# egress rule. Public egress is TCP 443 only. The control plane gets TCP 443 and
# Konnectivity TCP 8132. Every private destination is a deployment CIDR, and
# private services get only their service ports.
run "platform_egress_is_least_privilege" {
  command = plan

  override_resource {
    target          = google_compute_global_address.services
    override_during = plan
    values = {
      address       = "10.60.0.0"
      prefix_length = 16
    }
  }

  assert {
    condition = (
      google_compute_firewall.platform_egress_deny_all.priority == 65534
      && google_compute_firewall.platform_egress_deny_all.destination_ranges == toset(["0.0.0.0/0"])
      && one(google_compute_firewall.platform_egress_deny_all.deny).protocol == "all"
    )
    error_message = "A lowest-precedence deny-all egress rule must replace the implied allow-all egress rule."
  }

  assert {
    condition = (
      google_compute_firewall.platform_egress_https.destination_ranges == toset(["0.0.0.0/0"])
      && one(google_compute_firewall.platform_egress_https.allow).protocol == "tcp"
      && one(google_compute_firewall.platform_egress_https.allow).ports == tolist(["443"])
    )
    error_message = "Public platform egress must be TCP 443 only."
  }

  assert {
    condition = (
      google_compute_firewall.platform_egress_control_plane.destination_ranges == toset(["172.16.0.0/28"])
      && one(google_compute_firewall.platform_egress_control_plane.allow).protocol == "tcp"
      && one(google_compute_firewall.platform_egress_control_plane.allow).ports == tolist(["443", "8132"])
    )
    error_message = "Nodes must reach only the GKE control-plane CIDR on TCP 443 and 8132."
  }

  assert {
    condition = (
      one(google_compute_firewall.platform_egress_internal.allow).protocol == "all"
      && google_compute_firewall.platform_egress_internal.destination_ranges == toset([
        "10.0.0.0/20", "10.4.0.0/14", "10.8.0.0/20", "10.40.0.0/20", "10.48.0.0/20",
        "10.50.0.0/16", "10.49.0.0/24",
      ])
    )
    error_message = "All-port platform egress must name only the GKE and range CIDRs."
  }

  assert {
    condition = (
      google_compute_firewall.platform_egress_private_services.destination_ranges == toset(["10.60.0.0/16"])
      && one(google_compute_firewall.platform_egress_private_services.allow).protocol == "tcp"
      && one(google_compute_firewall.platform_egress_private_services.allow).ports == tolist(["3307", "5432", "6378", "6379"])
    )
    error_message = "Private-service egress must be the Cloud SQL and Memorystore ports only."
  }

  assert {
    condition = alltrue([
      for rule in [
        google_compute_firewall.platform_egress_internal,
        google_compute_firewall.platform_egress_private_services,
        google_compute_firewall.platform_egress_control_plane,
        google_compute_firewall.platform_egress_https,
      ] : rule.priority == 1000
    ])
    error_message = "Every egress allow must take precedence over the deny-all rule."
  }
}

run "control_plane_rejects_noncanonical_cidr" {
  command   = plan
  parallel  = true
  state_key = "control_plane_rejects_noncanonical_cidr"

  variables {
    gke_master_ipv4_cidr = "172.16.0.1/28"
  }

  expect_failures = [var.gke_master_ipv4_cidr]
}

run "range_destinations_reject_ipv4_world" {
  command   = plan
  parallel  = true
  state_key = "range_destinations_reject_ipv4_world"

  variables {
    range_private_cidrs = ["0.0.0.0/0", "10.49.0.0/24"]
  }

  expect_failures = [var.range_private_cidrs]
}

run "range_destinations_reject_duplicate_cidrs" {
  command   = plan
  parallel  = true
  state_key = "range_destinations_reject_duplicate_cidrs"

  variables {
    range_private_cidrs = ["10.50.0.0/16", "10.50.0.0/16"]
  }

  expect_failures = [var.range_private_cidrs]
}

run "private_service_allocation_rejects_overlap" {
  command   = plan
  parallel  = true
  state_key = "private_service_allocation_rejects_overlap"

  override_resource {
    target          = google_compute_global_address.services
    override_during = plan
    values = {
      address       = "10.50.0.0"
      prefix_length = 16
    }
  }

  expect_failures = [google_compute_global_address.services]
}
