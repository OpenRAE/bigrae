# Identity Platform function build identity contract (#3033).
#
# Proves that Cloud Build builds the beforeCreate function as a dedicated build
# service account, that the project default compute service account gets no
# grant, and that the deploy service account gets actAs on the build account
# only.
#
# Credential-free: mock providers synthesize google and archive. Run with:
#   terraform -chdir=platform/terraform/gcp/modules/portal/identity-platform test

mock_provider "google" {
  mock_resource "google_service_account" {
    defaults = {
      email = "shiftertest-idp-build@shifter-test.iam.gserviceaccount.com"
      id    = "projects/shifter-test/serviceAccounts/shiftertest-idp-build@shifter-test.iam.gserviceaccount.com"
      name  = "projects/shifter-test/serviceAccounts/shiftertest-idp-build@shifter-test.iam.gserviceaccount.com"
    }
  }
}

mock_provider "archive" {}

variables {
  project_id                        = "shifter-test"
  region                            = "us-central1"
  name_prefix                       = "shifter-test"
  identity_authorized_domains       = ["example.com"]
  identity_allowed_email_domain     = "example.com"
  identity_allowed_emails           = []
  assets_bucket_name                = "shifter-test-assets"
  enable_identity_blocking_function = true
  deploy_service_account_email      = "deploy@shifter-test.iam.gserviceaccount.com"
}

run "function_builds_as_dedicated_account" {
  command = apply

  assert {
    condition     = google_cloudfunctions_function.identity_platform_before_create[0].build_service_account == google_service_account.identity_function_build[0].id
    error_message = "The beforeCreate function must build as the dedicated build service account."
  }

  assert {
    condition = alltrue([
      for binding in google_project_iam_member.identity_function_build :
      binding.member == "serviceAccount:shiftertest-idp-build@shifter-test.iam.gserviceaccount.com"
    ])
    error_message = "Project roles for the function build must go to the dedicated build service account only."
  }

  assert {
    condition = toset([for binding in google_project_iam_member.identity_function_build : binding.role]) == toset([
      "roles/artifactregistry.writer",
      "roles/logging.logWriter",
      "roles/storage.objectViewer",
    ])
    error_message = "The build service account must hold only the documented build roles."
  }

  assert {
    condition = (
      google_service_account_iam_member.deploy_act_as_identity_function_build[0].role == "roles/iam.serviceAccountUser"
      && google_service_account_iam_member.deploy_act_as_identity_function_build[0].member == "serviceAccount:deploy@shifter-test.iam.gserviceaccount.com"
    )
    error_message = "The deploy service account must get actAs on the build service account only."
  }
}

run "disabled_function_creates_no_build_identity" {
  command = plan

  variables {
    enable_identity_blocking_function = false
  }

  assert {
    condition = (
      length(google_service_account.identity_function_build) == 0
      && length(google_project_iam_member.identity_function_build) == 0
      && length(google_service_account_iam_member.deploy_act_as_identity_function_build) == 0
    )
    error_message = "A disabled blocking function must create no build identity or grants."
  }
}
