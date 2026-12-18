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
MIN_RECOVERY_MATERIAL_LENGTH = 32


def _valid_disk_record(record: object, installation_id: str) -> bool:
    return (
        isinstance(record, dict)
        and set(record) == {"installation_id", "hardware_id", "data_disk_serial", "luks_uuid", "osd_id", "osd_fsid"}
        and record["installation_id"] == installation_id
        and isinstance(record["hardware_id"], str)
        and bool(record["hardware_id"])
        and isinstance(record["data_disk_serial"], str)
        and bool(record["data_disk_serial"])
        and isinstance(record["luks_uuid"], str)
        and _UUID_RE.fullmatch(record["luks_uuid"].lower()) is not None
        and type(record["osd_id"]) is int
        and record["osd_id"] >= 0
        and isinstance(record["osd_fsid"], str)
        and _UUID_RE.fullmatch(record["osd_fsid"].lower()) is not None
    )


class StorageCustody:
    """Retain Ceph FSID, OSD/LUKS disk identities, and storage contract digest in operator custody."""

    def __init__(self, state: FoundationState) -> None:
        self.state = state
        self.path = state.path.parent / "storage-custody.json"
        if self.path.exists() or self.path.is_symlink():
            self.value = self._read()
        else:
            self.value: JsonObject = {
                "schema": "bigrae.storage-custody.v1",
                "installation_id": state.installation_id,
                "binding": state.value["binding"],
                "fsid": None,
                "disks_confirmed": False,
                "hosts": {},
                "storage_contracts_sha256": None,
            }

    def _read(self) -> JsonObject:
        try:
            value = json.loads(read_private_bytes(self.path, limit=131072))
            expected_keys = {
                "schema",
                "installation_id",
                "binding",
                "fsid",
                "disks_confirmed",
                "hosts",
                "storage_contracts_sha256",
            }
            if (
                not isinstance(value, dict)
                or set(value) != expected_keys
                or value["schema"] != "bigrae.storage-custody.v1"
                or value["installation_id"] != self.state.installation_id
                or type(value["disks_confirmed"]) is not bool
                or not isinstance(value["hosts"], dict)
                or (value["fsid"] is not None and _UUID_RE.fullmatch(str(value["fsid"]).lower()) is None)
                or not all(_valid_disk_record(item, self.state.installation_id) for item in value["hosts"].values())
            ):
                raise ValueError
            return value
        except (OSError, ValueError, TypeError):
            raise DeploymentInputError("retained storage custody is unsafe, malformed, or bound elsewhere") from None

    def _commit(self, value: JsonObject, stage: str) -> None:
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
            self._commit({**self.value, "storage_contracts_sha256": digest}, "retained-storage-contracts")

    def retained_disks(self) -> dict[str, JsonObject]:
        """Return retained disk ownership records keyed by platform host name."""
        return copy.deepcopy(self.value["hosts"])


def retained_storage_disks(state: FoundationState) -> dict[str, JsonObject]:
    """Load retained Ceph disk ownership when storage custody exists."""
    path = state.path.parent / "storage-custody.json"
    if not (path.exists() or path.is_symlink()):
        return {}
    return StorageCustody(state).retained_disks()


class StorageContractCustody:
    """Content-addressed storage Pod contracts, independent of completed P02 foundation contracts."""

    def __init__(self, state: FoundationState) -> None:
        if ContractCustody(state).value["complete"] is not True:
            raise DeploymentInputError("foundation contracts must be complete before storage installation")
        self.state = state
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
                "schema": "bigrae.storage-contracts.v1",
                "binding": state.value["binding"],
                "sources": {},
                "components": {},
                "complete": False,
            }
        )

    def read(self, digest: str) -> JsonObject:
        """Read and verify one content-addressed storage contract set."""
        from onprem_storage_policy import STEADY_STORAGE_DUTIES, STORAGE_DUTIES, validate_storage_profile

        try:
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError
            data = read_private_bytes(self.directory / (digest + ".json"))
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            value = json.loads(data)
            if (
                not isinstance(value, dict)
                or set(value) != {"schema", "binding", "sources", "components", "complete"}
                or value["schema"] != "bigrae.storage-contracts.v1"
                or value["binding"] != self.state.value["binding"]
                or not isinstance(value["sources"], dict)
                or type(value["complete"]) is not bool
                or not isinstance(value["components"], dict)
                or not (set(value["components"]) <= set(STORAGE_DUTIES))
                or (value["complete"] and not set(STEADY_STORAGE_DUTIES).issubset(value["components"]))
            ):
                raise ValueError
            for component, profiles in value["components"].items():
                self._validate(component, profiles, validate_storage_profile)
            return value
        except (OSError, ValueError, TypeError, KeyError):
            raise DeploymentInputError("retained storage contracts are unsafe, changed, or bound elsewhere") from None

    @staticmethod
    def _validate(component: str, profiles: list[JsonObject], validator: object) -> None:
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

    def _commit(self, value: JsonObject) -> None:
        encoded = json.dumps(value, sort_keys=True).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        path = self.directory / (digest + ".json")
        if path.exists() or path.is_symlink():
            if read_private_bytes(path) != encoded:
                raise DeploymentInputError("storage contract content address was changed")
        else:
            _write(path, value)
        self.storage.record_contracts(digest)
        self.value = value


def _derive_recovery_key(recovery_material: str, salt: bytes) -> bytes:
    secret = recovery_material.strip()
    if len(secret) < MIN_RECOVERY_MATERIAL_LENGTH:
        raise DeploymentInputError("recovery_material must be at least 32 characters for offline key wrapping")
    kdf = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1)
    return kdf.derive(secret.encode("utf-8"))


def _recovery_aad(installation_id: str, fsid: str) -> bytes:
    return json.dumps(
        {"schema": "bigrae.storage-recovery.v1", "installation_id": installation_id, "fsid": fsid.strip().lower()},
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
        "schema": "bigrae.storage-recovery.v1",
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
            or envelope.get("schema") != "bigrae.storage-recovery.v1"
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
