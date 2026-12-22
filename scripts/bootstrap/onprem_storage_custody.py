"""Private Ceph ownership custody, storage Pod contract custody, and offline key encryption."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from gcp_inputs import DeploymentInputError
from onprem_contract_custody import ContractCustody
from onprem_state import FoundationState, _private, _write, read_private_bytes, write_private_bytes
from onprem_types import JsonObject

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_RECOVERY_SCHEMA = "bigrae.storage-recovery.v1"
_CUSTODY_SCHEMA = "bigrae.storage-custody.v1"
_CONTRACTS_SCHEMA = "bigrae.storage-contracts.v1"
_JSON_SUFFIX = ".json"
_DISK_RECORD_KEYS = frozenset({"installation_id", "hardware_id", "data_disk_serial", "luks_uuid", "osd_id", "osd_fsid"})
MIN_RECOVERY_MATERIAL_LENGTH = 32


def _is_nonempty_str(value: object) -> bool:
    """Return True when value is a non-empty string."""
    return isinstance(value, str) and bool(value)


def _is_uuid_str(value: object) -> bool:
    """Return True when value is a lowercase-compatible canonical UUID string."""
    return isinstance(value, str) and _UUID_RE.fullmatch(value.lower()) is not None


def _valid_disk_record(record: object, installation_id: str) -> bool:
    """Verify one retained host OSD and LUKS disk ownership record."""
    if not isinstance(record, dict) or set(record) != _DISK_RECORD_KEYS:
        return False
    identity_ok = (
        record["installation_id"] == installation_id
        and _is_nonempty_str(record["hardware_id"])
        and _is_nonempty_str(record["data_disk_serial"])
    )
    osd_ok = (
        _is_uuid_str(record["luks_uuid"])
        and type(record["osd_id"]) is int
        and record["osd_id"] >= 0
        and _is_uuid_str(record["osd_fsid"])
    )
    return identity_ok and osd_ok


_LEGACY_CUSTODY_KEYS = frozenset(
    {
        "schema",
        "installation_id",
        "binding",
        "fsid",
        "disks_confirmed",
        "hosts",
        "storage_contracts_sha256",
    }
)
_CUSTODY_KEYS = _LEGACY_CUSTODY_KEYS | {"storage_ready"}


def _valid_storage_custody_header(value: dict[str, object], installation_id: str) -> bool:
    """Verify schema, installation binding, flags, and hosts mapping."""
    ready_ok = "storage_ready" not in value or type(value["storage_ready"]) is bool
    return (
        value["schema"] == _CUSTODY_SCHEMA
        and value["installation_id"] == installation_id
        and type(value["disks_confirmed"]) is bool
        and ready_ok
        and isinstance(value["hosts"], dict)
    )


def _valid_storage_custody_doc(value: object, installation_id: str) -> bool:
    """Verify schema, installation binding, FSID format, and host records on storage-custody.json."""
    if not isinstance(value, dict) or frozenset(value) not in (_LEGACY_CUSTODY_KEYS, _CUSTODY_KEYS):
        return False
    if not _valid_storage_custody_header(value, installation_id):
        return False
    fsid_ok = value["fsid"] is None or _is_uuid_str(value["fsid"])
    return fsid_ok and all(_valid_disk_record(item, installation_id) for item in value["hosts"].values())


class StorageCustody:
    """Retain Ceph FSID, OSD/LUKS disk identities, and storage contract digest in operator custody."""

    def __init__(self, state: FoundationState) -> None:
        """Load existing storage custody from the private state directory or initialize a blank record."""
        self.state = state
        self.path = state.path.parent / "storage-custody.json"
        if self.path.exists() or self.path.is_symlink():
            self.value = self._read()
        else:
            self.value: JsonObject = {
                "schema": _CUSTODY_SCHEMA,
                "installation_id": state.installation_id,
                "binding": state.value["binding"],
                "fsid": None,
                "disks_confirmed": False,
                "hosts": {},
                "storage_contracts_sha256": None,
                "storage_ready": False,
            }

    def _read(self) -> JsonObject:
        """Read and validate retained storage-custody.json."""
        try:
            value = json.loads(read_private_bytes(self.path, limit=131072))
            if not _valid_storage_custody_doc(value, self.state.installation_id):
                raise ValueError
            if "storage_ready" not in value:
                value = {**value, "storage_ready": False}
            return value
        except (OSError, ValueError, TypeError):
            raise DeploymentInputError("retained storage custody is unsafe, malformed, or bound elsewhere") from None

    def _commit(self, value: JsonObject, stage: str) -> None:
        """Persist updated storage custody and record a foundation journal checkpoint."""
        value = {**value, "binding": self.state.value["binding"]}
        _write(self.path, value)
        self.state.checkpoint(stage)
        self.value = value

    def confirm_disks(self) -> None:
        """Persist explicit operator consent before any raw-disk OSD preparation starts."""
        if not self.value["disks_confirmed"]:
            self._commit({**self.value, "disks_confirmed": True}, "storage-disks-confirmed")

    def record_cluster(self, fsid: str) -> None:
        """Bind the installation to one Ceph cluster FSID and refuse replacement."""
        normalized = fsid.strip().lower()
        if _UUID_RE.fullmatch(normalized) is None:
            raise DeploymentInputError("observed Ceph cluster FSID is malformed")
        if self.value["fsid"] is not None:
            if self.value["fsid"] != normalized:
                raise DeploymentInputError("observed Ceph cluster FSID differs from retained custody")
            return
        self._commit({**self.value, "fsid": normalized}, "storage-cluster-bound")

    def record_disk(
        self,
        host_name: str,
        *,
        hardware_id: str,
        data_disk_serial: str,
        luks_uuid: str,
        osd_id: int,
        osd_fsid: str,
    ) -> None:
        """Record one host's encrypted Ceph OSD ownership or verify it matches retained state."""
        candidate = {
            "installation_id": self.state.installation_id,
            "hardware_id": hardware_id,
            "data_disk_serial": data_disk_serial,
            "luks_uuid": luks_uuid.strip().lower(),
            "osd_id": osd_id,
            "osd_fsid": osd_fsid.strip().lower(),
        }
        if not _valid_disk_record(candidate, self.state.installation_id):
            raise DeploymentInputError("observed Ceph OSD disk metadata is incomplete or malformed")
        existing = self.value["hosts"].get(host_name)
        if existing is not None:
            if existing != candidate:
                raise DeploymentInputError("retained Ceph OSD disk ownership drifted; recovery is required")
            return
        hosts = {**copy.deepcopy(self.value["hosts"]), host_name: candidate}
        self._commit({**self.value, "hosts": hosts}, "storage-disk-" + host_name)

    def record_contracts(self, digest: str) -> None:
        """Update the retained content-addressed storage contract set reference."""
        if self.value["storage_contracts_sha256"] != digest:
            self._commit(
                {**self.value, "storage_contracts_sha256": digest, "storage_ready": False}, "retained-storage-contracts"
            )

    def mark_ready(self, *, expected_hosts: set[str]) -> None:
        """Persist explicit completed P03 readiness after encryption, bucket, and admission checks pass."""
        if not self.value["fsid"]:
            raise DeploymentInputError("storage cannot be marked ready without a recorded Ceph cluster FSID")
        if self.value["disks_confirmed"] is not True:
            raise DeploymentInputError("storage cannot be marked ready without confirmed OSD disk custody")
        if not self.value["storage_contracts_sha256"]:
            raise DeploymentInputError("storage cannot be marked ready without completed storage contracts")
        if not expected_hosts or not expected_hosts.issubset(self.value["hosts"]):
            raise DeploymentInputError("storage cannot be marked ready without retained OSD records for every host")
        if self.value["storage_ready"] is not True:
            self._commit({**self.value, "storage_ready": True}, "storage-ready")

    def retained_disks(self) -> dict[str, JsonObject]:
        """Return retained disk ownership records keyed by platform host name."""
        return copy.deepcopy(self.value["hosts"])


