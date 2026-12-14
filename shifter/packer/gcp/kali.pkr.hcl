// Kali Linux Rolling GCE image (kali-linux-headless, sshpass, Caldera, Claude
// Code). GCP has NO public Kali image project (the AWS path uses an AWS
// Marketplace product code), and the official Kali genericcloud disk is not
// GCE-bootable (no Google guest environment -> no metadata SSH, no network), so
// this builder instead starts from the GCE-native debian-12 base and converts
// it to Kali Rolling in its first provisioning script
// (../scripts/kali/gce-debian-to-kali.sh). No imported base image is required.
source "googlecompute" "kali" {
  project_id   = var.project_id
  zone         = var.zone
  machine_type = var.machine_type
  // Build Kali on Google's debian-12 GCE base rather than importing the
  // official Kali genericcloud disk: that disk has no Google guest environment
  // (no metadata SSH-key injection, no GCE network setup), so packer can never
  // connect to it. The debian-12 image is GCE-native, and the first provisioning
  // script (gce-debian-to-kali.sh) converts it to Kali Rolling in place while
  // re-asserting the guest agent, so the captured image stays GCE-bootable.
  source_image_family     = "debian-12"
  source_image_project_id = ["debian-cloud"]
  ssh_username            = "packer"

  // The conversion full-upgrades the base into Kali Rolling and then layers the
  // kali-linux-headless metapackage, Caldera and Claude Code on top, so size the
  // boot disk well above the debian-12 base (10 GB) with install headroom.
  disk_size = 40

  // state_timeout also bounds the wait for GCE to register the captured image.
  // The default of 5m is too short for the full Kali disk, so the build fails
  // after provisioning completes (#2734).
  state_timeout = "30m"

  network    = var.network
  subnetwork = var.subnetwork
  // The builder VM runs as a service account with no IAM role (#3063), so a
  // metadata-server token reaches no Google Cloud resource. The image-build
  // firewall rules select builder VMs by this identity.
  service_account_email = var.builder_service_account_email
  scopes                = ["https://www.googleapis.com/auth/userinfo.email"]

  use_internal_ip  = var.use_internal_ip
  omit_external_ip = var.use_internal_ip
  use_iap          = var.use_internal_ip

  // A run that does not publish deletes this VM, its disk (Packer names the disk
  // after the VM), and the image with its build-run label (#2747).
  instance_name = "packer-${var.build_id}"

  image_name        = "${var.image_prefix}-kali-{{timestamp}}"
  image_family      = "${var.image_prefix}-kali"
  image_description = "Kali Linux Rolling with kali-linux-headless, sshpass, Caldera, Claude Code (GCE)"
  image_labels = {
    project         = "shifter"
    managed-by      = "packer"
    image-type      = "kali"
    source-revision = var.source_revision
    build-run       = var.build_id
  }
}

build {
  sources = ["source.googlecompute.kali"]

  // The download helper that the scripts below source, and the hash locks for
  // Caldera's Python packages: each download is kept only when its pin matches.
  provisioner "file" {
    source      = "../scripts/common/verified-fetch.sh"
    destination = "/tmp/shifter-verified-fetch.sh"
  }
  provisioner "file" {
    source      = "../scripts/kali/caldera-requirements.lock"
    destination = "/tmp/caldera-requirements.lock"
  }
  provisioner "file" {
    source      = "../scripts/kali/caldera-build-requirements.lock"
    destination = "/tmp/caldera-build-requirements.lock"
  }

  provisioner "shell" {
    scripts = [
      "../scripts/kali/gce-debian-to-kali.sh",
      "../scripts/kali/base.sh",
      "../scripts/kali/tools.sh",
      "../scripts/kali/caldera.sh",
      "../scripts/common/claude-autostart-install.sh",
      "../scripts/kali/claude-code.sh",
      "../scripts/common/cleanup.sh",
      # GCP-only: force cloud-init's NoCloud datasource so GDC VM Runtime
      # guests consume the range userData. Runs last (after cleanup) so it is
      # the final state captured into the image.
      "scripts/gdc-cloudinit-datasource.sh",
    ]
    execute_command = "sudo -S bash -c '{{ .Vars }} {{ .Path }}'"
  }

  post-processor "manifest" {
    output     = "kali-manifest.json"
    strip_path = true
  }
}
