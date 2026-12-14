// dc-prebaked: a PARAMETERIZED, PRE-PROMOTED Windows Server 2022 domain
// controller image. Promotion runs at bake time (not first boot) so every range
// boots an already-promoted DC with no per-range ~15-20 min promotion, which
// would otherwise dominate time-to-serve. This mirrors the standard Shifter AWS
// range approach.
//
// One template bakes MANY DC images. The domain, NetBIOS name, AD-content seed,
// and image purpose/family are variables (var.dc_domain_name, var.dc_netbios_name,
// var.dc_content_script, var.dc_image_purpose); a profile var-file in
// dc-profiles/ supplies them explicitly. See docs/dev/gcp-range-cell-deploy.md for how to bake a
// new-domain DC.
//
// Captured UN-SYSPREPPED on purpose: GCESysprep cannot generalize a promoted DC.
// WinRM is bootstrapped on the built-in Administrator (locals.pkr.hcl
// winrm_https_bootstrap_dc_ps1) so the connection survives the promotion reboot
// (the built-in Administrator becomes the domain Administrator, same password).
// virtio-win drivers and the UEFI fallback bootloader are staged so the same
// image also boots on GDC VM Runtime (GDC binds a virtio NIC and boots OVMF with
// empty NVRAM); both are harmless on GCE.
source "googlecompute" "dc-prebaked" {
  project_id              = var.project_id
  zone                    = var.zone
  machine_type            = var.machine_type
  source_image_family     = "windows-2022"
  source_image_project_id = ["windows-cloud"]
  disk_size               = 100

  communicator   = "winrm"
  winrm_username = "Administrator"
  winrm_password = var.winrm_bootstrap_password
  // Packer verifies the per-build certificate (scripts/bake/winrm-tls.sh).
  winrm_use_ssl  = true
  winrm_use_ntlm = true
  winrm_timeout  = "30m"

  network    = var.network
  subnetwork = var.subnetwork
  // The builder VM runs as a service account with no IAM role (#3063), so a
  // metadata-server token reaches no Google Cloud resource. The image-build
  // firewall rules select builder VMs by this identity.
  service_account_email = var.builder_service_account_email
  scopes                = ["https://www.googleapis.com/auth/userinfo.email"]

  // WinRM always goes through IAP: Packer dials "localhost", the name in the
  // per-build certificate. The builder has no external IP.
  use_internal_ip  = true
  omit_external_ip = true
  use_iap          = true

  metadata = {
    windows-startup-script-ps1 = var.winrm_tls_pfx != "" ? local.winrm_https_bootstrap_dc_ps1 : file("winrm_tls_pfx is required for Windows builds")
    // Stop the GCE guest agent from resetting the built-in Administrator
    // password that the bootstrap sets (and that packer reconnects with after
    // the promotion reboot). Without this the agent races the bootstrap and
    // WinRM auth fails.
    disable-account-manager = "true"
  }

  // A run that does not publish deletes this VM, its disk (Packer names the disk
  // after the VM), and the image with its build-run label (#2747).
  instance_name = "packer-${var.build_id}"

  image_name        = "${var.image_prefix}-${var.dc_image_purpose}-dc-{{timestamp}}"
  image_family      = "${var.image_prefix}-${var.dc_image_purpose}-dc"
  image_description = "Pre-promoted ${var.dc_domain_name} DC (${var.dc_image_purpose}) with AD content baked in (GCE, un-sysprepped)"
  image_labels = {
    project         = "shifter"
    managed-by      = "packer"
    image-type      = "${var.dc_image_purpose}-dc"
    source-revision = var.source_revision
    build-run       = var.build_id
  }
}

build {
  sources = ["source.googlecompute.dc-prebaked"]

  // Base system configuration (RDP, firewall, WinRM) in the dc role.
  provisioner "powershell" {
    environment_vars = ["PACKER_ROLE=dc"]
    script           = "../scripts/windows/base.ps1"
  }

  // Upload the verified-download helper that the next script loads and deletes.
  provisioner "file" {
    source      = "../scripts/windows/verified-download.ps1"
    destination = "C:\\Windows\\Temp\\verified-download.ps1"
  }

  // OpenSSH (harmless; useful for operator access to the DC).
  provisioner "powershell" {
    elevated_user     = "Administrator"
    elevated_password = var.winrm_bootstrap_password
    environment_vars  = ["PACKER_ROLE=dc"]
    script            = "../scripts/windows/services.ps1"
  }

  // Upload the verified-download helper that the next script loads and deletes.
  provisioner "file" {
    source      = "../scripts/windows/verified-download.ps1"
    destination = "C:\\Windows\\Temp\\verified-download.ps1"
  }

  // Stage upstream virtio-win drivers so the image also binds GDC's virtio NIC.
  provisioner "powershell" {
    script = "scripts/dc-prebaked/install-virtio.ps1"
  }

  // Stage the AD content seed for finalize.ps1 to run post-promotion.
  provisioner "powershell" {
    inline = ["New-Item -ItemType Directory -Force -Path C:\\shifter-build | Out-Null"]
  }
  provisioner "file" {
    source      = var.dc_content_script
    destination = "C:\\shifter-build\\content-seed.ps1"
  }

  // Install AD DS/DNS, disable firewall, and Install-ADDSForest for the profile's
  // domain with the reboot deferred to the windows-restart below.
  provisioner "powershell" {
    environment_vars = [
      "DC_DOMAIN_NAME=${var.dc_domain_name}",
      "DC_NETBIOS_NAME=${var.dc_netbios_name}",
      "DC_DNS_FORWARDER=8.8.8.8",
      // Build-only DSRM secret, generated per build and injected as a sensitive
      // var (never committed). promote-bake.ps1 refuses to promote without it.
      "DC_DSRM_PASSWORD=${var.dc_dsrm_password}",
    ]
    script = "../scripts/dc-prebaked/promote-bake.ps1"
  }

  // Apply the deferred promotion reboot; packer reconnects over WinRM as the
  // domain Administrator once the DC is back up.
  provisioner "windows-restart" {
    restart_timeout = "20m"
  }

  // MUST BE LAST — post-reboot: wait for AD DS, seed the AD content
  // (dc_content_script), then strip build transcripts and the staged AD-content
  // seed before capture. Cleanup runs inside finalize.ps1 (not a separate
  // provisioner) because the content seed resets the Administrator password, so
  // a later provisioner could not reconnect over WinRM.
  provisioner "powershell" {
    elevated_user     = "Administrator"
    elevated_password = var.winrm_bootstrap_password
    // A content seed may intentionally rotate the built-in Administrator
    // password. The elevated scheduled task still runs finalize.ps1 through
    // its fail-closed cleanup, but Windows reports 16001 when Packer queries
    // the completed task with the superseded credential.
    valid_exit_codes = [0, 16001]
    script           = "scripts/dc-prebaked/finalize.ps1"
  }

  post-processor "manifest" {
    output     = "dc-prebaked-manifest.json"
    strip_path = true
  }
}
