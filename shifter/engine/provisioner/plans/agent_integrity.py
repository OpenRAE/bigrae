"""Shared validation for verified guest installer plan inputs."""

import re
from typing import Any

from .base import SetupStep


def agent_install_steps(
    download_script: str, install_script: str, verify_script: str
) -> tuple[list[SetupStep], SetupStep]:
    """Use the same download, install, and verification stages on each guest OS."""
    return (
        [
            SetupStep(name="download_xdr_agent", script=download_script, timeout_seconds=300),
            SetupStep(name="install_xdr_agent", script=install_script, timeout_seconds=600),
        ],
        SetupStep(name="verify_xdr_agent", script=verify_script, timeout_seconds=120, is_verification=True),
    )


def agent_install_context(config: dict[str, Any]) -> dict[str, str]:
    """Require a retained SHA-256 before any installer script is rendered."""
    url = config.get("agent_presigned_url")
    if not isinstance(url, str) or not url:
        raise ValueError("config missing required key 'agent_presigned_url' for XDR install")
    digest = config.get("agent_sha256")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("Installer digest is missing or invalid")
    return {"agent_presigned_url": url, "agent_sha256": digest}
