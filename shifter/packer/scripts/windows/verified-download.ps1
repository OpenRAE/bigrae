# Download a pinned build input and refuse it unless its SHA-256 matches.
#
# A Packer file provisioner uploads this file to
# C:\Windows\Temp\verified-download.ps1 before each script that downloads an
# installer, archive, or driver image. That script dot-sources it and deletes it.
# The expected hash is committed next to the pinned version in the calling
# script, so a changed upstream file stops the build before it runs.

function Invoke-VerifiedDownload {
    [CmdletBinding()]
    param(
        # One or more mirrors of the same file, tried in order.
        [Parameter(Mandatory)][string[]]$Uri,
        [Parameter(Mandatory)][ValidatePattern('^[0-9A-Fa-f]{64}$')][string]$Sha256,
        [Parameter(Mandatory)][string]$OutFile
    )
    $name = Split-Path -Leaf $OutFile
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    $downloaded = $false
    foreach ($candidate in $Uri) {
        try {
            Invoke-WebRequest -Uri $candidate -OutFile $OutFile -UseBasicParsing
            $downloaded = $true
            break
        } catch {
            Write-Information "Download of $name failed from $candidate" -InformationAction Continue
        }
    }
    if (-not $downloaded) {
        throw "FATAL: could not download $name"
    }
    $actual = (Get-FileHash -Path $OutFile -Algorithm SHA256).Hash
    if ($actual -ne $Sha256.ToUpperInvariant()) {
        Remove-Item -Path $OutFile -Force -ErrorAction SilentlyContinue
        throw "FATAL: $name SHA-256 is $actual, expected $($Sha256.ToUpperInvariant())"
    }
    Write-Information "$name SHA-256 verified" -InformationAction Continue
}
