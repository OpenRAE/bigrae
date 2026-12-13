# Save-VerifiedFile: download a file and stop the build unless its SHA-256
# matches the pinned value. Packer uploads this file before each script that
# dot-sources it, and that script deletes it after it loads the function.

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
            Write-Warning "Download failed from $source"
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
