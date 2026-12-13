# Install development tools for Windows victim AMI
# Python, Node.js, Git
$ErrorActionPreference = "Stop"

Write-Host "=== Installing development tools ==="

# ------------------------------------------------------------------------------
# Python
# ------------------------------------------------------------------------------
Write-Host "=== Installing Python ==="

# The Packer template uploads the helper before this script runs.
. "C:\Windows\Temp\shifter-verified-download.ps1"

$pythonVersion = "3.12.4"
$pythonInstaller = "python-$pythonVersion-amd64.exe"
$pythonUrl = "https://www.python.org/ftp/python/$pythonVersion/$pythonInstaller"
# SHA-256 of the installer; python.org signs it with the Python Windows release key.
$pythonSha256 = "DA5809DF5CB05200B3A528A186F39B7D6186376CE051B0A393F1DDF67C995258"

Invoke-VerifiedDownload -Uri $pythonUrl -Sha256 $pythonSha256 -OutFile "C:\Windows\Temp\$pythonInstaller"
Start-Process -FilePath "C:\Windows\Temp\$pythonInstaller" -ArgumentList "/quiet InstallAllUsers=1 PrependPath=1 Include_pip=1" -Wait -NoNewWindow
Remove-Item -Path "C:\Windows\Temp\$pythonInstaller" -Force -ErrorAction SilentlyContinue

Write-Host "Python installed"

# ------------------------------------------------------------------------------
# Node.js LTS
# ------------------------------------------------------------------------------
Write-Host "=== Installing Node.js ==="

$nodeVersion = "20.11.1"
$nodeInstaller = "node-v$nodeVersion-x64.msi"
$nodeUrl = "https://nodejs.org/dist/v$nodeVersion/$nodeInstaller"
# SHA-256 from https://nodejs.org/dist/v20.11.1/SHASUMS256.txt
$nodeSha256 = "C54F5F7E2416E826FD84E878F28E3B53363AE9C3F60A140AF4434B2453B5AE89"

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

$gitVersion = "2.44.0"
$gitInstaller = "Git-$gitVersion-64-bit.exe"
$gitUrl = "https://github.com/git-for-windows/git/releases/download/v$gitVersion.windows.1/$gitInstaller"
# SHA-256 from the Git for Windows v2.44.0.windows.1 release notes.
$gitSha256 = "914FFC96CEE0631D09049B9D87D4CD8AC9C98EAD9A9F9A094D3341348324A9EC"

Invoke-VerifiedDownload -Uri $gitUrl -Sha256 $gitSha256 -OutFile "C:\Windows\Temp\$gitInstaller"
Start-Process -FilePath "C:\Windows\Temp\$gitInstaller" -ArgumentList "/VERYSILENT /NORESTART /NOCANCEL /SP- /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /COMPONENTS=`"icons,ext\reg\shellhere,assoc,assoc_sh`"" -Wait -NoNewWindow
Remove-Item -Path "C:\Windows\Temp\$gitInstaller" -Force -ErrorAction SilentlyContinue

# Refresh environment
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

Write-Host "Git installed"

Write-Host "=== Development tools installation complete ==="
