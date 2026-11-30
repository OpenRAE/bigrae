# Image-build network egress contract (#2563).
#
# Proves that a lowest-precedence deny replaces the implied allow-all egress
# rule, that only the Packer build identity gets public egress, and that the
# public ports are TCP 80 and 443 plus Windows activation.
#
# Credential-free: mock_provider synthesizes the google provider. Run with:
#   terraform -chdir=platform/terraform/gcp/modules/image-build-network test

mock_provider "google" {}

variables {
  project_id                         = "shifter-test"
  region                             = "us-central1"
  name_prefix                        = "shifter-test"
  packer_build_service_account_email = "packer@shifter-test.iam.gserviceaccount.com"
  enable_image_build_network         = true
}

run "image_build_egress_is_scoped" {
  command = plan

  assert {
    condition = (
      google_compute_firewall.image_build_egress_deny_all[0].priority == 65534
      && google_compute_firewall.image_build_egress_deny_all[0].destination_ranges == toset(["0.0.0.0/0"])
      && one(google_compute_firewall.image_build_egress_deny_all[0].deny).protocol == "all"
      && google_compute_firewall.image_build_egress_deny_all[0].target_service_accounts == null
      && google_compute_firewall.image_build_egress_deny_all[0].target_tags == null
    )
    error_message = "A lowest-precedence deny-all egress rule must apply to every VM in the image-build network."
  }

  assert {
    condition = (
      google_compute_firewall.image_build_egress_web[0].target_service_accounts == toset(["packer@shifter-test.iam.gserviceaccount.com"])
      && one(google_compute_firewall.image_build_egress_web[0].allow).ports == tolist(["80", "443"])
    )
    error_message = "Only the Packer build identity may reach public TCP 80 and 443."
  }

  assert {
    condition = (
      google_compute_firewall.image_build_egress_windows_kms[0].target_service_accounts == toset(["packer@shifter-test.iam.gserviceaccount.com"])
      && google_compute_firewall.image_build_egress_windows_kms[0].destination_ranges == toset(["35.190.247.13/32"])
      && one(google_compute_firewall.image_build_egress_windows_kms[0].allow).ports == tolist(["1688"])
    )
    error_message = "Windows activation egress must reach only kms.windows.googlecloud.com on TCP 1688 from the Packer build identity."
  }

  assert {
    condition = alltrue([
      for rule in [
        google_compute_firewall.image_build_egress_web[0],
        google_compute_firewall.image_build_egress_windows_kms[0],
      ] : rule.priority < google_compute_firewall.image_build_egress_deny_all[0].priority
    ])
    error_message = "Every egress allow must take precedence over the deny-all rule."
  }
}

run "disabled_network_creates_no_rules" {
  command = plan

  variables {
    enable_image_build_network = false
  }

  assert {
    condition = (
      length(google_compute_firewall.image_build_egress_web) == 0
      && length(google_compute_firewall.image_build_egress_deny_all) == 0
    )
    error_message = "A disabled image-build network must create no egress rules."
  }
}
