"""Shared validation for verified guest installer plan inputs."""

import re
from typing import Any


def agent_install_context(config: dict[str, Any]) -> dict[str, str]:
    """Require a retained SHA-256 before any installer script is rendered."""
    url = config.get("agent_presigned_url")
    if not isinstance(url, str) or not url:
        raise ValueError("config missing required key 'agent_presigned_url' for XDR install")
    digest = config.get("agent_sha256")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("Installer digest is missing or invalid")
    return {"agent_presigned_url": url, "agent_sha256": digest}
