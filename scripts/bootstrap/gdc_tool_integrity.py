"""Validate operator-approved executable pins before GDC bootstrap effects."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bootstrap_core import GDCBootstrapConfig


def validate_workstation_tools(config: GDCBootstrapConfig) -> None:
    """Reject absent pins and values unsafe for the fixed bootstrap commands."""
    if re.fullmatch(r"\d[\w.+:~-]*", config.docker_package_version, flags=re.ASCII) is None:
        raise ValueError("An exact signed-repository Docker package version is required")
    if re.fullmatch(r"v\d+\.\d+\.\d+", config.kubectl_version, flags=re.ASCII) is None:
        raise ValueError("An exact kubectl version is required")
    for digest in (config.kubectl_sha256, config.bmctl_sha256):
        if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise ValueError("Approved kubectl and bmctl SHA-256 digests are required")
