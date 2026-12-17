# Image-build network egress contract (#2563).
#
# Proves that a lowest-precedence deny replaces the implied allow-all egress
# rule, that only the builder VM and Packer build identities get public egress,
# and that the public ports are TCP 80 and 443 plus builder Windows activation.
#
# Credential-free: mock_provider synthesizes the google provider. Run with:
#   terraform -chdir=platform/terraform/gcp/modules/image-build-network test

mock_provider "google" {}

variables {
  project_id                              = "shifter-test"
  region                                  = "us-central1"
  name_prefix                             = "shifter-test"
  packer_build_service_account_email      = "packer@shifter-test.iam.gserviceaccount.com"
  packer_builder_vm_service_account_email = "builder@shifter-test.iam.gserviceaccount.com"
  enable_image_build_network              = true
}

run "image_build_egress_is_scoped" {
  command = plan

  override_resource {
    target          = google_compute_network.image_build[0]
    override_during = plan
    values          = { id = "projects/shifter-test/global/networks/shifter-test-image-build" }
  }

  assert {
    condition = alltrue([
      for rule in [
        google_compute_firewall.image_build_egress_web[0],
        google_compute_firewall.image_build_egress_windows_kms[0],
        google_compute_firewall.image_build_egress_deny_all[0],
        ] : (
        rule.project == var.project_id
        && rule.network == google_compute_network.image_build[0].id
        && rule.direction == "EGRESS"
        && rule.target_tags == null
      )
    ])
    error_message = "Every egress rule must apply to the owning network and intended targets."
  }

  assert {
    condition     = one(google_compute_firewall.image_build_egress_deny_all[0].log_config).metadata == "INCLUDE_ALL_METADATA"
    error_message = "The default egress deny must log denied connections."
  }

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
      google_compute_firewall.image_build_egress_web[0].target_service_accounts == toset(["builder@shifter-test.iam.gserviceaccount.com", "packer@shifter-test.iam.gserviceaccount.com"])
      && google_compute_firewall.image_build_egress_web[0].destination_ranges == toset(["0.0.0.0/0"])
      && one(google_compute_firewall.image_build_egress_web[0].allow).protocol == "tcp"
      && one(google_compute_firewall.image_build_egress_web[0].allow).ports == tolist(["80", "443"])
    )
    error_message = "Only the builder VM and Packer build identities may reach public TCP 80 and 443."
  }

  assert {
    condition = (
      google_compute_firewall.image_build_egress_windows_kms[0].target_service_accounts == toset(["builder@shifter-test.iam.gserviceaccount.com"])
      && google_compute_firewall.image_build_egress_windows_kms[0].destination_ranges == toset(["35.190.247.13/32"])
      && one(google_compute_firewall.image_build_egress_windows_kms[0].allow).protocol == "tcp"
      && one(google_compute_firewall.image_build_egress_windows_kms[0].allow).ports == tolist(["1688"])
    )
    error_message = "Windows activation egress must reach only kms.windows.googlecloud.com on TCP 1688 from the builder VM identity."
  }

  assert {
    condition = alltrue([
      for rule in [
        google_compute_firewall.image_build_egress_web[0],
        google_compute_firewall.image_build_egress_windows_kms[0],
      ] : rule.priority == 1000
    ])
    error_message = "Every egress allow must take precedence over the deny-all rule."
  }
}

run "disabled_network_creates_no_rules" {
  command = plan

  variables {
    enable_image_build_network              = false
    packer_build_service_account_email      = null
    packer_builder_vm_service_account_email = null
  }

  assert {
    condition = (
      length(google_compute_firewall.image_build_egress_web) == 0
      && length(google_compute_firewall.image_build_egress_windows_kms) == 0
      && length(google_compute_firewall.image_build_egress_deny_all) == 0
    )
    error_message = "A disabled image-build network must create no egress rules."
  }
}

run "enabled_network_rejects_missing_builder" {
  command   = plan
  parallel  = true
  state_key = "enabled_network_rejects_missing_builder"

  variables {
    packer_build_service_account_email = null
  }

  expect_failures = [google_compute_network.image_build]
}

run "enabled_network_rejects_blank_builder" {
  command   = plan
  parallel  = true
  state_key = "enabled_network_rejects_blank_builder"

  variables {
    packer_build_service_account_email = " "
  }

  expect_failures = [google_compute_network.image_build]
}

run "enabled_network_rejects_malformed_builder" {
  command   = plan
  parallel  = true
  state_key = "enabled_network_rejects_malformed_builder"

  variables {
    packer_build_service_account_email = "not-a-service-account"
  }

  expect_failures = [google_compute_network.image_build]
}

run "enabled_network_rejects_foreign_builder" {
  command   = plan
  parallel  = true
  state_key = "enabled_network_rejects_foreign_builder"

  variables {
    packer_build_service_account_email = "packer@other-project.iam.gserviceaccount.com"
  }

  expect_failures = [google_compute_network.image_build]
}

run "builder_vm_identity_alone_gets_iap_ingress" {
  command = plan

  override_resource {
    target          = google_compute_network.image_build[0]
    override_during = plan
    values          = { id = "projects/shifter-test/global/networks/shifter-test-image-build" }
  }

  assert {
    condition = (
      google_compute_firewall.image_build_iap[0].target_service_accounts == toset(["builder@shifter-test.iam.gserviceaccount.com"])
      && google_compute_firewall.image_build_iap[0].source_ranges == toset(["35.235.240.0/20"])
    )
    error_message = "Only builder VMs may receive IAP management ingress."
  }
}

run "enabled_network_rejects_missing_builder_vm" {
  command   = plan
  parallel  = true
  state_key = "enabled_network_rejects_missing_builder_vm"

  variables {
    packer_builder_vm_service_account_email = null
  }

  expect_failures = [google_compute_network.image_build]
}

run "enabled_network_rejects_foreign_builder_vm" {
  command   = plan
  parallel  = true
  state_key = "enabled_network_rejects_foreign_builder_vm"

  variables {
    packer_builder_vm_service_account_email = "builder@other-project.iam.gserviceaccount.com"
  }

  expect_failures = [google_compute_network.image_build]
}

run "enabled_network_rejects_build_identity_as_builder_vm" {
  command   = plan
  parallel  = true
  state_key = "enabled_network_rejects_build_identity_as_builder_vm"

  variables {
    packer_builder_vm_service_account_email = "packer@shifter-test.iam.gserviceaccount.com"
  }

  expect_failures = [google_compute_network.image_build]
}
