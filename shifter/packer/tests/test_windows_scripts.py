"""Behavior of the Windows guest scripts, run under PowerShell 7 (#3063).

Each test runs a real guest script against a fake C: drive. Windows-only commands
are doubles (see powershell_harness.py). The tests check the files a build leaves
behind and the values the script hands to Windows.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import textwrap
import zipfile
from pathlib import Path

import hcl2
import pytest
from powershell_harness import run_script

PACKER_DIR = Path(__file__).parent.parent
PROMOTE_TEMPLATES = {"aws": PACKER_DIR, "gcp": PACKER_DIR / "gcp"}
FINALIZE_SCRIPTS = {
    "aws": PACKER_DIR / "scripts" / "dc-prebaked" / "finalize.ps1",
    "gcp": PACKER_DIR / "gcp" / "scripts" / "dc-prebaked" / "finalize.ps1",
}

# Install-ADDSForest records the DSRM value it receives, as plain text, for the test.
PROMOTE_DOUBLES = r"""
function Get-WindowsFeature { [pscustomobject]@{ Installed = $true } }
function Import-Module { param([string]$Name) if ($Name -ne 'ADDSDeployment') { throw "unexpected module $Name" } }
function Install-ADDSForest {
    param($DomainName, $DomainNetbiosName, $SafeModeAdministratorPassword,
          [Parameter(ValueFromRemainingArguments)]$Rest)
    $plain = [Net.NetworkCredential]::new('', $SafeModeAdministratorPassword).Password
    Set-Content -LiteralPath (Join-Path $env:FAKE_ROOT 'dsrm.txt') -Value $plain -NoNewline
    Write-Call 'Install-ADDSForest' @($DomainName, $DomainNetbiosName)
}
"""
DC_ENV = {"DC_DOMAIN_NAME": "example.test", "DC_NETBIOS_NAME": "EXAMPLE"}


def _promotion(provider: str) -> tuple[Path, dict[str, str]]:
    """Use each template's actual promotion script and literal environment settings."""
    directory = PROMOTE_TEMPLATES[provider]
    template = hcl2.loads((directory / "dc-prebaked.pkr.hcl").read_text())
    settings = next(
        settings
        for build in template["build"]
        for provisioner in build["provisioner"]
        for kind, settings in provisioner.items()
        if kind.strip('"') == "powershell" and settings.get("script", "").strip('"').endswith("/promote-bake.ps1")
    )
    environment = dict(entry.strip('"').split("=", 1) for entry in settings["environment_vars"] if "${" not in entry)
    return directory / settings["script"].strip('"'), environment


@pytest.mark.parametrize("provider", PROMOTE_TEMPLATES)
def test_promotion_bakes_the_per_build_dsrm_value(pwsh_bin, tmp_path, provider):
    script, environment = _promotion(provider)
    run = run_script(
        pwsh_bin, script, tmp_path, PROMOTE_DOUBLES, {**environment, **DC_ENV, "DC_DSRM_PASSWORD": "per-build-7f3a"}
    )
    assert run.returncode == 0, run.output
    assert run.called("Install-ADDSForest") == [["example.test", "EXAMPLE"]]
    assert (tmp_path / "dsrm.txt").read_text() == "per-build-7f3a"
    forwarder = "169.254.169.253" if provider == "aws" else "8.8.8.8"
    assert (run.drive / "dc-prebaked-dns-forwarder.txt").read_text().strip() == forwarder


@pytest.mark.parametrize("provider", PROMOTE_TEMPLATES)
@pytest.mark.parametrize("value", [None, "", "   "])
def test_promotion_without_a_dsrm_value_fails_before_promotion(pwsh_bin, tmp_path, provider, value):
    script, environment = _promotion(provider)
    env = {**environment, **DC_ENV}
    if value is not None:
        env["DC_DSRM_PASSWORD"] = value
    run = run_script(pwsh_bin, script, tmp_path, PROMOTE_DOUBLES, env)
    assert run.returncode != 0
    assert "DC_DSRM_PASSWORD is required" in run.output
    assert run.called("Install-ADDSForest") == []
    assert not (tmp_path / "dsrm.txt").exists()


BUILD_RESIDUE = (
    "dc-prebaked-promote-bake.log",
    "dc-prebaked-finalize.log",
    "dc-prebaked-dns-forwarder.txt",
    "shifter-build/content-seed.ps1",
)
FINALIZE_DOUBLES = r"""
New-Item -ItemType Directory -Force -Path 'S:\EFI\Microsoft\Boot' | Out-Null
Set-Content -Path 'S:\EFI\Microsoft\Boot\bootmgfw.efi' -Value 'boot'
"""


