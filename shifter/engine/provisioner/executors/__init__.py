"""Executors for running commands on remote targets.

Executors give one interface for command execution across the SSH
transports. The AWS API executor dispatches provider actions.
"""

from executors.guest_ssh import GuestSSHExecutor  # noqa: F401
from executors.ngfw_executor import NGFWExecutor  # noqa: F401
