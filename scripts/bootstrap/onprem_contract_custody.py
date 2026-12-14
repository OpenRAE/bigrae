"""Content-addressed native contracts committed before admission changes."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re

from gcp_inputs import DeploymentInputError
from onprem_policy import DUTIES, _validate_profile
from onprem_state import FoundationState, _private, _write, read_private_bytes


class ContractCustody:
    """Append reviewed bootstrap duties; never replace a retained live contract."""

    def __init__(self, state: FoundationState) -> None:
        self.state = state
        self.directory = state.path.parent / "contracts"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _private(descriptor, 0o700)
        finally:
            os.close(descriptor)
        digest = state.value["contracts_sha256"]
        self.value = (
            self.read(digest)
            if digest is not None
            else {
                "schema": "bigrae.foundation-contracts.v1",
                "binding": state.value["binding"],
                "sources": {},
                "components": {},
                "complete": False,
            }
        )

    def read(self, digest: str) -> dict:
        """Load one content-addressed contract set and refuse any changed or foreign content."""
        try:
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError
            data = read_private_bytes(self.directory / (digest + ".json"))
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            value = json.loads(data)
            if (
                set(value) != {"schema", "binding", "sources", "components", "complete"}
                or value["schema"] != "bigrae.foundation-contracts.v1"
                or value["binding"] != self.state.value["binding"]
                or not isinstance(value["sources"], dict)
                or type(value["complete"]) is not bool
                or not isinstance(value["components"], dict)
                or not set(value["components"]).issubset(DUTIES)
                or (value["complete"] and set(value["components"]) != set(DUTIES))
            ):
                raise ValueError
            for component, profiles in value["components"].items():
                self._validate(component, profiles)
            return value
        except (OSError, ValueError, TypeError, KeyError):
            raise DeploymentInputError(
                "retained foundation contracts are unsafe, changed, or bound elsewhere"
            ) from None

    @property
    def profiles(self) -> list[dict]:
        """List every retained Pod profile in component order."""
        return [
            profile for component in sorted(self.value["components"]) for profile in self.value["components"][component]
        ]

    def source(self, name: str, source: dict) -> None:
        """Retain one source contract, or refuse a change to a retained one."""
        self._retain("sources", name, source)

    def retain(self, component: str, profiles: list[dict]) -> None:
        """Validate and retain the reviewed Pod profiles of one component duty."""
        self._validate(component, profiles)
        self._retain("components", component, profiles)

    @staticmethod
    def _validate(component: str, profiles: list[dict]) -> None:
        if component not in DUTIES or not isinstance(profiles, list) or not 1 <= len(profiles) <= 16:
            raise DeploymentInputError("native component contract is not reviewed or exceeds its bound")
        for profile in profiles:
            _validate_profile(profile)
            if profile["component"] != component:
                raise DeploymentInputError("native contract changes its component duty")

    def _retain(self, field: str, name: str, candidate: object) -> None:
        if name in self.value[field]:
            if self.value[field][name] != candidate:
                raise DeploymentInputError("native foundation contract drift requires a separate recovery decision")
            return
        if self.value["complete"]:
            raise DeploymentInputError("completed foundation contracts cannot learn another component")
        value = copy.deepcopy(self.value)
        value[field][name] = copy.deepcopy(candidate)
        self._commit(value)

    def finish(self) -> None:
        """Mark the contract set complete when every reviewed duty has its contract."""
        if set(self.value["components"]) != set(DUTIES):
            raise DeploymentInputError("foundation component contract set is incomplete")
        if not self.value["complete"]:
            self._commit({**self.value, "complete": True})

    def _commit(self, value: dict) -> None:
        encoded = json.dumps(value, sort_keys=True).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        path = self.directory / (digest + ".json")
        if path.exists() or path.is_symlink():
            if read_private_bytes(path) != encoded:
                raise DeploymentInputError("foundation contract content address was changed")
        else:
            _write(path, value)
        self.state.checkpoint("retained-contracts", contracts_sha256=digest)
        self.value = value
