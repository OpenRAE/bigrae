// Shared build-time bootstrap for the Windows GCE builders (windows + dc).
//
// Single source of truth for the WinRM-over-TLS bootstrap so both Windows
// templates harden identically (#505 codex security review): an HTTPS WinRM
// listener on 5986 bound to the per-build certificate in var.winrm_tls_pfx
// (scripts/bake/winrm-tls.sh), Basic-over-HTTP disabled, and only 5986 opened
// on the firewall. Packer reaches the listener through the IAP tunnel at
// "localhost" and verifies the certificate against the one-build CA in
// SSL_CERT_FILE. The transient local admin (packer_user)
// and this listener live on the ephemeral builder VM only; GCESysprep removes
// them before the image is captured, so the bootstrap password never persists
// into the published image and never crosses the wire in cleartext.
locals {
  winrm_https_bootstrap_ps1 = <<-EOT
    $ErrorActionPreference = 'Stop'
    $pw = ConvertTo-SecureString '${var.winrm_bootstrap_password}' -AsPlainText -Force
    New-LocalUser -Name 'packer_user' -Password $pw -PasswordNeverExpires -AccountNeverExpires
    Add-LocalGroupMember -Group 'Administrators' -Member 'packer_user'

    winrm quickconfig -quiet
    # Disable plaintext transport and HTTP Basic; require an encrypted channel.
    winrm set winrm/config/service '@{AllowUnencrypted="false"}'
    winrm set winrm/config/service/auth '@{Basic="false"}'

    # Bind the HTTPS listener on 5986 to the per-build certificate, which Packer
    # verifies, and remove any plaintext HTTP listener that quickconfig created.
    $pfx = Join-Path $env:TEMP 'winrm-build.pfx'
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String('${var.winrm_tls_pfx}'))
    $cert = Import-PfxCertificate -FilePath $pfx -CertStoreLocation Cert:\LocalMachine\My -Password $pw
    Remove-Item -Path $pfx -Force
    $thumb = $cert.Thumbprint
    Remove-WSManInstance -ResourceURI winrm/config/Listener -SelectorSet @{Address="*";Transport="HTTPS"} -ErrorAction SilentlyContinue
    New-WSManInstance -ResourceURI winrm/config/Listener -SelectorSet @{Address="*";Transport="HTTPS"} -ValueSet @{Hostname='localhost';CertificateThumbprint=$thumb}
    Remove-WSManInstance -ResourceURI winrm/config/Listener -SelectorSet @{Address="*";Transport="HTTP"} -ErrorAction SilentlyContinue

    netsh advfirewall firewall add rule name="WinRM-HTTPS-5986" protocol=TCP dir=in localport=5986 action=allow
    netsh advfirewall firewall delete rule name="WinRM-5985" protocol=TCP localport=5985
  EOT

  # Variant for the pre-promoted domain-controller image bake. Uses the built-in
  # Administrator so the identity survives the AD promotion reboot as the domain
  # Administrator; the pre-promoted-DC builder disables the GCE account manager so it
  # does not reset the password out from under packer's WinRM connection. This
  # image is captured un-sysprepped on purpose (a promoted DC cannot be
  # generalized), so the bootstrap identity is retained by design.
  winrm_https_bootstrap_dc_ps1 = <<-EOT
    $ErrorActionPreference = 'Stop'
    # Use the built-in Administrator (net user is bulletproof vs Set-LocalUser on
    # a possibly-disabled account) so the identity survives the promotion reboot
    # as the domain Administrator.
    net user Administrator '${var.winrm_bootstrap_password}' /active:yes
    $pw = ConvertTo-SecureString '${var.winrm_bootstrap_password}' -AsPlainText -Force

    winrm quickconfig -quiet
    winrm set winrm/config/service '@{AllowUnencrypted="false"}'
    winrm set winrm/config/service/auth '@{Basic="false"}'

    $pfx = Join-Path $env:TEMP 'winrm-build.pfx'
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String('${var.winrm_tls_pfx}'))
    $cert = Import-PfxCertificate -FilePath $pfx -CertStoreLocation Cert:\LocalMachine\My -Password $pw
    Remove-Item -Path $pfx -Force
    $thumb = $cert.Thumbprint
    Remove-WSManInstance -ResourceURI winrm/config/Listener -SelectorSet @{Address="*";Transport="HTTPS"} -ErrorAction SilentlyContinue
    New-WSManInstance -ResourceURI winrm/config/Listener -SelectorSet @{Address="*";Transport="HTTPS"} -ValueSet @{Hostname='localhost';CertificateThumbprint=$thumb}
    Remove-WSManInstance -ResourceURI winrm/config/Listener -SelectorSet @{Address="*";Transport="HTTP"} -ErrorAction SilentlyContinue

    netsh advfirewall firewall add rule name="WinRM-HTTPS-5986" protocol=TCP dir=in localport=5986 action=allow
    netsh advfirewall firewall delete rule name="WinRM-5985" protocol=TCP localport=5985
  EOT
}