def _stage_build_residue(drive: Path) -> None:
    (drive / "shifter-build").mkdir(parents=True)
    (drive / "shifter-build" / "content-seed.ps1").write_text("# seed with baked passwords\n")
    (drive / "dc-prebaked-promote-bake.log").write_text("transcript\n")
    (drive / "dc-prebaked-dns-forwarder.txt").write_text("10.0.0.2\n")


@pytest.mark.parametrize("provider", FINALIZE_SCRIPTS)
def test_finalize_runs_the_seed_then_removes_every_secret_bearing_file(pwsh_bin, tmp_path, provider):
    _stage_build_residue(tmp_path / "C")
    run = run_script(pwsh_bin, FINALIZE_SCRIPTS[provider], tmp_path, FINALIZE_DOUBLES)
    assert run.returncode == 0, run.output
    seed_runs = run.called("powershell.exe")
    assert len(seed_runs) == 1
    assert "C:\\shifter-build\\content-seed.ps1" in seed_runs[0]
    assert seed_runs[0][-2:] == ["-DnsForwarder", "10.0.0.2"]
    assert [path for path in BUILD_RESIDUE if (run.drive / path).exists()] == []


@pytest.mark.parametrize("provider", FINALIZE_SCRIPTS)
def test_finalize_fails_closed_when_the_seed_survives_cleanup(pwsh_bin, tmp_path, provider):
    _stage_build_residue(tmp_path / "C")
    keep_seed = r"""
function Remove-Item {
    param([string]$Path, [switch]$Recurse, [switch]$Force)
    if ($Path -like '*shifter-build*') { return }
    Microsoft.PowerShell.Management\Remove-Item -Path $Path -Recurse:$Recurse -Force:$Force `
        -ErrorAction SilentlyContinue
}
"""
    run = run_script(pwsh_bin, FINALIZE_SCRIPTS[provider], tmp_path, FINALIZE_DOUBLES + keep_seed)
    assert run.returncode != 0
    assert "still present before capture" in run.output


@pytest.mark.parametrize("provider", FINALIZE_SCRIPTS)
def test_finalize_fails_when_the_seed_fails(pwsh_bin, tmp_path, provider):
    _stage_build_residue(tmp_path / "C")
    failing_seed = "function powershell.exe { $global:LASTEXITCODE = 3 }\n"
    run = run_script(pwsh_bin, FINALIZE_SCRIPTS[provider], tmp_path, FINALIZE_DOUBLES + failing_seed)
    assert run.returncode != 0
    assert "content-seed.ps1 failed with exit code 3" in run.output


WINDOWS_SCRIPTS = PACKER_DIR / "scripts" / "windows"
HELPER = WINDOWS_SCRIPTS / "verified-download.ps1"
HELPER_ON_GUEST = Path("Windows/Temp/verified-download.ps1")


def _run_helper(pwsh_bin, tmp_path, served: bytes, sha256: str, mirrors: int = 1, serving: int | None = None):
    """Call the real helper; Invoke-WebRequest serves `served` from mirror `serving` only (default: the last)."""
    serving = mirrors - 1 if serving is None else serving
    (tmp_path / "C" / "Windows" / "Temp").mkdir(parents=True)
    (tmp_path / "served.bin").write_bytes(served)
    driver = tmp_path / "call-helper.ps1"
    uris = ", ".join(f"'https://mirror{index}.example/file.zip'" for index in range(mirrors))
    driver.write_text(
        f". '{HELPER}'\n"
        f"Invoke-VerifiedDownload -Uri @({uris}) -Sha256 '{sha256}' -OutFile 'C:\\Windows\\Temp\\file.zip'\n"
    )
    prelude = rf"""
function Invoke-WebRequest {{
    param([string]$Uri, [string]$OutFile, [switch]$UseBasicParsing)
    Write-Call 'Invoke-WebRequest' @($Uri)
    if ($Uri -ne 'https://mirror{serving}.example/file.zip') {{ throw 'mirror unavailable' }}
    Copy-Item -LiteralPath (Join-Path $env:FAKE_ROOT 'served.bin') -Destination $OutFile
}}
"""
    return run_script(pwsh_bin, driver, tmp_path, prelude)


