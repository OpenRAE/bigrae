// Shared first-boot WinRM bootstrap for the AWS Windows builders (windows, dc,
// dc-prebaked).
//
// EC2 runs this user data on first boot. It sets the per-build Administrator
// password and binds an HTTPS-only WinRM listener to the per-build server
// certificate in var.winrm_tls_pfx (made by scripts/bake/winrm-tls.sh). Packer
// connects to the instance public DNS name and verifies that certificate against
// the one-build CA in SSL_CERT_FILE, so the Administrator password goes only to
// the builder that holds the certificate key.
locals {
  winrm_bootstrap_user_data = <<-EOF
    <powershell>
    Set-ExecutionPolicy Unrestricted -Force
    # Set the per-build Administrator password before WinRM accepts connections.
    $pw = ConvertTo-SecureString '${var.winrm_bootstrap_password}' -AsPlainText -Force
    Set-LocalUser -Name Administrator -Password $pw

    winrm quickconfig -quiet
    # Bind the HTTPS listener to the per-build certificate, which Packer verifies.
    $pfx = Join-Path $env:TEMP 'winrm-build.pfx'
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String('${var.winrm_tls_pfx}'))
    $cert = Import-PfxCertificate -FilePath $pfx -CertStoreLocation Cert:\LocalMachine\My -Password $pw
    Remove-Item -Path $pfx -Force
    New-Item -Path WSMan:\localhost\Listener -Transport HTTPS -Address * -CertificateThumbPrint $cert.Thumbprint -Force
    # Encrypted transport only: drop the plaintext listener quickconfig created.
    Remove-WSManInstance -ResourceURI winrm/config/Listener -SelectorSet @{Address="*";Transport="HTTP"} -ErrorAction SilentlyContinue
    winrm set winrm/config/service '@{AllowUnencrypted="false"}'
    winrm set winrm/config/service/auth '@{Basic="true"}'
    winrm set winrm/config/winrs '@{MaxMemoryPerShellMB="1024"}'

    netsh advfirewall firewall add rule name="WinRM HTTPS" dir=in action=allow protocol=TCP localport=5986
    Restart-Service WinRM
    </powershell>
  EOF
}
