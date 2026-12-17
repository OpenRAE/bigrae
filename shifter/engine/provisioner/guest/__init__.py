"""Provider-neutral guest contracts: host-key bootstrap and realized instance output fields."""

from guest.host_keys import linux_host_key_script, windows_host_key_script
from guest.outputs import instance_field

__all__ = ["instance_field", "linux_host_key_script", "windows_host_key_script"]