def retained_storage_disks(state: FoundationState) -> dict[str, JsonObject]:
    """Load retained Ceph disk ownership when storage custody exists."""
    path = state.path.parent / "storage-custody.json"
    if not (path.exists() or path.is_symlink()):
        return {}
    return StorageCustody(state).retained_disks()


def _valid_storage_contract_doc(
    value: object,
    *,
    expected_binding: str,
    allowed_duties: set[str],
    steady_duties: frozenset[str],
) -> bool:
    """Verify schema, binding, component keys, and completion completeness on a contract set."""
    if not isinstance(value, dict) or set(value) != {"schema", "binding", "sources", "components", "complete"}:
        return False
    header_ok = (
        value["schema"] == _CONTRACTS_SCHEMA
        and value["binding"] == expected_binding
        and isinstance(value["sources"], dict)
        and type(value["complete"]) is bool
    )
    components = value["components"]
    if not header_ok or not isinstance(components, dict) or not (set(components) <= allowed_duties):
        return False
    return not value["complete"] or steady_duties.issubset(components)


class StorageContractCustody:
    """Content-addressed storage Pod contracts, independent of completed P02 foundation contracts."""

    def __init__(self, state: FoundationState, *, accepted_bindings: set[str] | frozenset[str] | None = None) -> None:
        """Open private storage-contracts custody after verifying foundation contracts completed."""
        if ContractCustody(state).value["complete"] is not True:
            raise DeploymentInputError("foundation contracts must be complete before storage installation")
        self.state = state
        self.accepted_bindings = frozenset(accepted_bindings or {str(state.value["binding"])})
        self.storage = StorageCustody(state)
        self.directory = state.path.parent / "storage-contracts"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _private(descriptor, 0o700)
        finally:
            os.close(descriptor)
        digest = self.storage.value["storage_contracts_sha256"]
        self.value: JsonObject = (
            self.read(digest)
            if digest is not None
            else {
                "schema": _CONTRACTS_SCHEMA,
                "binding": state.value["binding"],
                "sources": {},
                "components": {},
                "complete": False,
            }
        )

    def _authorized_pre_p12_binding(self, auth_path: Path, storage_binding: str, expected: str) -> bool:
        """Return whether an operator-recorded pre-P12 storage binding marker matches."""
        if not auth_path.exists() or auth_path.is_symlink():
            return False
        auth_doc = json.loads(read_private_bytes(auth_path, limit=4096))
        return (
            isinstance(auth_doc, dict)
            and auth_doc.get("schema") == "bigrae.authorized-storage-binding.v1"
            and auth_doc.get("installation_id") == self.state.installation_id
            and auth_doc.get("storage_binding") == storage_binding
            and auth_doc.get("foundation_binding") == expected
        )

    def _expected_contract_binding(self, doc_binding: object) -> str:
        """Return the active foundation binding, or the authorized pre-P12 storage binding."""
        expected = self.state.value["binding"]
        storage_binding = self.storage.value.get("binding")
        if doc_binding == expected or not isinstance(storage_binding, str) or doc_binding != storage_binding:
            return expected
        auth_path = self.state.path.parent / "authorized-storage-binding.json"
        return storage_binding if self._authorized_pre_p12_binding(auth_path, storage_binding, expected) else expected

    def _check_predecessor_match(self, value: JsonObject, *, allow_retained_predecessor: bool) -> None:
        """Verify unchanged completed components when reading a retained predecessor contract."""
        if not allow_retained_predecessor or value["binding"] == self.state.value["binding"]:
            return
        ok = (
            hasattr(self, "value")
            and self.value.get("complete") is True
            and value["complete"] is True
            and value["components"] == self.value.get("components")
        )
        if not ok:
            raise ValueError

    def read(self, digest: str, *, allow_retained_predecessor: bool = False) -> JsonObject:
        """Read and verify one content-addressed storage contract set."""
        from onprem_storage_policy import STEADY_STORAGE_DUTIES, STORAGE_DUTIES, validate_storage_profile

        try:
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError
            data = read_private_bytes(self.directory / (digest + _JSON_SUFFIX))
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            value = json.loads(data)
            doc_binding = value.get("binding") if isinstance(value, dict) else None
            if (allow_retained_predecessor and isinstance(value, dict)) or doc_binding in self.accepted_bindings:
                expected = doc_binding
            else:
                expected = self._expected_contract_binding(doc_binding)
            if not _valid_storage_contract_doc(
                value,
                expected_binding=str(expected),
                allowed_duties=set(STORAGE_DUTIES),
                steady_duties=STEADY_STORAGE_DUTIES,
            ):
                raise ValueError
            self._check_predecessor_match(value, allow_retained_predecessor=allow_retained_predecessor)
            for component, profiles in value["components"].items():
                self._validate(component, profiles, validate_storage_profile)
            return value
        except (OSError, ValueError, TypeError, KeyError):
            raise DeploymentInputError("retained storage contracts are unsafe, changed, or bound elsewhere") from None

    @staticmethod
    def _validate(component: str, profiles: list[JsonObject], validator: object) -> None:
        """Validate all retained Pod profiles for one storage component duty."""
        from onprem_storage_policy import STORAGE_DUTIES, validate_storage_profile

        check = validate_storage_profile if validator is None else validator
        if component not in STORAGE_DUTIES or not isinstance(profiles, list) or not 1 <= len(profiles) <= 24:
            raise DeploymentInputError("storage component contract is not reviewed or exceeds its bound")
        for profile in profiles:
            check(profile)  # type: ignore[operator]
            if profile["component"] != component:
                raise DeploymentInputError("storage contract changes its component duty")

    @property
    def profiles(self) -> list[JsonObject]:
        """List every retained storage Pod profile in component order."""
        return [
            profile for component in sorted(self.value["components"]) for profile in self.value["components"][component]
        ]

    def steady_profiles(self) -> list[JsonObject]:
        """Return steady-state profiles excluding transient canary duties."""
        from onprem_storage_policy import TRANSIENT_BOOTSTRAP_DUTIES

        return [
            profile
            for component in sorted(self.value["components"])
            if component not in TRANSIENT_BOOTSTRAP_DUTIES
            for profile in self.value["components"][component]
        ]

    def source(self, name: str, source: JsonObject) -> None:
        """Retain one verified source record or refuse drift."""
        self._retain("sources", name, source)

    def retain(self, component: str, profiles: list[JsonObject], *, allow_superset: bool = False) -> None:
        """Validate and retain reviewed Pod profiles for one storage component duty."""
        self._validate(component, profiles, None)
        if allow_superset and component in self.value["components"] and not self.value["complete"]:
            existing = self.value["components"][component]
            if existing == profiles:
                return
            if not all(item in profiles for item in existing):
                raise DeploymentInputError("storage workload contract drift requires a separate recovery decision")
            value = copy.deepcopy(self.value)
            value["components"][component] = copy.deepcopy(profiles)
            self._commit(value)
            return
        self._retain("components", component, profiles)

    def _retain(self, field: str, name: str, candidate: object) -> None:
        """Store one immutable source or component entry before contract completion."""
        if name in self.value[field]:
            if self.value[field][name] != candidate:
                raise DeploymentInputError("storage workload contract drift requires a separate recovery decision")
            return
        if self.value["complete"]:
            raise DeploymentInputError("completed storage contracts cannot learn another component")
        value = copy.deepcopy(self.value)
        value[field][name] = copy.deepcopy(candidate)
        self._commit(value)

    def finish(self) -> None:
        """Mark the storage contract set complete once every steady-state duty is retained."""
        from onprem_storage_policy import STEADY_STORAGE_DUTIES

        if not set(STEADY_STORAGE_DUTIES).issubset(self.value["components"]):
            raise DeploymentInputError("storage component contract set is incomplete")
        if not self.value["complete"]:
            self._commit({**self.value, "complete": True})

    def prepare_binding_transition(self, new_binding: str) -> str:
        """Write the re-bound immutable P03 storage contract file without mutating custody pointers."""
        from onprem_storage_policy import STEADY_STORAGE_DUTIES

        if self.value["complete"] is not True or not set(STEADY_STORAGE_DUTIES).issubset(self.value["components"]):
            raise DeploymentInputError("storage contracts must be complete before extending the binding")
        transitioned: JsonObject = {**copy.deepcopy(self.value), "binding": new_binding}
        encoded = json.dumps(transitioned, sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        path = self.directory / (digest + _JSON_SUFFIX)
        if path.exists() or path.is_symlink():
            if read_private_bytes(path) != encoded:
                raise DeploymentInputError("storage contract content address was changed")
        else:
            _write(path, transitioned)
        return digest

    def commit_binding_transition(self, new_binding: str, digest: str) -> None:
        """Point storage-custody.json at the already-staged contract file after journal commit."""
        if self.state.value["binding"] != new_binding:
            raise DeploymentInputError("journal must commit the new binding before updating storage custody")
        value = self.read(digest)
        updated_storage = {**self.storage.value, "binding": new_binding, "storage_contracts_sha256": digest}
        _write(self.storage.path, updated_storage)
        self.storage.value = updated_storage
        self.value = value

    def authorize_binding_transition(self, new_binding: str) -> str:
        """Advance a completed storage contract set to an authorized successor binding."""
        if self.value["complete"] is not True:
            raise DeploymentInputError("only completed storage contracts may advance to a successor binding")
        if self.value["binding"] == new_binding:
            return str(self.storage.value["storage_contracts_sha256"])
        digest = self.prepare_binding_transition(new_binding)
        updated: JsonObject = {**self.value, "binding": new_binding}
        # Preserve storage_ready across a binding-only transition of identical completed contracts.
        self.storage._commit(
            {**self.storage.value, "storage_contracts_sha256": digest},
            "storage-contract-rebound",
        )
        self.value = updated
        return digest

    def _commit(self, value: JsonObject) -> None:
        """Write content-addressed contract JSON and update the pointer in storage custody."""
        encoded = json.dumps(value, sort_keys=True).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        path = self.directory / (digest + _JSON_SUFFIX)
        if path.exists() or path.is_symlink():
            if read_private_bytes(path) != encoded:
                raise DeploymentInputError("storage contract content address was changed")
        else:
            _write(path, value)
        self.storage.record_contracts(digest)
        self.value = value


def _derive_recovery_key(recovery_material: str, salt: bytes) -> bytes:
    """Derive a 256-bit AES wrapping key from operator recovery material with Scrypt."""
    secret = recovery_material.strip()
    if len(secret) < MIN_RECOVERY_MATERIAL_LENGTH:
        raise DeploymentInputError("recovery_material must be at least 32 characters for offline key wrapping")
    kdf = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1)
    return kdf.derive(secret.encode("utf-8"))