def test_verified_download_keeps_a_file_with_the_pinned_hash(pwsh_bin, tmp_path):
    served = b"pinned build input"
    run = _run_helper(pwsh_bin, tmp_path, served, hashlib.sha256(served).hexdigest(), mirrors=2)
    assert run.returncode == 0, run.output
    assert len(run.called("Invoke-WebRequest")) == 2
    assert (run.drive / "Windows" / "Temp" / "file.zip").read_bytes() == served


def test_verified_download_rejects_and_removes_a_changed_file(pwsh_bin, tmp_path):
    run = _run_helper(pwsh_bin, tmp_path, b"changed upstream", hashlib.sha256(b"pinned").hexdigest())
    assert run.returncode != 0
    assert "file.zip SHA-256 is" in run.output
    assert not (run.drive / "Windows" / "Temp" / "file.zip").exists()


def test_verified_download_fails_when_no_mirror_serves_the_file(pwsh_bin, tmp_path):
    run = _run_helper(pwsh_bin, tmp_path, b"x", hashlib.sha256(b"x").hexdigest(), mirrors=2, serving=5)
    assert run.returncode != 0
    assert "could not download file.zip" in run.output
    assert not (run.drive / "Windows" / "Temp" / "file.zip").exists()


# Stands in for the uploaded helper: it records each download and serves a fixture,
# or rejects a file whose name matches REJECT_DOWNLOAD as a hash mismatch.
HELPER_DOUBLE = r"""
function Invoke-VerifiedDownload {
    param([string[]]$Uri, [string]$Sha256, [string]$OutFile)
    Write-Call 'Invoke-VerifiedDownload' @($OutFile, $Sha256)
    $leaf = Split-Path -Leaf $OutFile
    if ($env:REJECT_DOWNLOAD -and $leaf -like $env:REJECT_DOWNLOAD) {
        throw "FATAL: $leaf SHA-256 is 0000, expected $Sha256"
    }
    $fixture = Join-Path $env:FAKE_ROOT "fixtures/$leaf"
    if (Test-Path -LiteralPath $fixture) { Copy-Item -LiteralPath $fixture -Destination $OutFile }
    else { Set-Content -Path $OutFile -Value 'installer' }
}
"""
# Installers and native checks: the XAMPP installer lays down a bundled PHP tree;
# php.exe and httpd.exe answer from the environment.
INSTALL_DOUBLES = r"""
function Start-Process {
    param([string]$FilePath, [string]$ArgumentList, [switch]$Wait, [switch]$NoNewWindow, [switch]$PassThru,
          [string]$RedirectStandardOutput, [string]$RedirectStandardError)
    Write-Call 'Start-Process' @($FilePath, $ArgumentList)
    $out = ''
    switch -Wildcard (Split-Path -Leaf $FilePath) {
        'xampp-*' {
            New-Item -ItemType Directory -Force -Path 'C:\xampp\php', 'C:\xampp\apache\bin' | Out-Null
            Set-Content -Path 'C:\xampp\php\php.ini' -Value 'xampp ini'
            Set-Content -Path 'C:\xampp\php\php.exe' -Value 'bundled php'
            Set-Content -Path 'C:\xampp\apache\bin\httpd.exe' -Value 'httpd'
        }
        'php.exe' { $out = if ($ArgumentList -eq '-v') { $env:PHP_STARTUP } else { $env:PHP_VERSION_OUT } }
        'httpd.exe' { $out = if ($ArgumentList -eq '-M') { $env:APACHE_MODULES } else { 'Syntax OK' } }
    }
    if ($RedirectStandardOutput) { Set-Content -LiteralPath $RedirectStandardOutput -Value $out }
    if ($RedirectStandardError) { Set-Content -LiteralPath $RedirectStandardError -Value '' }
    [pscustomobject]@{ ExitCode = 0 }
}
function Get-WindowsCapability { [pscustomobject]@{ Name = 'OpenSSH.Server~~~~0.0.1.0'; State = 'Installed' } }
function New-ItemProperty { Write-Call 'New-ItemProperty' $args }
"""
PHP_ENV = {"PHP_STARTUP": "PHP 8.2.35 (cli)", "PHP_VERSION_OUT": "8.2.35", "APACHE_MODULES": " php_module (shared)"}


def _stage_guest(root: Path) -> Path:
    """Place the helper double where the template uploads the helper, and the PHP archive fixture."""
    drive = root / "C"
    helper = drive / HELPER_ON_GUEST
    helper.parent.mkdir(parents=True)
    helper.write_text(HELPER_DOUBLE)
    fixtures = root / "fixtures"
    fixtures.mkdir()
    with zipfile.ZipFile(fixtures / "php-8.2.35-Win32-vs16-x64.zip", "w") as archive:
        archive.writestr("php.exe", "official php\n")
        archive.writestr("php8apache2_4.dll", "module\n")
    return drive


