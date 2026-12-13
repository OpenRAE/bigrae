"""Cloud provider protocol definitions for the provisioner.

Re-exports canonical shared protocols from ``shared.contracts.cloud.types`` and
defines provisioner-only protocols.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from shared.contracts.cloud.types import (
    EventBus as EventBus,
)
from shared.contracts.cloud.types import (
    ObjectStorage as ObjectStorage,
)
from shared.contracts.cloud.types import (
    SecretContext as SecretContext,
)
from shared.contracts.cloud.types import (
    SecretsStore as SecretsStore,
)


@runtime_checkable
class ConfigStore(Protocol):
    """Protocol for configuration/parameter retrieval (SSM, etc.)."""

    def get_parameter(self, name: str) -> str: ...


@runtime_checkable
class DBAuth(Protocol):
    """Protocol for database authentication token generation (RDS IAM, Cloud SQL IAM, etc.)."""

    def generate_auth_token(
        self,
        hostname: str,
        port: int,
        username: str,
    ) -> str: ...


@runtime_checkable
class NetworkInventory(Protocol):
    """Protocol for network/subnet inventory and exhaustion alert publication."""

    def list_subnet_cidrs(self, network_id: str) -> list[str]: ...

    def publish_subnet_exhaustion_alarm(
        self,
        network_id: str,
        cidr_prefix: str,
        subnet_size: int,
    ) -> None: ...
