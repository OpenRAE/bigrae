"""Private, generation-bound operator journal and exclusive pre-cluster lock."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from gcp_inputs import DeploymentInputError
from onprem_types import JsonObject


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

    def checkpoint(self, stage: str, *, contracts_sha256: str | None = None) -> None:
        """Persist intent before an effect, preserving interrupted-operation evidence."""
        if _read(self.path) != self.value:
            raise DeploymentInputError("foundation journal generation changed; reconciliation is required")
        next_value = {**self.value, "generation": self.generation + 1, "stage": stage}
        if contracts_sha256 is not None:
            next_value["contracts_sha256"] = contracts_sha256
        _write(self.path, next_value)
        self.value = next_value


@contextmanager
def foundation_state(root: Path, *, binding: str) -> Iterator[FoundationState]:
    """Never unlink the lock inode or repair permissions on untrusted custody."""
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
            value = _read(path)
            if value["binding"] != binding:
                raise DeploymentInputError("foundation state belongs to different inventory or release inputs")
        else:
            value = {
                "schema": "bigrae.foundation-journal.v1",
                "installation_id": uuid.uuid4().hex,
                "binding": binding,
                "generation": 0,
                "stage": "new",
                "contracts_sha256": None,
            }
            _write(path, value)
        yield FoundationState(path, value)
    except OSError:
        raise DeploymentInputError("foundation custody is unsafe or another operation holds the lock") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
