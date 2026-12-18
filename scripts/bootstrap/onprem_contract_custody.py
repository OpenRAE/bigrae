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
from onprem_types import JsonObject

_CONTRACT_FILE_SUFFIX = ".json"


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

    def read(self, digest: str, *, allow_retained_predecessor: bool = False) -> JsonObject:
        """Load one content-addressed contract set and refuse any changed or foreign content."""
        try:
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError
            data = read_private_bytes(self.directory / (digest + _CONTRACT_FILE_SUFFIX))
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            value = json.loads(data)
            if not self._valid_contract_set(
                value, digest=digest, allow_retained_predecessor=allow_retained_predecessor
            ):
                raise ValueError
            for component, profiles in value["components"].items():
                self._validate(component, profiles)
            return value
        except (OSError, ValueError, TypeError, KeyError):
            raise DeploymentInputError(
                "retained foundation contracts are unsafe, changed, or bound elsewhere"
            ) from None

    def _binding_matches(self, value: JsonObject, *, digest: str, allow_retained_predecessor: bool) -> bool:
        """Accept either the active foundation binding or an authorized predecessor binding."""
        binding = value["binding"]
        if binding == self.state.value["binding"]:
            return True
        if allow_retained_predecessor and isinstance(binding, str) and len(binding) == 64:
            return True
        return bool(
            hasattr(self, "value")
            and bool(digest)
            and digest != self.state.value["contracts_sha256"]
            and self.value.get("complete") is True
            and value.get("complete") is True
            and value["components"] == self.value.get("components")
        )

    @staticmethod
    def _components_match_duties(components: object, *, complete: object) -> bool:
        """Verify retained component duties are a subset of reviewed duties and complete when marked complete."""
        if not isinstance(components, dict) or type(complete) is not bool:
            return False
        duty_set = set(DUTIES)
        return set(components) <= duty_set and (not complete or set(components) == duty_set)

    def _valid_contract_set(
        self, value: JsonObject, *, digest: str = "", allow_retained_predecessor: bool = False
    ) -> bool:
        """Require the exact schema, this binding, and only reviewed duties; a complete set has every duty."""
        if set(value) != {"schema", "binding", "sources", "components", "complete"}:
            return False
        return (
            value["schema"] == "bigrae.foundation-contracts.v1"
            and self._binding_matches(value, digest=digest, allow_retained_predecessor=allow_retained_predecessor)
            and isinstance(value["sources"], dict)
            and self._components_match_duties(value["components"], complete=value["complete"])
        )

    @property
    def profiles(self) -> list[JsonObject]:
        """List every retained Pod profile in component order."""
        return [
            profile for component in sorted(self.value["components"]) for profile in self.value["components"][component]
        ]

    def source(self, name: str, source: JsonObject) -> None:
        """Retain one source contract, or refuse a change to a retained one."""
        self._retain("sources", name, source)

    def retain(self, component: str, profiles: list[JsonObject]) -> None:
        """Validate and retain the reviewed Pod profiles of one component duty."""
        self._validate(component, profiles)
        self._retain("components", component, profiles)

    @staticmethod
    def _validate(component: str, profiles: list[JsonObject]) -> None:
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

    def authorize_binding_transition(self, new_binding: str) -> str:
        """Re-bind immutable completed P02 contracts when an authorized extension adds P04 inputs."""
        if not self.value["complete"] or set(self.value["components"]) != set(DUTIES):
            raise DeploymentInputError("foundation contracts must be complete before extending the binding")
        transitioned = {**copy.deepcopy(self.value), "binding": new_binding}
        encoded = json.dumps(transitioned, sort_keys=True).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        path = self.directory / (digest + _CONTRACT_FILE_SUFFIX)
        if path.exists() or path.is_symlink():
            if read_private_bytes(path) != encoded:
                raise DeploymentInputError("foundation contract content address was changed")
        else:
            _write(path, transitioned)
        self.value = transitioned
        return digest

    def _commit(self, value: JsonObject) -> None:
        encoded = json.dumps(value, sort_keys=True).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        path = self.directory / (digest + _CONTRACT_FILE_SUFFIX)
        if path.exists() or path.is_symlink():
            if read_private_bytes(path) != encoded:
                raise DeploymentInputError("foundation contract content address was changed")
        else:
            _write(path, value)
        self.state.checkpoint("retained-contracts", contracts_sha256=digest)
        self.value = value