def _recovery_aad(installation_id: str, fsid: str) -> bytes:
    """Build deterministic AES-GCM associated data binding installation_id and Ceph FSID."""
    return json.dumps(
        {"schema": _RECOVERY_SCHEMA, "installation_id": installation_id, "fsid": fsid.strip().lower()},
        sort_keys=True,
    ).encode("utf-8")


def write_storage_recovery(
    state_root: Path,
    *,
    installation_id: str,
    fsid: str,
    recovery_material: str,
    keys: dict[str, str],
) -> Path:
    """Wrap OSD dm-crypt LUKS keys under operator recovery material with Scrypt and AES-256-GCM."""
    if not keys or any(not k or not v for k, v in keys.items()):
        raise DeploymentInputError("OSD encryption key readback is empty or incomplete")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    derived = _derive_recovery_key(recovery_material, salt)
    aad = _recovery_aad(installation_id, fsid)
    plaintext = json.dumps({"osd_luks_keys": keys}, sort_keys=True).encode("utf-8")
    ciphertext = AESGCM(derived).encrypt(nonce, plaintext, aad)
    envelope = {
        "schema": _RECOVERY_SCHEMA,
        "kdf": "scrypt-n32768-r8-p1",
        "aead": "aes-256-gcm",
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }
    path = state_root / "storage-recovery.enc"
    write_private_bytes(path, json.dumps(envelope, sort_keys=True).encode("utf-8"))
    return path


