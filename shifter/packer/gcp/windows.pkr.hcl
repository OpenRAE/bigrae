// Windows Server 2022 victim GCE image (XAMPP, IIS, OpenSSH, Claude Code).
//
// The googlecompute builder has no auto-generated Windows password (unlike the
// AWS builder's build.Password), so a transient local admin `packer_user` is
// created by the startup-script metadata using var.winrm_bootstrap_password —
// a per-build secret injected with -var by CI, never committed. The builder VM
// is generalized by GCESysprep (gcp/scripts/windows/sysprep.ps1) and discarded,
// so the credential never persists into the published image.
source "googlecompute" "windows" {
  project_id              = var.project_id
  zone                    = var.zone
  machine_type            = var.machine_type
  source_image_family     = "windows-2022"
  source_image_project_id = ["windows-cloud"]
  disk_size               = 100

  // WinRM over TLS only: encrypted transport on 5986, no plaintext 5985, no
  // Basic-over-HTTP.
  communicator   = "winrm"
  winrm_username = "packer_user"
  winrm_password = var.winrm_bootstrap_password
  // Packer verifies the per-build certificate (scripts/bake/winrm-tls.sh).
  winrm_use_ssl = true
  // NTLM (via Negotiate) instead of packer's default Basic auth: the bootstrap
  // disables Basic on the WinRM service (and GCE's built-in listener defaults to
  // Basic=false too), so Basic auth is rejected and packer otherwise hangs until
  // winrm_timeout. NTLM authenticates the local packer_user over the TLS channel.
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

  // Create the build-time WinRM admin and open an HTTPS WinRM listener on first
  // boot. Runs on the builder VM only; sysprep removes it before capture. The
  // listener is bound to the per-build certificate and unencrypted transport is
  // disabled, so the bootstrap password goes only to this builder.
  metadata = {
    windows-startup-script-ps1 = var.winrm_tls_pfx != "" ? local.winrm_https_bootstrap_ps1 : file("winrm_tls_pfx is required for Windows builds")
  }

  // A run that does not publish deletes this VM, its disk (Packer names the disk
  // after the VM), and the image with its build-run label (#2747).
  instance_name = "packer-${var.build_id}"

  image_name        = "${var.image_prefix}-windows-{{timestamp}}"
  image_family      = "${var.image_prefix}-windows"
  image_description = "Windows Server 2022 with XAMPP, IIS, OpenSSH, Claude Code (GCE)"
  image_labels = {
    project         = "shifter"
    managed-by      = "packer"
    image-type      = "windows"
    source-revision = var.source_revision
    build-run       = var.build_id
  }
}

build {
  sources = ["source.googlecompute.windows"]

  // Base system configuration (RDP, firewall, WinRM hardening)
  provisioner "powershell" {
    script = "../scripts/windows/base.ps1"
  }

  // Upload the verified-download helper that the next script loads and deletes.
  provisioner "file" {
    source      = "../scripts/windows/verified-download.ps1"
    destination = "C:\\Windows\\Temp\\verified-download.ps1"
  }

  // Install services (XAMPP, IIS, FTP, OpenSSH)
  // elevated_user required for Add-WindowsCapability to work via WinRM
  provisioner "powershell" {
    elevated_user     = "packer_user"
    elevated_password = var.winrm_bootstrap_password
    script            = "../scripts/windows/services.ps1"
  }

  // Upload the verified-download helper that the next script loads and deletes.
  provisioner "file" {
    source      = "../scripts/windows/verified-download.ps1"
    destination = "C:\\Windows\\Temp\\verified-download.ps1"
  }

  // Install development tools (Python, Node.js, Git)
  provisioner "powershell" {
    script = "../scripts/windows/tools.ps1"
  }

  // Install Claude Code
  provisioner "powershell" {
    script = "../scripts/windows/claude-code.ps1"
  }

  // GCESysprep (MUST BE LAST - generalizes and shuts down the VM)
  provisioner "powershell" {
    script = "scripts/windows/sysprep.ps1"
  }

  post-processor "manifest" {
    output     = "windows-manifest.json"
    strip_path = true
  }
}