def _run_services(pwsh_bin, root, **env):
    drive = _stage_guest(root)
    run = run_script(pwsh_bin, WINDOWS_SCRIPTS / "services.ps1", root, INSTALL_DOUBLES, {**PHP_ENV, **env})
    return run, drive


def _verified(run) -> list[str]:
    return [args[0] for args in run.called("Invoke-VerifiedDownload")]


def test_victim_services_replace_the_bundled_php_with_the_verified_release(pwsh_bin, tmp_path):
    run, drive = _run_services(pwsh_bin, tmp_path)
    assert run.returncode == 0, run.output
    assert (drive / "xampp" / "php" / "php.exe").read_text() == "official php\n"
    assert (drive / "xampp" / "php" / "php.ini").read_text().strip() == "xampp ini"
    assert not (drive / "xampp" / "php.xampp-bundled").exists()
    installer = next(args[0] for args in run.called("Start-Process") if "xampp-windows" in args[0])
    assert installer in _verified(run)
    assert any(path.endswith("php-8.2.35-Win32-vs16-x64.zip") for path in _verified(run))
    assert not (drive / HELPER_ON_GUEST).exists()


def test_victim_services_stop_before_extraction_when_the_php_archive_is_rejected(pwsh_bin, tmp_path):
    run, drive = _run_services(pwsh_bin, tmp_path, REJECT_DOWNLOAD="php-*.zip")
    assert run.returncode != 0
    assert "SHA-256 is" in run.output
    assert (drive / "xampp" / "php" / "php.exe").read_text().strip() == "bundled php"
    assert not (drive / "xampp" / "php.xampp-bundled").exists()
    assert ["C:\\xampp\\apache\\bin\\httpd.exe", "-k install"] not in run.called("Start-Process")


def test_victim_services_do_not_run_a_rejected_xampp_installer(pwsh_bin, tmp_path):
    run, _ = _run_services(pwsh_bin, tmp_path, REJECT_DOWNLOAD="xampp-*")
    assert run.returncode != 0
    assert run.called("Start-Process") == []


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"PHP_VERSION_OUT": "8.2.12"}, "below the security floor"),
        ({"PHP_STARTUP": "PHP Warning: Unable to load dynamic library"}, "did not start cleanly"),
        ({"APACHE_MODULES": " rewrite_module (shared)"}, "Apache does not load PHP"),
    ],
)
def test_victim_services_fail_when_the_replaced_php_is_not_safe_and_working(pwsh_bin, tmp_path, env, message):
    run, _ = _run_services(pwsh_bin, tmp_path, **env)
    assert run.returncode != 0
    assert message in run.output
    assert ["C:\\xampp\\apache\\bin\\httpd.exe", "-k install"] not in run.called("Start-Process")


def test_tools_run_only_verified_installers(pwsh_bin, tmp_path):
    drive = _stage_guest(tmp_path)
    run = run_script(pwsh_bin, WINDOWS_SCRIPTS / "tools.ps1", tmp_path, INSTALL_DOUBLES)
    assert run.returncode == 0, run.output
    assert not (drive / HELPER_ON_GUEST).exists()
    verified = _verified(run)
    assert len(verified) == 3
    executed = [args[0] if args[0] != "msiexec.exe" else args[1].split('"')[1] for args in run.called("Start-Process")]
    assert sorted(executed) == sorted(verified)


def test_tools_stop_at_a_rejected_installer(pwsh_bin, tmp_path):
    _stage_guest(tmp_path)
    run = run_script(
        pwsh_bin, WINDOWS_SCRIPTS / "tools.ps1", tmp_path, INSTALL_DOUBLES, {"REJECT_DOWNLOAD": "python-*"}
    )
    assert run.returncode != 0
    assert run.called("Start-Process") == []


# The first-boot WinRM bootstraps are HCL heredocs. Render one the way Packer
# does for these templates: remove the heredoc indent, then replace each
# ${var.name}. Any other expression stops the test, so it cannot run a partly
# rendered script.
BOOTSTRAPS = {
    "aws": (PACKER_DIR / "locals.pkr.hcl", "winrm_bootstrap_user_data"),
    "gcp": (PACKER_DIR / "gcp" / "locals.pkr.hcl", "winrm_https_bootstrap_ps1"),
    "gcp-dc": (PACKER_DIR / "gcp" / "locals.pkr.hcl", "winrm_https_bootstrap_dc_ps1"),
}
BOOTSTRAP_PASSWORD = "bootstrap-Pw-4b2e"
PFX_BYTES = b"pkcs12 fixture bytes"


