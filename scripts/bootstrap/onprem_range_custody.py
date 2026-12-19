"""Value-free P12 Proxmox range-host custody persisted under the exclusive foundation lock."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from gcp_inputs import DeploymentInputError
from onprem_state import FoundationState, _write, read_private_bytes
from onprem_types import JsonObject

RANGE_STATE_FILENAME = "range-hosts-state.json"
RANGE_STATE_SCHEMA = "bigrae.range-hosts-state.v1"
MAX_RANGE_STATE_BYTES = 256 * 1024
_TOP_LEVEL_KEYS = frozenset({"schema", "installation_id", "hosts", "pending_operations"})
_HOST_KEYS = frozenset(
    {
        "hardware_id",
        "machine_id",
        "pool_guid",
        "dataset",
        "encryption_root",
        "mirror_serials",
        "storage_id",
        "template_storage_id",
        "vm_pool_id",
        "runtime_token_id",
        "api_ca_sha256",
        "api_cert_not_after",
        "approved_images",
        "network_slots",
    }
)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_FORBIDDEN_KEY_FRAGMENTS = ("secret", "password", "private_key", "unlock_key", "token_value")


def _contains_forbidden_key(value: object) -> bool:
    """Reject any accidental secret-bearing field name anywhere in custody metadata."""
    if isinstance(value, dict):
        return any(
            any(fragment in str(key).lower() for fragment in _FORBIDDEN_KEY_FRAGMENTS) or _contains_forbidden_key(item)
            for key, item in value.items()
        )
    return isinstance(value, list) and any(_contains_forbidden_key(item) for item in value)


_REQUIRED_STR_FIELDS = (
    "hardware_id",
    "machine_id",
    "pool_guid",
    "dataset",
    "encryption_root",
    "storage_id",
    "template_storage_id",
    "vm_pool_id",
    "runtime_token_id",
)


def _valid_mirror_serials(value: object) -> bool:
    """Require exactly two non-empty mirror disk serial strings."""
    return isinstance(value, list) and len(value) == 2 and all(isinstance(m, str) and m for m in value)


def _valid_optional_sha256(value: object) -> bool:
    """Accept ``None`` or a lowercase 64-character hex SHA-256 digest."""
    return value is None or (isinstance(value, str) and _HEX64.fullmatch(value) is not None)


def _valid_host_record(record: object) -> bool:
    """Validate one host's value-free metadata record."""
    if not isinstance(record, dict) or set(record) != _HOST_KEYS:
        return False
    strings_ok = all(isinstance(record[field], str) for field in _REQUIRED_STR_FIELDS)
    not_after = record["api_cert_not_after"]
    meta_ok = (
        _valid_optional_sha256(record["api_ca_sha256"])
        and (not_after is None or isinstance(not_after, str))
        and isinstance(record["approved_images"], list)
        and isinstance(record["network_slots"], list)
    )
    return strings_ok and _valid_mirror_serials(record["mirror_serials"]) and meta_ok


def _valid_range_state(value: object, installation_id: str) -> bool:
    """Validate the top-level range-host custody document and forbid secret fields."""
    if not isinstance(value, dict) or set(value) != _TOP_LEVEL_KEYS:
        return False
    if _contains_forbidden_key(value):
        return False
    hosts = value["hosts"]
    pending = value["pending_operations"]
    return (
        value["schema"] == RANGE_STATE_SCHEMA
        and value["installation_id"] == installation_id
        and isinstance(hosts, dict)
        and isinstance(pending, dict)
        and all(isinstance(name, str) and _valid_host_record(item) for name, item in hosts.items())
    )


@dataclass
class RangeHostCustodyState:
    """Value-free range-host metadata bound to one installation lock."""

    state: FoundationState
    path: Path
    value: JsonObject

    @classmethod
    def load(cls, state: FoundationState) -> RangeHostCustodyState:
        """Load or initialize value-free range-host metadata for ``state.installation_id``."""
        path = state.path.parent / RANGE_STATE_FILENAME
        if path.exists() or path.is_symlink():
            try:
                value = json.loads(read_private_bytes(path, limit=256 * 1024))
                if not _valid_range_state(value, state.installation_id):
                    raise ValueError
            except (OSError, ValueError, TypeError):
                raise DeploymentInputError("range-host custody state is unsafe, malformed, or foreign") from None
        else:
            value = {
                "schema": RANGE_STATE_SCHEMA,
                "installation_id": state.installation_id,
                "hosts": {},
                "pending_operations": {},
            }
            _write(path, value)
        return cls(state=state, path=path, value=value)

    def retained_hosts(self) -> dict[str, dict[str, object]]:
        """Return a shallow copy of retained per-host custody records."""
        return dict(self.value["hosts"])

    def record_pending(self, host_name: str, operation: dict[str, str], *, stage: str) -> None:
        """Persist value-free intent before an external ZFS or token mutation for safe recovery."""
        pending = {**self.value["pending_operations"], host_name: dict(operation)}
        candidate = {**self.value, "pending_operations": pending}
        self._commit(candidate, stage)

    def clear_pending(self, host_name: str, *, stage: str) -> None:
        """Clear a reconciled pending operation after verified readback."""
        pending = {key: val for key, val in self.value["pending_operations"].items() if key != host_name}
        candidate = {**self.value, "pending_operations": pending}
        self._commit(candidate, stage)

    def pending_for(self, host_name: str) -> dict[str, str] | None:
        """Return any retained pending operation for ``host_name``."""
        entry = self.value["pending_operations"].get(host_name)
        return dict(entry) if isinstance(entry, dict) else None

    def _commit(self, candidate: JsonObject, stage: str) -> None:
        """Validate schema and 256 KiB bound, write atomically, and checkpoint."""
        if not _valid_range_state(candidate, self.state.installation_id):
            raise DeploymentInputError("range-host custody update failed schema validation")
        encoded = json.dumps(candidate, sort_keys=True).encode("utf-8")
        if len(encoded) > MAX_RANGE_STATE_BYTES:
            raise DeploymentInputError("range-host custody document exceeds its size bound")
        _write(self.path, candidate)
        self.state.checkpoint(stage)
        self.value = candidate

    def record_host(self, host_name: str, record: dict[str, object], *, stage: str) -> None:
        """Atomically persist one host's value-free metadata within the load size bound and checkpoint."""
        hosts = {**self.value["hosts"], host_name: record}
        candidate = {**self.value, "hosts": hosts}
        self._commit(candidate, stage)
