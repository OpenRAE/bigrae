# GCP runner network egress contract (#2563).
#
# Proves that a lowest-precedence deny replaces the implied allow-all egress
# rule and that public runner egress is TCP 80 and 443 only.
#
# Credential-free: mock_provider synthesizes the google provider. Run with:
#   terraform -chdir=platform/terraform/gcp/modules/github-runner-network test

mock_provider "google" {}

variables {
  project_id                   = "shifter-test"
  region                       = "us-central1"
  name_prefix                  = "shifter-test"
  runner_subnet_cidr           = "10.90.0.0/24"
  runner_service_account_email = "runner@shifter-test.iam.gserviceaccount.com"
}

run "runner_egress_is_web_only" {
  command = plan

  assert {
    condition = alltrue([
      for rule in [
        google_compute_firewall.runner_egress_web,
        google_compute_firewall.runner_egress_deny_all,
        ] : (
        rule.project == var.project_id
        && rule.network == google_compute_network.runner.name
        && rule.direction == "EGRESS"
        && rule.target_tags == null
        && rule.target_service_accounts == null
      )
    ])
    error_message = "Every egress rule must apply to the owning network and intended targets."
  }

  assert {
    condition     = one(google_compute_firewall.runner_egress_deny_all.log_config).metadata == "INCLUDE_ALL_METADATA"
    error_message = "The default egress deny must log denied connections."
  }

  assert {
    condition = (
      google_compute_firewall.runner_egress_deny_all.priority == 65534
      && google_compute_firewall.runner_egress_deny_all.destination_ranges == toset(["0.0.0.0/0"])
      && one(google_compute_firewall.runner_egress_deny_all.deny).protocol == "all"
    )
    error_message = "A lowest-precedence deny-all egress rule must replace the implied allow-all egress rule."
  }

  assert {
    condition = (
      google_compute_firewall.runner_egress_web.priority == 1000
      && google_compute_firewall.runner_egress_web.destination_ranges == toset(["0.0.0.0/0"])
      && one(google_compute_firewall.runner_egress_web.allow).protocol == "tcp"
      && one(google_compute_firewall.runner_egress_web.allow).ports == tolist(["80", "443"])
    )
    error_message = "Public runner egress must be TCP 80 and 443 only, above the deny-all rule."
  }
}
