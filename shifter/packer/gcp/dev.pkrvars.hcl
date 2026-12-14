// Dev environment GCE Packer variables.
//
// Fill in your target project's IDs before running a build. See
// docs/dev/deploy-secrets.md ("GCP Packer image builds"). Do NOT commit a real
// winrm_bootstrap_password or any secret here — those are injected with -var at
// build time by the CI workflow.

project_id                    = "shifter-dev-xxxxxxxx"
zone                          = "us-central1-a"
network                       = "default"
subnetwork                    = "default"
builder_service_account_email = "shifterdev-builder@shifter-dev-xxxxxxxx.iam.gserviceaccount.com"
image_prefix                  = "shifter"
source_revision               = "0000000000000000000000000000000000000000"
build_id                      = "0-1"
machine_type                  = "e2-standard-2"
use_internal_ip               = false
