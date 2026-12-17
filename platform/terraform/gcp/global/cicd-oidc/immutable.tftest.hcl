mock_provider "google" {
  mock_data "google_storage_project_service_account" {
    defaults = {
      member = "serviceAccount:service-789@gs-project-accounts.iam.gserviceaccount.com"
    }
  }
}

variables {
  project_number               = "789"
  project_id                   = "example-project"
  environment                  = "unseen-customer"
  name_prefix                  = "cust-unseen"
  region                       = "us-central1"
  github_org                   = "example"
  github_repo                  = "product"
  github_repository_id         = "123"
  github_owner_id              = "456"
  release_evidence_bucket_name = "example-customer-evidence"
  terraform_state_bucket_name  = "example-platform-state"
  purpose_contexts = {
    build = [{
      environment           = "gcp-image-build"
      ref                   = "refs/heads/main"
      workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
      reusable_workflow_ref = ""
    }]
    validate = [{
      environment           = "gcp-image-validate"
      ref                   = "refs/heads/main"
      workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
      reusable_workflow_ref = ""
    }]
  }
}

run "immutable_repository_subjects" {
  command = plan
  module {
    source = "../../modules/cicd-oidc-identity"
  }
  assert {
    condition     = strcontains(google_iam_workload_identity_pool_provider.github[0].attribute_condition, "assertion.sub == 'repo:example@456/product@123:environment:gcp-image-build'")
    error_message = "Immutable trust must bind the reviewed owner and repository IDs."
  }
  assert {
    condition     = google_service_account_iam_member.packer_build_wif["repo:example@456/product@123:environment:gcp-image-build"].member == "principal://iam.googleapis.com/projects/789/locations/global/workloadIdentityPools/cust-unseen-github/subject/repo:example@456/product@123:environment:gcp-image-build"
    error_message = "The build binding must use the same exact immutable subject."
  }
  assert {
    condition = (
      google_service_account.packer_builder_vm[0].account_id == "custunseen-builder" &&
      google_service_account_iam_member.packer_build_act_as_builder_vm[0].service_account_id == "projects/example-project/serviceAccounts/custunseen-builder@example-project.iam.gserviceaccount.com" &&
      google_service_account_iam_member.packer_build_act_as_builder_vm[0].role == "roles/iam.serviceAccountUser" &&
      google_service_account_iam_member.packer_build_act_as_builder_vm[0].member == "serviceAccount:custunseen-packer@example-project.iam.gserviceaccount.com"
    )
    error_message = "Only the build identity may attach the role-less builder VM identity."
  }
  assert {
    condition     = alltrue([for grant in google_project_iam_member.packer_build_roles : grant.member == "serviceAccount:custunseen-packer@example-project.iam.gserviceaccount.com"])
    error_message = "The builder VM identity must hold no project role."
  }
}

run "renamed_repository_subjects" {
  command = plan
  module {
    source = "../../modules/cicd-oidc-identity"
  }
  variables {
    github_repo = "renamed-product"
    purpose_contexts = {
      validate = [{
        environment           = "gcp-image-validate"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/renamed-product/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = "example/renamed-product/.github/workflows/_packer-gcp-validate.yml@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }]
    }
  }
  assert {
    condition     = strcontains(google_iam_workload_identity_pool_provider.github[0].attribute_condition, "assertion.repository == 'example/renamed-product'")
    error_message = "Trust must bind the exact configured repository name."
  }
  assert {
    condition     = google_service_account_iam_member.validate_wif["repo:example@456/renamed-product@123:environment:gcp-image-validate"].member == "principal://iam.googleapis.com/projects/789/locations/global/workloadIdentityPools/cust-unseen-github/subject/repo:example@456/renamed-product@123:environment:gcp-image-validate"
    error_message = "The new name must use the same purpose-scoped identity."
  }
}

run "explicit_legacy_repository_subjects" {
  command = plan
  module {
    source = "../../modules/cicd-oidc-identity"
  }
  variables {
    github_subject_format = "default"
  }
  assert {
    condition     = strcontains(google_iam_workload_identity_pool_provider.github[0].attribute_condition, "assertion.sub == 'repo:example/product:environment:gcp-image-build'")
    error_message = "Explicit legacy trust must use only the selected legacy subject."
  }
  assert {
    condition     = !strcontains(google_iam_workload_identity_pool_provider.github[0].attribute_condition, "repo:example@456/product@123:")
    error_message = "Legacy mode must not admit an immutable subject through fallback."
  }
}
