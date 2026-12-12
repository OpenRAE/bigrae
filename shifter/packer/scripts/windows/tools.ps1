# Install development tools for Windows victim AMI
# Python, Node.js, Git
$ErrorActionPreference = "Stop"

# Download a file and stop the build unless its SHA-256 matches the pinned value.
# Each URI is a mirror of the same file. A digest mismatch stops the build at once.
function Save-VerifiedFile {
    param(
        [Parameter(Mandatory)] [string[]] $Uri,
        [Parameter(Mandatory)] [string] $Path,
        [Parameter(Mandatory)] [string] $Sha256
    )
    foreach ($source in $Uri) {
        try {
            (New-Object System.Net.WebClient).DownloadFile($source, $Path)
        } catch {
            Write-Host "Download failed from $source"
            continue
        }
        $actual = (Get-FileHash -Path $Path -Algorithm SHA256).Hash
        if ($actual -eq $Sha256) {
            return
        }
        Remove-Item -Path $Path -Force -ErrorAction SilentlyContinue
        Write-Error "FATAL: $Path SHA-256 is $actual, expected $Sha256"
        exit 1
    }
    Write-Error "FATAL: could not download $Path"
    exit 1
}

Write-Host "=== Installing development tools ==="

# ------------------------------------------------------------------------------
# Python (using winget for reliability)
# ------------------------------------------------------------------------------
Write-Host "=== Installing Python ==="

# Try winget first (more reliable), fall back to direct download
$wingetPath = Get-Command winget -ErrorAction SilentlyContinue
if ($wingetPath) {
    Write-Host "Installing Python via winget..."
    winget install Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
} else {
    Write-Host "winget not available, downloading Python directly..."
    # 3.12.10 is the last 3.12 release with a Windows installer. Its python.org
    # Sigstore bundle verifies against the 3.12 release manager's identity.
    $pythonVersion = "3.12.10"
    $pythonInstaller = "python-$pythonVersion-amd64.exe"
    $pythonUrl = "https://www.python.org/ftp/python/$pythonVersion/$pythonInstaller"
    $pythonSha256 = "67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb"

    Save-VerifiedFile -Uri $pythonUrl -Path "C:\Windows\Temp\$pythonInstaller" -Sha256 $pythonSha256
    Start-Process -FilePath "C:\Windows\Temp\$pythonInstaller" -ArgumentList "/quiet InstallAllUsers=1 PrependPath=1 Include_pip=1" -Wait -NoNewWindow
    Remove-Item -Path "C:\Windows\Temp\$pythonInstaller" -Force -ErrorAction SilentlyContinue
}

Write-Host "Python installed"

# ------------------------------------------------------------------------------
# Node.js LTS
# ------------------------------------------------------------------------------
Write-Host "=== Installing Node.js ==="

$nodePath = "C:\Program Files\nodejs"

if ($wingetPath) {
    Write-Host "Installing Node.js via winget..."
    winget install OpenJS.NodeJS.LTS --silent --accept-package-agreements --accept-source-agreements
} else {
    Write-Host "winget not available, downloading Node.js directly..."
    $nodeVersion = "24.24.0"
    $nodeInstaller = "node-v$nodeVersion-x64.msi"
    $nodeUrl = "https://nodejs.org/dist/v$nodeVersion/$nodeInstaller"
    # SHA-256 from https://nodejs.org/dist/v24.24.0/SHASUMS256.txt
    $nodeSha256 = "50f26ad6f4edf20c2e85800d344addc9c8173b174c2920cb926d4514282622c6"

    Save-VerifiedFile -Uri $nodeUrl -Path "C:\Windows\Temp\$nodeInstaller" -Sha256 $nodeSha256
    Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"C:\Windows\Temp\$nodeInstaller`" /quiet /norestart" -Wait -NoNewWindow
    Remove-Item -Path "C:\Windows\Temp\$nodeInstaller" -Force -ErrorAction SilentlyContinue
}

# Refresh environment to get npm in PATH
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

Write-Host "Node.js installed"

# ------------------------------------------------------------------------------
# Git
# ------------------------------------------------------------------------------
Write-Host "=== Installing Git ==="

if ($wingetPath) {
    Write-Host "Installing Git via winget..."
    winget install Git.Git --silent --accept-package-agreements --accept-source-agreements
} else {
    Write-Host "winget not available, downloading Git directly..."
    $gitVersion = "2.56.1"
    $gitInstaller = "Git-$gitVersion.2-64-bit.exe"
    $gitUrl = "https://github.com/git-for-windows/git/releases/download/v$gitVersion.windows.2/$gitInstaller"
    # SHA-256 from the GitHub release asset digest
    $gitSha256 = "4666c08263a3d9e2b2631cc27a4b4b4fac67ce9815470b8fe10219dc09bd8b1f"

    Save-VerifiedFile -Uri $gitUrl -Path "C:\Windows\Temp\$gitInstaller" -Sha256 $gitSha256
    Start-Process -FilePath "C:\Windows\Temp\$gitInstaller" -ArgumentList "/VERYSILENT /NORESTART /NOCANCEL /SP- /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /COMPONENTS=`"icons,ext\reg\shellhere,assoc,assoc_sh`"" -Wait -NoNewWindow
    Remove-Item -Path "C:\Windows\Temp\$gitInstaller" -Force -ErrorAction SilentlyContinue
}

# Refresh environment
$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

Write-Host "Git installed"

Write-Host "=== Development tools installation complete ==="
