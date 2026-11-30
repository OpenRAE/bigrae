"""Replace the provisioner management key set on one guest (range credential rotation).

The management login connects with the current key and writes the complete
authorized key set. Rotation writes the current and the new key, proves the new
key, and then writes the new key alone. Public keys are not secret; each is
validated before it reaches a script.
"""

from __future__ import annotations

import re
from typing import Any

from guest_host_keys import MANAGEMENT_KEYS_MARKER

from .base import SetupStep

_PUBLIC_KEY = re.compile(r"ssh-rsa [A-Za-z0-9+/=]+")

LINUX_SET_MANAGEMENT_KEYS_SCRIPT = r"""#!/bin/bash
set -euo pipefail
umask 077
install -d -m 700 "$HOME/.ssh"
tmp=$(mktemp "$HOME/.ssh/authorized_keys.XXXXXX")
cat > "$tmp" <<'__SHIFTER_MANAGEMENT_KEYS__'
{{ management_authorized_keys }}
__SHIFTER_MANAGEMENT_KEYS__
chmod 600 "$tmp"
mv -f "$tmp" "$HOME/.ssh/authorized_keys"
echo "Management key set replaced"
"""

WINDOWS_SET_MANAGEMENT_KEYS_SCRIPT = r"""
$ErrorActionPreference = "Stop"
$Path = "C:\ProgramData\ssh\administrators_authorized_keys"
$Keys = @'
{{ management_authorized_keys }}
'@
Set-Content -Path $Path -Value $Keys -Encoding ascii
icacls $Path /inheritance:r /grant 'SYSTEM:(F)' /grant 'BUILTIN\Administrators:(F)' | Out-Null
Write-Output "Management key set replaced"
"""


class SetManagementKeysPlan:
    """Write the exact management key set for the connected management login."""

    def __init__(self, *, platform: str, public_keys: tuple[str, ...]) -> None:
        if platform not in ("linux", "windows"):
            raise ValueError(f"Unknown platform for SetManagementKeysPlan: {platform!r}")
        if not public_keys or any(not _PUBLIC_KEY.fullmatch(key) for key in public_keys):
            raise ValueError("SetManagementKeysPlan requires valid ssh-rsa public keys")
        self._platform = platform
        lines = (MANAGEMENT_KEYS_MARKER, *dict.fromkeys(public_keys)) if platform == "windows" else public_keys
        self._keys = "\n".join(dict.fromkeys(lines))

    @property
    def steps(self) -> list[SetupStep]:
        """Return the one step that writes the key set for the platform."""
        script = LINUX_SET_MANAGEMENT_KEYS_SCRIPT if self._platform == "linux" else WINDOWS_SET_MANAGEMENT_KEYS_SCRIPT
        return [SetupStep(name=f"set_management_keys_{self._platform}", script=script, timeout_seconds=120)]

    @property
    def verify_step(self) -> None:
        """The caller proves the new key with a separate connection."""
        return None

    def get_context(self, _context: object) -> dict[str, Any]:
        """Return the validated key set for the script template."""
        return {"management_authorized_keys": self._keys}