def _render_bootstrap(path: Path, name: str) -> str:
    raw = hcl2.loads(path.read_text())["locals"][0][name].strip('"')
    marker, _, body = raw.partition("\n")
    assert marker.startswith("<<-")
    body = textwrap.dedent(body.rsplit("\n", 1)[0])
    values = {"winrm_bootstrap_password": BOOTSTRAP_PASSWORD, "winrm_tls_pfx": base64.b64encode(PFX_BYTES).decode()}
    rendered = re.sub(r"\$\{var\.([a-z_]+)\}", lambda match: values[match.group(1)], body)
    assert "${" not in rendered and "%{" not in rendered
    return rendered.replace("<powershell>", "").replace("</powershell>", "")


# Windows-only WinRM, certificate, and account commands, as doubles that record
# what the bootstrap asked Windows to do.
BOOTSTRAP_DOUBLES = r"""
function Set-ExecutionPolicy { }
function Plain($secure) { [Net.NetworkCredential]::new('', $secure).Password }
function Set-LocalUser { param($Name, $Password) Write-Call 'Set-LocalUser' @($Name, (Plain $Password)) }
function New-LocalUser {
    param($Name, $Password, [switch]$PasswordNeverExpires, [switch]$AccountNeverExpires)
    Write-Call 'New-LocalUser' @($Name, (Plain $Password))
}
function Import-PfxCertificate {
    param($FilePath, $CertStoreLocation, $Password)
    $bytes = [Convert]::ToBase64String([IO.File]::ReadAllBytes($FilePath))
    Write-Call 'Import-PfxCertificate' @($FilePath, $CertStoreLocation, (Plain $Password), $bytes)
    [pscustomobject]@{ Thumbprint = 'B1E55ED0C0FFEE' }
}
function New-Item {
    param($Path, $Transport, $Address, $CertificateThumbPrint, [switch]$Force)
    Write-Call 'New-Item' @("$Path", $Transport, $Address, $CertificateThumbPrint)
}
function New-WSManInstance {
    param($ResourceURI, $SelectorSet, $ValueSet)
    $selector = ConvertTo-Json -Compress $SelectorSet
    Write-Call 'New-WSManInstance' @($ResourceURI, $selector, (ConvertTo-Json -Compress $ValueSet))
}
function Remove-WSManInstance {
    param($ResourceURI, $SelectorSet)
    Write-Call 'Remove-WSManInstance' @($ResourceURI, (ConvertTo-Json -Compress $SelectorSet))
}
"""


def _run_bootstrap(pwsh_bin, tmp_path, flavor):
    script = tmp_path / "bootstrap.ps1"
    tmp_path.mkdir(parents=True, exist_ok=True)
    script.write_text(_render_bootstrap(*BOOTSTRAPS[flavor]))
    guest_temp = tmp_path / "guest-temp"
    guest_temp.mkdir()
    run = run_script(pwsh_bin, script, tmp_path, BOOTSTRAP_DOUBLES, {"TEMP": str(guest_temp)})
    return run, guest_temp


@pytest.mark.parametrize("flavor", BOOTSTRAPS)
def test_bootstrap_binds_https_winrm_to_the_supplied_certificate(pwsh_bin, tmp_path, flavor):
    run, guest_temp = _run_bootstrap(pwsh_bin, tmp_path, flavor)
    assert run.returncode == 0, run.output
    imports = run.called("Import-PfxCertificate")
    assert len(imports) == 1
    _, store, password, pfx = imports[0]
    assert store == "Cert:\\LocalMachine\\My"
    assert password == BOOTSTRAP_PASSWORD
    assert base64.b64decode(pfx) == PFX_BYTES
    assert list(guest_temp.iterdir()) == []
    https = [args for args in run.called("New-Item") if args[1] == "HTTPS"]
    https += [args for args in run.called("New-WSManInstance") if '"Transport":"HTTPS"' in args[1]]
    assert len(https) == 1
    assert "B1E55ED0C0FFEE" in https[0][-1]
    assert run.called("New-SelfSignedCertificate") == []


