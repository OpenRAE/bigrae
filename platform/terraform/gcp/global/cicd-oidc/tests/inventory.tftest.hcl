mock_provider "google" {
  mock_data "google_storage_project_service_account" {
    defaults = {
      member = "serviceAccount:service-789@gs-project-accounts.iam.gserviceaccount.com"
    }
  }
}

run "renamed_canonical_reusable_workflow" {
  command = plan
  variables {
    github_org  = "example-org"
    github_repo = "example-repo"
    purpose_contexts = {
      build = [{
        environment           = "gcp-image-build"
        ref                   = "refs/heads/main"
        workflow_ref          = "example-org/example-repo/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
      validate = [{
        environment           = "gcp-image-validate"
        ref                   = "refs/heads/main"
        workflow_ref          = "example-org/example-repo/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = "example-org/example-repo/.github/workflows/_packer-gcp-validate.yml@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }]
    }
  }
}

run "foreign_reusable_workflow_rejected" {
  command = plan
  variables {
    purpose_contexts = {
      validate = [{
        environment           = "gcp-image-validate"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = "example/foreign/.github/workflows/_packer-gcp-validate.yml@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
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
  }
}

run "build_only_project" {
  command = plan

  assert {
    condition     = output.packer_validate_service_account_email == null && output.deploy_service_account_email == null && output.destroy_service_account_email == null && output.release_scan_service_account_email == null
    error_message = "A build-only federation root must not enable validation or lifecycle identities."
  }
}

run "overlapping_purpose_subjects" {
  command = plan
  variables {
    purpose_contexts = {
      build = [{
        environment           = "shared"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
      validate = [{
        environment           = "shared"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
}

run "all_supported_image_purposes_first_plan" {
  command = plan
  variables {
    purpose_contexts = {
      for purpose, environment in {
        build = "gcp-image-build", validate = "gcp-image-validate"
        } : purpose => [{
          environment           = environment
          ref                   = "refs/heads/main"
          workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
          reusable_workflow_ref = ""
      }]
    }
  }
}

run "case_insensitive_environment_ownership" {
  command = plan
  variables {
    purpose_contexts = {
      build = [{
        environment           = "Shared"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
      validate = [{
        environment           = "shared"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
}

run "unprotected_image_branch_rejected" {
  command = plan
  variables {
    purpose_contexts = {
      build = [{
        environment           = "gcp-image-build"
        ref                   = "refs/heads/feature"
        workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@refs/heads/feature"
        reusable_workflow_ref = ""
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
}

run "retired_deploy_purpose_rejected" {
  command = plan
  variables {
    purpose_contexts = {
      deploy = [{
        environment           = "customer-deploy"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/deploy.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
}

run "retired_release_scan_purpose_rejected" {
  command = plan
  variables {
    purpose_contexts = {
      release_scan = [{
        environment           = "customer-scan"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/deploy.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
}

run "retired_destroy_purpose_rejected" {
  command = plan
  variables {
    purpose_contexts = {
      destroy = [{
        environment           = "customer-destroy"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/gcp-dev-destroy.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
}

run "retired_promote_purpose_rejected" {
  command = plan
  variables {
    purpose_contexts = {
      promote = [{
        environment           = "gcp-promote-prod"
        ref                   = "refs/heads/main"
        workflow_ref          = "example/product/.github/workflows/packer-gcp-promote.yml@refs/heads/main"
        reusable_workflow_ref = ""
      }]
    }
  }
  expect_failures = [var.purpose_contexts]
}

# A developer build project (#2668): only the build and validate purposes, both
# bound to packer-gcp.yml (validation runs in the workflow that it calls), with
# the image network and the export storage and no platform resources.
run "developer_build_project" {
  command = plan
  variables {
    enable_image_build_network  = true
    enable_image_export_storage = true
    purpose_contexts = {
      for purpose, environment in { build = "gcp-image-build", validate = "gcp-image-validate" } : purpose => [
        for ref in ["refs/heads/dev", "refs/heads/main"] : {
          environment           = environment
          ref                   = ref
          workflow_ref          = "example/product/.github/workflows/packer-gcp.yml@${ref}"
          reusable_workflow_ref = ""
        }
      ]
    }
  }

  assert {
    condition     = output.image_export_bucket_name == "example-project-cust-unseen-image-export"
    error_message = "A build project must expose its export staging bucket."
  }
  assert {
    condition     = output.deploy_service_account_email == null && output.destroy_service_account_email == null && output.release_scan_service_account_email == null
    error_message = "A build project must not create lifecycle identities."
  }
}
