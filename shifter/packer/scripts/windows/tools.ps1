# Install development tools for Windows victim AMI
# Python, Node.js, Git
$ErrorActionPreference = "Stop"

# Load Invoke-VerifiedDownload. Packer uploads the helper before this script
# runs, and this script deletes it.
$verifiedDownload = "C:\Windows\Temp\verified-download.ps1"
. $verifiedDownload
Remove-Item -Path $verifiedDownload -Force

Write-Host "=== Installing development tools ==="

# ------------------------------------------------------------------------------
# Python
# ------------------------------------------------------------------------------
Write-Host "=== Installing Python ==="

# 3.12.10 is the last 3.12 release with a Windows installer.
$pythonVersion = "3.12.10"
$pythonInstaller = "python-$pythonVersion-amd64.exe"
$pythonUrl = "https://www.python.org/ftp/python/$pythonVersion/$pythonInstaller"
# SHA-256 of the installer; its python.org Sigstore bundle verifies against the 3.12 release manager.
$pythonSha256 = "67B5635E80EA51072B87941312D00EC8927C4DB9BA18938F7AD2D27B328B95FB"

Invoke-VerifiedDownload -Uri $pythonUrl -Sha256 $pythonSha256 -OutFile "C:\Windows\Temp\$pythonInstaller"
Start-Process -FilePath "C:\Windows\Temp\$pythonInstaller" -ArgumentList "/quiet InstallAllUsers=1 PrependPath=1 Include_pip=1" -Wait -NoNewWindow
Remove-Item -Path "C:\Windows\Temp\$pythonInstaller" -Force -ErrorAction SilentlyContinue

Write-Host "Python installed"

# ------------------------------------------------------------------------------
# Node.js LTS
# ------------------------------------------------------------------------------
Write-Host "=== Installing Node.js ==="

$nodeVersion = "24.24.0"
$nodeInstaller = "node-v$nodeVersion-x64.msi"
$nodeUrl = "https://nodejs.org/dist/v$nodeVersion/$nodeInstaller"
# SHA-256 from https://nodejs.org/dist/v24.24.0/SHASUMS256.txt
$nodeSha256 = "50F26AD6F4EDF20C2E85800D344ADDC9C8173B174C2920CB926D4514282622C6"

Invoke-VerifiedDownload -Uri $nodeUrl -Sha256 $nodeSha256 -OutFile "C:\Windows\Temp\$nodeInstaller"
Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"C:\Windows\Temp\$nodeInstaller`" /quiet /norestart" -Wait -NoNewWindow
Remove-Item -Path "C:\Windows\Temp\$nodeInstaller" -Force -ErrorAction SilentlyContinue

# Refresh environment to get npm in PATH
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

Write-Host "Node.js installed"

# ------------------------------------------------------------------------------
# Git
# ------------------------------------------------------------------------------
Write-Host "=== Installing Git ==="

$gitVersion = "2.56.1"
$gitInstaller = "Git-$gitVersion.2-64-bit.exe"
$gitUrl = "https://github.com/git-for-windows/git/releases/download/v$gitVersion.windows.2/$gitInstaller"
# SHA-256 from the GitHub release asset digest of v2.56.1.windows.2.
$gitSha256 = "4666C08263A3D9E2B2631CC27A4B4B4FAC67CE9815470B8FE10219DC09BD8B1F"

Invoke-VerifiedDownload -Uri $gitUrl -Sha256 $gitSha256 -OutFile "C:\Windows\Temp\$gitInstaller"
Start-Process -FilePath "C:\Windows\Temp\$gitInstaller" -ArgumentList "/VERYSILENT /NORESTART /NOCANCEL /SP- /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /COMPONENTS=`"icons,ext\reg\shellhere,assoc,assoc_sh`"" -Wait -NoNewWindow
Remove-Item -Path "C:\Windows\Temp\$gitInstaller" -Force -ErrorAction SilentlyContinue

# Refresh environment
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

Write-Host "Git installed"

Write-Host "=== Development tools installation complete ==="
