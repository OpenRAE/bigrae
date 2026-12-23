"""Private, generation-bound operator journal and exclusive pre-cluster lock."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from gcp_inputs import DeploymentInputError
from onprem_types import JsonObject

_OPENBAO_STATE_KEYS = {
    "schema",
    "installation_id",
    "cluster_id",
    "share_sha256s",
    "listener_ca_sha256",
    "listener_cert_not_after",
    "root_token_revoked",
    "jwks_kids",
    "csr_sha256",
    "active_issuer_serial",
    "previous_issuer_serial",
    "rotations",
}
_MESSAGING_STATE_KEYS = {
    "schema",
    "installation_id",
    "rabbitmq_node_names",
    "erlang_cookie_sha256",
    "rabbitmq_admin_secret_sha256",
    "redis_password_sha256",
    "credential_set_sha256",
    "rabbitmq_tls_serial",
    "rabbitmq_previous_tls_serial",
    "redis_tls_serial",
    "redis_previous_tls_serial",
    "credential_generation",
    "verified_probes",
    "rotations",
}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _private(descriptor: int, mode: int) -> None:
    """Require that the operator owns the open file and that its mode is exactly the private mode."""
    value = os.fstat(descriptor)
    if value.st_uid != os.getuid() or stat.S_IMODE(value.st_mode) != mode:
        raise DeploymentInputError("foundation custody must be owned by the operator with private permissions")


def read_private_bytes(path: Path, *, limit: int = 2 * 1024 * 1024) -> bytes:
    """Use one private regular-file descriptor for hashing and parsing custody."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        _private(handle.fileno(), 0o600)
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise DeploymentInputError("foundation custody must be a regular private file")
        payload = handle.read(limit + 1)
        if len(payload) > limit:
            raise DeploymentInputError("foundation custody exceeds its bound")
        return payload


def _read(path: Path) -> JsonObject:
    """Read and validate the bounded private journal."""
    try:
        value = json.loads(read_private_bytes(path, limit=65536))
        if (
            not isinstance(value, dict)
            or set(value) != {"schema", "installation_id", "binding", "generation", "stage", "contracts_sha256"}
            or value["schema"] != "bigrae.foundation-journal.v1"
            or type(value["generation"]) is not int
            or value["generation"] < 0
            or not isinstance(value["stage"], str)
            or uuid.UUID(hex=value["installation_id"]).hex != value["installation_id"]
        ):
            raise ValueError
        return value
    except (OSError, ValueError, TypeError, AttributeError):
        raise DeploymentInputError("foundation journal is unsafe or malformed") from None


def recorded_stage(root: Path) -> str | None:
    """Return the last retained stage for a failure report, or None without a safe journal."""
    try:
        return _read(root / "journal.json")["stage"]
    except DeploymentInputError:
        return None


def _write(path: Path, payload: JsonObject) -> None:
    """Write the payload as canonical JSON to a private file."""
    write_private_bytes(path, json.dumps(payload, sort_keys=True).encode())