def read_storage_recovery(
    state_root: Path,
    *,
    installation_id: str,
    fsid: str,
    recovery_material: str,
) -> dict[str, str]:
    """Decrypt and authenticate retained OSD LUKS keys for offline recovery verification."""
    try:
        envelope = json.loads(read_private_bytes(state_root / "storage-recovery.enc", limit=131072))
        if (
            not isinstance(envelope, dict)
            or envelope.get("schema") != _RECOVERY_SCHEMA
            or envelope.get("kdf") != "scrypt-n32768-r8-p1"
            or envelope.get("aead") != "aes-256-gcm"
        ):
            raise ValueError
        salt = base64.b64decode(envelope["salt"], validate=True)
        nonce = base64.b64decode(envelope["nonce"], validate=True)
        ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
        derived = _derive_recovery_key(recovery_material, salt)
        plaintext = AESGCM(derived).decrypt(nonce, ciphertext, _recovery_aad(installation_id, fsid))
        payload = json.loads(plaintext.decode("utf-8"))
        keys = payload["osd_luks_keys"]
        if (
            not isinstance(keys, dict)
            or not keys
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in keys.items())
        ):
            raise ValueError
        return keys
    except (OSError, ValueError, KeyError, TypeError, InvalidTag):
        raise DeploymentInputError("storage recovery envelope could not be authenticated or decrypted") from None
