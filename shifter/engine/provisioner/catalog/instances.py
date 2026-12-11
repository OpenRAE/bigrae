"""Environment-based AWS instance type getters for Shifter range provisioning.

Instance types (EC2 sizes like t3.medium) are configured via environment variables:
- KALI_INSTANCE_TYPE: Default instance type for Kali attacker instances
- VICTIM_INSTANCE_TYPE: Default instance type for victim instances
- WINDOWS_INSTANCE_TYPE: Default instance type for Windows instances (optional)
- DC_INSTANCE_TYPE: Default instance type for Domain Controller (optional, defaults to t3.large)
"""

import os


def _get_kali_instance_type() -> str:
    """Get default instance type for Kali from environment."""
    value = os.environ.get("KALI_INSTANCE_TYPE")
    if not value:
        raise ValueError("KALI_INSTANCE_TYPE environment variable is required")
    return value


def _get_victim_instance_type() -> str:
    """Get default instance type for victims from environment."""
    value = os.environ.get("VICTIM_INSTANCE_TYPE")
    if not value:
        raise ValueError("VICTIM_INSTANCE_TYPE environment variable is required")
    return value


def _get_windows_instance_type() -> str:
    """Get default instance type for Windows from environment."""
    # Windows defaults to VICTIM_INSTANCE_TYPE if not specified
    return os.environ.get("WINDOWS_INSTANCE_TYPE") or _get_victim_instance_type()


def _get_dc_instance_type() -> str:
    """Get default instance type for Domain Controller from environment."""
    # DC defaults to t3.large if not specified (needs more resources than typical victim)
    return os.environ.get("DC_INSTANCE_TYPE") or "t3.large"
