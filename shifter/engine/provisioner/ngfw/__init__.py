"""NGFW device lifecycle, polling, state, and Terraform adaptation."""

from ngfw.native_identity import native_owner_key
from ngfw.provisioning import run_ngfw_terraform
from ngfw.runtime import configure_ngfw_subnets, remove_ngfw_subnets, user_has_active_ranges
from ngfw.runtime_ops import run_ngfw_operation

__all__ = [
    "configure_ngfw_subnets",
    "native_owner_key",
    "remove_ngfw_subnets",
    "run_ngfw_operation",
    "run_ngfw_terraform",
    "user_has_active_ranges",
]