def write_private_bytes(path: Path, payload: bytes) -> None:
    """Commit durable private custody before its journal or remote effects."""
    descriptor, temporary = tempfile.mkstemp(prefix=".journal-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


@dataclass
class FoundationState:
    """One locked journal; checkpoints compare the retained generation."""

    path: Path
    value: JsonObject

    @property
    def installation_id(self) -> str:
        """Return the identity of the installation that owns this journal."""
        return self.value["installation_id"]

    @property
    def generation(self) -> int:
        """Return the count of committed journal checkpoints."""
        return self.value["generation"]

    @property
    def stage(self) -> str:
        """Return the last recorded bootstrap stage."""
        return self.value["stage"]

    def checkpoint(
        self,
        stage: str,
        *,
        contracts_sha256: str | None = None,
        binding: str | None = None,
    ) -> None:
        """Persist intent before an effect, preserving interrupted-operation evidence."""
        if _read(self.path) != self.value:
            raise DeploymentInputError("foundation journal generation changed; reconciliation is required")
        next_value = {**self.value, "generation": self.generation + 1, "stage": stage}
        if contracts_sha256 is not None:
            next_value["contracts_sha256"] = contracts_sha256
        if binding is not None:
            next_value["binding"] = binding
        _write(self.path, next_value)
        self.value = next_value


def _rebind_foundation_predecessor(state: FoundationState, *, binding: str, allowed_predecessors: set[str]) -> None:
    """Advance a completed foundation journal to a storage-extended configuration without relearning contracts."""
    from onprem_contract_custody import ContractCustody

    if (
        state.value["binding"] not in allowed_predecessors
        or (
            state.stage not in ("ready", "database-ready")
            and not state.stage.startswith(("openbao-", "range-", "identity-", "messaging-"))
            and state.stage != "transitioned-range-binding"
        )
        or state.value["contracts_sha256"] is None
    ):
        raise DeploymentInputError("foundation state belongs to different inventory or release inputs")
    custody = ContractCustody(state)
    if custody.value["complete"] is not True:
        raise DeploymentInputError("foundation bootstrap must reach readiness before storage installation")
    new_contracts_sha = custody.authorize_binding_transition(binding)
    state.checkpoint("storage-bound", contracts_sha256=new_contracts_sha, binding=binding)


def _optional_hex64(candidate: object) -> bool:
    """Return True when `candidate` is None or a 64-character lowercase SHA-256 hex digest."""
    return candidate is None or (isinstance(candidate, str) and _HEX64.fullmatch(candidate) is not None)


def _optional_str(candidate: object) -> bool:
    """Return True when `candidate` is None or a string."""
    return candidate is None or isinstance(candidate, str)


def _valid_openbao_lists(shares: object, kids: object) -> bool:
    """Validate Shamir share digest list and bounded JWKS key-identifier list."""
    if not isinstance(shares, list) or not isinstance(kids, list) or len(shares) not in (0, 3):
        return False
    shares_ok = all(isinstance(item, str) and _HEX64.fullmatch(item) is not None for item in shares)
    kids_ok = all(isinstance(item, str) and 1 <= len(item) <= 128 for item in kids)
    return shares_ok and kids_ok


def _valid_openbao_optional_fields(value: dict[str, object]) -> bool:
    """Validate optional string and SHA-256 metadata fields in `openbao-state.json`."""
    strings_ok = (
        _optional_str(value["cluster_id"])
        and _optional_str(value["listener_cert_not_after"])
        and _optional_str(value["active_issuer_serial"])
        and _optional_str(value["previous_issuer_serial"])
    )
    digests_ok = _optional_hex64(value["listener_ca_sha256"]) and _optional_hex64(value["csr_sha256"])
    return strings_ok and digests_ok


def _valid_openbao_state(value: object, installation_id: str) -> bool:
    """Validate safe, value-free OpenBao state metadata; never admit raw secrets."""
    if not isinstance(value, dict) or set(value) != _OPENBAO_STATE_KEYS:
        return False
    return (
        value["schema"] == "bigrae.openbao-state.v1"
        and value["installation_id"] == installation_id
        and type(value["root_token_revoked"]) is bool
        and isinstance(value["rotations"], dict)
        and _valid_openbao_lists(value["share_sha256s"], value["jwks_kids"])
        and _valid_openbao_optional_fields(value)
    )


@dataclass
class OpenbaoCustodyState:
    """Value-free OpenBao lifecycle metadata persisted under the exclusive foundation lock."""

    state: FoundationState
    path: Path
    value: JsonObject

    @classmethod
    def load(cls, state: FoundationState) -> OpenbaoCustodyState:
        """Load or initialize safe OpenBao state metadata bound to ``state.installation_id``."""
        path = state.path.parent / "openbao-state.json"
        if path.exists() or path.is_symlink():
            try:
                value = json.loads(read_private_bytes(path, limit=65536))
                if not _valid_openbao_state(value, state.installation_id):
                    raise ValueError
            except (OSError, ValueError, TypeError):
                raise DeploymentInputError("OpenBao custody state is unsafe, malformed, or foreign") from None
        else:
            value = {
                "schema": "bigrae.openbao-state.v1",
                "installation_id": state.installation_id,
                "cluster_id": None,
                "share_sha256s": [],
                "listener_ca_sha256": None,
                "listener_cert_not_after": None,
                # Boolean revocation status in value-free state metadata, not a token value.
                "root_token_revoked": False,  # nosec B105
                "jwks_kids": [],
                "csr_sha256": None,
                "active_issuer_serial": None,
                "previous_issuer_serial": None,
                "rotations": {},
            }
            _write(path, value)
        return cls(state=state, path=path, value=value)

    def update(self, stage: str, **fields: object) -> None:
        """Atomically persist updated value-free OpenBao metadata and advance the journal."""
        candidate = {**self.value, **fields}
        if not _valid_openbao_state(candidate, self.state.installation_id):
            raise DeploymentInputError("OpenBao custody update failed schema validation")
        _write(self.path, candidate)
        self.state.checkpoint(stage)
        self.value = candidate

    def record_initialized(self, *, share_sha256s: list[str], cluster_id: str | None) -> None:
        """Record verified Shamir share digests without storing any share payload."""
        if len(set(share_sha256s)) != 3:
            raise DeploymentInputError("OpenBao initialization requires three distinct share digests")
        self.update("openbao-initialized", share_sha256s=list(share_sha256s), cluster_id=cluster_id)


def canonical_binding_dump(dumped: JsonObject) -> JsonObject:
    """Strip optional ``messaging: null`` so pre-P06 journal hashes stay unchanged."""
    settings = dumped.get("settings")
    if isinstance(settings, dict) and settings.get("messaging") is None and "messaging" in settings:
        normalized_settings = {key: value for key, value in settings.items() if key != "messaging"}
        return {**dumped, "settings": normalized_settings}
    return dumped


def _valid_messaging_digests_and_serials(value: dict[str, object]) -> bool:
    """Validate optional digest and TLS serial fields in ``messaging-state.json``."""
    digest_keys = (
        "erlang_cookie_sha256",
        "rabbitmq_admin_secret_sha256",
        "redis_password_sha256",
        "credential_set_sha256",
    )
    serial_keys = (
        "rabbitmq_tls_serial",
        "rabbitmq_previous_tls_serial",
        "redis_tls_serial",
        "redis_previous_tls_serial",
    )
    return all(_optional_hex64(value[k]) for k in digest_keys) and all(_optional_str(value[k]) for k in serial_keys)


def _valid_messaging_nodes_and_probes(value: dict[str, object]) -> bool:
    """Validate stable RabbitMQ node-name list and boolean probe-result mapping."""
    nodes = value["rabbitmq_node_names"]
    probes = value["verified_probes"]
    nodes_ok = isinstance(nodes, list) and len(nodes) in (0, 3) and all(isinstance(n, str) and bool(n) for n in nodes)
    probes_ok = isinstance(probes, dict) and all(isinstance(k, str) and type(v) is bool for k, v in probes.items())
    return nodes_ok and probes_ok


def _valid_messaging_state(value: object, installation_id: str) -> bool:
    """Validate safe, value-free messaging state metadata; never admit raw secrets."""
    if not isinstance(value, dict) or set(value) != _MESSAGING_STATE_KEYS:
        return False
    return (
        value["schema"] == "bigrae.messaging-state.v1"
        and value["installation_id"] == installation_id
        and type(value["credential_generation"]) is int
        and value["credential_generation"] >= 0
        and isinstance(value["rotations"], dict)
        and _valid_messaging_nodes_and_probes(value)
        and _valid_messaging_digests_and_serials(value)
    )


@dataclass
class MessagingCustodyState:
    """Value-free RabbitMQ and Redis lifecycle metadata under the exclusive foundation lock."""

    state: FoundationState
    path: Path
    value: JsonObject

    @classmethod
    def load(cls, state: FoundationState) -> MessagingCustodyState:
        """Load or initialize safe messaging metadata bound to ``state.installation_id``."""
        path = state.path.parent / "messaging-state.json"
        if path.exists() or path.is_symlink():
            try:
                value = json.loads(read_private_bytes(path, limit=65536))
                if not _valid_messaging_state(value, state.installation_id):
                    raise ValueError
            except (OSError, ValueError, TypeError):
                raise DeploymentInputError("messaging custody state is unsafe, malformed, or foreign") from None
        else:
            marker_path = state.path.parent / "messaging-committed.json"
            if (
                marker_path.exists()
                or marker_path.is_symlink()
                or (state.stage.startswith("messaging-") and state.stage != "messaging-bound")
            ):
                raise DeploymentInputError(
                    "messaging metadata is missing after credential commitment; explicit recovery is required"
                )
            value = {
                "schema": "bigrae.messaging-state.v1",
                "installation_id": state.installation_id,
                "rabbitmq_node_names": [],
                "erlang_cookie_sha256": None,
                "rabbitmq_admin_secret_sha256": None,  # nosec B105
                "redis_password_sha256": None,  # nosec B105
                "credential_set_sha256": None,
                "rabbitmq_tls_serial": None,
                "rabbitmq_previous_tls_serial": None,
                "redis_tls_serial": None,
                "redis_previous_tls_serial": None,
                "credential_generation": 0,
                "verified_probes": {},
                "rotations": {},
            }
            _write(path, value)
        return cls(state=state, path=path, value=value)

    def update(self, stage: str, **fields: object) -> None:
        """Atomically persist updated value-free messaging metadata and advance the journal."""
        candidate = {**self.value, **fields}
        if not _valid_messaging_state(candidate, self.state.installation_id):
            raise DeploymentInputError("messaging custody update failed schema validation")
        _write(self.path, candidate)
        if candidate["credential_generation"] > 0 or candidate["credential_set_sha256"] is not None:
            marker_path = self.state.path.parent / "messaging-committed.json"
            if not (marker_path.exists() or marker_path.is_symlink()):
                _write(
                    marker_path,
                    {
                        "schema": "bigrae.messaging-committed.v1",
                        "installation_id": self.state.installation_id,
                        "credential_generation": candidate["credential_generation"],
                    },
                )
        self.state.checkpoint(stage)
        self.value = candidate


def _recover_pending_storage_rebind(state: FoundationState) -> None:
    """Finish an interrupted storage-contract pointer update once the journal holds the new binding."""
    from onprem_storage_custody import StorageCustody

    intent_path = state.path.parent / "storage-rebind-pending.json"
    if not (intent_path.exists() or intent_path.is_symlink()):
        return
    try:
        intent = json.loads(read_private_bytes(intent_path, limit=16384))
    except (OSError, ValueError, TypeError):
        raise DeploymentInputError("pending storage rebind intent is unsafe or unreadable") from None
    valid = (
        isinstance(intent, dict)
        and intent.get("schema") == "bigrae.storage-rebind-pending.v1"
        and intent.get("installation_id") == state.installation_id
        and _HEX64.fullmatch(str(intent.get("new_binding", ""))) is not None
        and _HEX64.fullmatch(str(intent.get("new_storage_sha", ""))) is not None
    )
    if not valid:
        raise DeploymentInputError("pending storage rebind intent is malformed or foreign")
    if state.value["binding"] == intent["new_binding"]:
        storage = StorageCustody(state)
        if storage.value["storage_contracts_sha256"] != intent["new_storage_sha"]:
            updated = {
                **storage.value,
                "binding": intent["new_binding"],
                "storage_contracts_sha256": intent["new_storage_sha"],
            }
            _write(storage.path, updated)
        intent_path.unlink(missing_ok=True)


def _verify_openbao_prerequisite(state: FoundationState) -> None:
    """Require initialized P04 OpenBao custody with revoked root token and active PKI issuer."""
    openbao_path = state.path.parent / "openbao-state.json"
    if not openbao_path.exists() or openbao_path.is_symlink():
        raise DeploymentInputError("messaging installation requires retained P04 openbao-state.json")
    try:
        openbao_data = json.loads(read_private_bytes(openbao_path, limit=65536))
    except (OSError, ValueError, TypeError):
        raise DeploymentInputError("messaging prerequisite custody is unsafe or unreadable") from None
    if not _valid_openbao_state(openbao_data, state.installation_id):
        raise DeploymentInputError("P04 OpenBao custody is invalid or belongs to another installation")
    if (
        openbao_data["root_token_revoked"] is not True
        or len(openbao_data["share_sha256s"]) != 3
        or not isinstance(openbao_data["active_issuer_serial"], str)
        or not openbao_data["active_issuer_serial"]
    ):
        raise DeploymentInputError("P04 OpenBao initialization, root revocation, and active PKI issuer must complete")


def _verify_storage_prerequisite(state: FoundationState, expected_hosts: Sequence[str]) -> None:
    """Require complete P03 storage custody, host coverage, and completed storage contracts."""
    from onprem_storage_custody import StorageContractCustody, StorageCustody

    storage = StorageCustody(state)
    if not storage.path.exists() or storage.path.is_symlink():
        raise DeploymentInputError("messaging installation requires retained P03 storage-custody.json")
    incomplete = (
        storage.value["disks_confirmed"] is not True
        or storage.value["fsid"] is None
        or storage.value["storage_contracts_sha256"] is None
    )
    if incomplete:
        raise DeploymentInputError("P03 storage custody is incomplete; finish storage installation first")
    if expected_hosts and not set(expected_hosts).issubset(storage.value["hosts"]):
        raise DeploymentInputError("P03 storage custody is missing one or more declared platform hosts")
    if StorageContractCustody(state).value["complete"] is not True:
        raise DeploymentInputError("P03 storage contracts must be complete before messaging installation")


def verify_messaging_prerequisites(state: FoundationState, *, expected_hosts: Sequence[str] = ()) -> None:
    """Validate completed P02 contracts, P03 storage custody/contracts, and P04 OpenBao custody."""
    from onprem_contract_custody import ContractCustody

    _recover_pending_storage_rebind(state)
    _verify_storage_prerequisite(state, expected_hosts)
    _verify_openbao_prerequisite(state)
    if state.value["contracts_sha256"] is None or ContractCustody(state).value["complete"] is not True:
        raise DeploymentInputError("foundation contracts must be complete before messaging installation")


def _rebind_messaging_predecessor(state: FoundationState, new_binding: str) -> None:
    """Advance a completed P03+P04 journal to include P06 messaging atomically and recoverably."""
    from onprem_contract_custody import ContractCustody
    from onprem_storage_custody import StorageContractCustody

    verify_messaging_prerequisites(state)
    custody = ContractCustody(state)
    storage_contracts = StorageContractCustody(state)
    # Stage both content-addressed contract files and durable intent before mutating journal.json.
    new_contracts_sha = custody.authorize_binding_transition(new_binding)
    new_storage_sha = storage_contracts.prepare_binding_transition(new_binding)
    intent_path = state.path.parent / "storage-rebind-pending.json"
    _write(
        intent_path,
        {
            "schema": "bigrae.storage-rebind-pending.v1",
            "installation_id": state.installation_id,
            "new_binding": new_binding,
            "new_storage_sha": new_storage_sha,
        },
    )
    state.checkpoint("messaging-bound", contracts_sha256=new_contracts_sha, binding=new_binding)
    storage_contracts.commit_binding_transition(new_binding, new_storage_sha)
    intent_path.unlink(missing_ok=True)


def _transition_foundation_binding(state: FoundationState, new_binding: str) -> None:
    """Authorize the narrow P02-to-P04 binding upgrade without discarding completed P02 contracts."""
    from onprem_contract_custody import ContractCustody

    if state.stage not in ("ready", "database-ready", "transitioned-openbao-binding") and not state.stage.startswith(
        ("openbao-", "identity-", "messaging-")
    ):
        raise DeploymentInputError("foundation bootstrap must reach ready before extending the journal binding")
    if state.value["contracts_sha256"] is None:
        raise DeploymentInputError("foundation contracts are missing; refusing binding transition")
    custody = ContractCustody(state)
    new_contracts_sha = custody.authorize_binding_transition(new_binding)
    state.checkpoint("transitioned-openbao-binding", contracts_sha256=new_contracts_sha, binding=new_binding)


def canonical_config_binding(config: object) -> str:
    """Compute a stable SHA-256 binding that omits unset P12 fields for pre-P12 compatibility."""
    return canonical_document_binding(config.model_dump(mode="json"))  # type: ignore[attr-defined]


def canonical_document_binding(document: JsonObject) -> str:
    """Compute the canonical binding of one dumped configuration document."""
    raw = dict(document)
    settings = dict(raw.get("settings", {}))
    if settings.get("messaging") is None:
        settings.pop("messaging", None)
    if settings.get("range_hosts") is None:
        settings.pop("range_hosts", None)
        inventory = dict(settings.get("inventory", {}))
        cleaned_hosts = []
        for host in inventory.get("range_hosts", []):
            item = dict(host)
            if item.get("range_transit_address") is None:
                item.pop("range_transit_address", None)
            if item.get("range_interface") is None:
                item.pop("range_interface", None)
            cleaned_hosts.append(item)
        if cleaned_hosts:
            inventory["range_hosts"] = cleaned_hosts
            settings["inventory"] = inventory
    raw["settings"] = settings
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def _record_authorized_storage_binding(state: FoundationState, new_binding: str) -> None:
    """Record the retained Ceph binding authorization independently of later journal stages."""
    storage_custody_path = state.path.parent / "storage-custody.json"
    if not storage_custody_path.exists() or storage_custody_path.is_symlink():
        return
    storage_doc = json.loads(read_private_bytes(storage_custody_path, limit=131072))
    storage_binding = storage_doc.get("binding")
    if isinstance(storage_binding, str) and _HEX64.fullmatch(storage_binding) is not None:
        _write(
            state.path.parent / "authorized-storage-binding.json",
            {
                "schema": "bigrae.authorized-storage-binding.v1",
                "installation_id": state.installation_id,
                "storage_binding": storage_binding,
                "foundation_binding": new_binding,
            },
        )


def _transition_range_binding(state: FoundationState, new_binding: str) -> None:
    """Authorize a narrow P01/P03/P04-to-P12 binding upgrade without mutating Ceph contract custody."""
    from onprem_contract_custody import ContractCustody

    if state.value["contracts_sha256"] is None:
        raise DeploymentInputError("foundation contracts are missing; refusing range binding transition")
    allowed = state.stage in (
        "ready",
        "database-ready",
        "transitioned-openbao-binding",
        "transitioned-range-binding",
    ) or state.stage.startswith(("openbao-", "range-", "identity-", "messaging-"))
    if not allowed:
        raise DeploymentInputError("foundation bootstrap must reach ready before range-host binding transition")
    custody = ContractCustody(state)
    _record_authorized_storage_binding(state, new_binding)
    new_contracts_sha = custody.authorize_binding_transition(new_binding)
    state.checkpoint("transitioned-range-binding", contracts_sha256=new_contracts_sha, binding=new_binding)


def _apply_journal_binding_transition(
    state: FoundationState,
    binding: str,
    storage_predecessors: set[str],
    openbao_predecessors: Sequence[str],
    messaging_predecessors: Sequence[str] = (),
    range_predecessors: Sequence[str] = (),
) -> None:
    """Rebind or transition an existing foundation journal when authorized by predecessor bindings."""
    current = state.value["binding"]
    if current == binding:
        return
    if storage_predecessors:
        _rebind_foundation_predecessor(state, binding=binding, allowed_predecessors=storage_predecessors)
        return
    if current in openbao_predecessors:
        _transition_foundation_binding(state, binding)
        return
    if current in messaging_predecessors:
        _rebind_messaging_predecessor(state, binding)
        return
    if current in range_predecessors:
        _transition_range_binding(state, binding)
        return
    raise DeploymentInputError("foundation state belongs to different inventory or release inputs")


def _normalize_predecessor_bindings(
    predecessor_binding: str | set[str] | frozenset[str] | None,
) -> set[str]:
    """Normalize optional single or set predecessor bindings into a mutable set."""
    if isinstance(predecessor_binding, str):
        return {predecessor_binding}
    if predecessor_binding is not None:
        return set(predecessor_binding)
    return set()


@contextmanager
def foundation_state(
    root: Path,
    *,
    binding: str,
    predecessor_binding: str | set[str] | frozenset[str] | None = None,
    allowed_predecessor_bindings: Sequence[str] = (),
    messaging_predecessor_bindings: Sequence[str] = (),
    allowed_range_predecessors: Sequence[str] = (),
) -> Iterator[FoundationState]:
    """Never unlink the lock inode or repair permissions on untrusted custody."""
    allowed_predecessors = _normalize_predecessor_bindings(predecessor_binding)
    descriptor = None
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _private(directory, 0o700)
        finally:
            os.close(directory)
        descriptor = os.open(root / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        _private(descriptor, 0o600)
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise DeploymentInputError("foundation lock must be a regular private file")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = root / "journal.json"
        if path.exists() or path.is_symlink():
            state = FoundationState(path, _read(path))
            _apply_journal_binding_transition(
                state,
                binding,
                allowed_predecessors,
                allowed_predecessor_bindings,
                messaging_predecessor_bindings,
                allowed_range_predecessors,
            )
        else:
            if allowed_predecessors or messaging_predecessor_bindings:
                raise DeploymentInputError("dependent installation requires an existing ready foundation journal")
            value = {
                "schema": "bigrae.foundation-journal.v1",
                "installation_id": uuid.uuid4().hex,
                "binding": binding,
                "generation": 0,
                "stage": "new",
                "contracts_sha256": None,
            }
            _write(path, value)
            state = FoundationState(path, value)
        yield state
    except OSError:
        raise DeploymentInputError("foundation custody is unsafe or another operation holds the lock") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
