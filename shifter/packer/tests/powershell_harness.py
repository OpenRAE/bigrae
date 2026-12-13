"""Run a Windows guest script under PowerShell 7 with a fake C: drive.

A Windows-only command that PowerShell 7 on Linux does not have becomes a double
that logs its call. A test supplies other doubles in a prelude. The script reads
and writes real files under the fake drive, so a test checks the files that a
build would leave in the image.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

HARNESS = r"""
param([string]$Script, [string]$Prelude)
$ErrorActionPreference = 'Stop'
$PSStyle.OutputRendering = 'PlainText'
foreach ($drive in @('C', 'S', 'HKLM')) {
    $root = Join-Path $env:FAKE_ROOT $drive
    New-Item -ItemType Directory -Force -Path $root | Out-Null
    New-PSDrive -Name $drive -PSProvider FileSystem -Root $root -Scope Global | Out-Null
}
function global:Write-Call([string]$Name, [object[]]$Arguments) {
    $entry = @{ name = $Name; args = @($Arguments | ForEach-Object { "$_" }) }
    Add-Content -LiteralPath $env:CALL_LOG -Value (ConvertTo-Json -Compress -InputObject $entry)
}
$ExecutionContext.InvokeCommand.CommandNotFoundAction = {
    param($Name, $EventArgs)
    # PowerShell retries a missing name with a lowercase 'get-' prefix; log the name as written.
    $logged = $Name -creplace '^get-', ''
    $EventArgs.CommandScriptBlock = { Write-Call $logged $args }.GetNewClosure()
    $EventArgs.StopSearch = $true
}
# A test never waits for a retry delay.
function global:Start-Sleep { }
$ScriptArgs = @{}
. $Prelude
$global:LASTEXITCODE = 0
# A guest script starts with the Windows default; most scripts set Stop themselves.
$ErrorActionPreference = 'Continue'
try {
    & $Script @ScriptArgs
} catch {
    [Console]::Out.WriteLine("SCRIPT ERROR: $($_.Exception.Message)")
    exit 1
}
exit $LASTEXITCODE
"""


@dataclass(frozen=True)
class Run:
    returncode: int
    output: str
    calls: list[dict]
    drive: Path

    def called(self, name: str) -> list[list[str]]:
        return [call["args"] for call in self.calls if call["name"] == name]


def run_script(pwsh: str, script: Path, root: Path, prelude: str = "", env: dict | None = None) -> Run:
    """Run `script` with the fake drives under `root`; `prelude` defines doubles and $ScriptArgs."""
    root.mkdir(parents=True, exist_ok=True)
    harness = root / "harness.ps1"
    harness.write_text(HARNESS)
    prelude_path = root / "prelude.ps1"
    prelude_path.write_text(prelude)
    log = root / "calls.jsonl"
    log.touch()
    full_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "FAKE_ROOT": str(root),
        "CALL_LOG": str(log),
        **(env or {}),
    }
    result = subprocess.run(  # noqa: S603  # PowerShell runs a checked-in guest script
        [
            pwsh,
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(harness),
            "-Script",
            str(script),
            "-Prelude",
            str(prelude_path),
        ],
        capture_output=True,
        text=True,
        env=full_env,
        timeout=120,
        check=False,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines() if line]
    return Run(result.returncode, result.stdout + result.stderr, calls, root / "C")