@pytest.mark.parametrize("flavor", BOOTSTRAPS)
def test_bootstrap_leaves_no_plaintext_winrm(pwsh_bin, tmp_path, flavor):
    run, _ = _run_bootstrap(pwsh_bin, tmp_path, flavor)
    assert run.returncode == 0, run.output
    removed = [json.loads(args[1]) for args in run.called("Remove-WSManInstance")]
    assert {"Address": "*", "Transport": "HTTP"} in removed
    assert [args for args in run.called("New-Item") if args[1] == "HTTP"] == []
    assert ["set", "winrm/config/service", '@{AllowUnencrypted="false"}'] in run.called("winrm")
    assert [args for args in run.called("winrm") if 'AllowUnencrypted="true"' in " ".join(args)] == []
    opened = [args for args in run.called("netsh") if "add" in args]
    assert opened and all("localport=5986" in args for args in opened)


@pytest.mark.parametrize(
    ("flavor", "command", "expected"),
    [
        ("aws", "Set-LocalUser", ["Administrator", BOOTSTRAP_PASSWORD]),
        ("gcp", "New-LocalUser", ["packer_user", BOOTSTRAP_PASSWORD]),
        ("gcp-dc", "net", ["user", "Administrator", BOOTSTRAP_PASSWORD, "/active:yes"]),
    ],
)
def test_bootstrap_sets_the_per_build_password(pwsh_bin, tmp_path, flavor, command, expected):
    run, _ = _run_bootstrap(pwsh_bin, tmp_path, flavor)
    assert run.returncode == 0, run.output
    assert run.called(command) == [expected]


VIRTIO = PACKER_DIR / "gcp" / "scripts" / "dc-prebaked" / "install-virtio.ps1"
VIRTIO_SHA256 = "303F7AE40DAD495D6AE474FDC571DF58958A4DBC5C37A522D80F9A203867949D"
VIRTIO_DRIVERS = ("NetKVM", "viostor", "vioscsi", "Balloon", "vioserial", "qemupciserial")
# The mounted ISO appears as S:. pnputil is not defined, so the harness records it.
VIRTIO_DOUBLES = r"""
function Start-Transcript { }
function Stop-Transcript { }
function Mount-DiskImage {
    param([string]$ImagePath, [switch]$PassThru)
    Write-Call 'Mount-DiskImage' @($ImagePath, (Get-Content -Raw -LiteralPath $ImagePath))
    [pscustomobject]@{ ImagePath = $ImagePath }
}
function Get-Volume { [pscustomobject]@{ DriveLetter = 'S' } }
function Dismount-DiskImage { param([string]$ImagePath) Write-Call 'Dismount-DiskImage' @($ImagePath) }
"""


def _run_virtio(pwsh_bin, root, **env):
    drive = _stage_guest(root)
    (root / "fixtures" / "virtio-win.iso").write_text("virtio iso")
    for driver in VIRTIO_DRIVERS:
        folder = root / "S" / driver / "2k22" / "amd64"
        folder.mkdir(parents=True)
        (folder / f"{driver.lower()}.inf").write_text("[Version]\n")
    return run_script(pwsh_bin, VIRTIO, root, VIRTIO_DOUBLES, env), drive


def test_virtio_drivers_come_from_the_verified_iso(pwsh_bin, tmp_path):
    run, drive = _run_virtio(pwsh_bin, tmp_path)
    assert run.returncode == 0, run.output
    assert run.called("Invoke-VerifiedDownload") == [["C:\\virtio-win.iso", VIRTIO_SHA256]]
    names = [call["name"] for call in run.calls]
    assert names.index("Invoke-VerifiedDownload") < names.index("Mount-DiskImage")
    assert run.called("Mount-DiskImage") == [["C:\\virtio-win.iso", "virtio iso"]]
    added = run.called("pnputil")
    assert [(args[0], Path(args[1]).name, args[2]) for args in added] == [
        ("/add-driver", f"{driver.lower()}.inf", "/install") for driver in VIRTIO_DRIVERS
    ]
    assert not (drive / "virtio-win.iso").exists()
    assert not (drive / HELPER_ON_GUEST).exists()


def test_a_rejected_virtio_iso_is_never_mounted(pwsh_bin, tmp_path):
    run, _ = _run_virtio(pwsh_bin, tmp_path, REJECT_DOWNLOAD="virtio-win.iso")
    assert run.returncode != 0
    assert "virtio-win.iso SHA-256 is" in run.output
    assert run.called("Mount-DiskImage") == []
    assert run.called("pnputil") == []
