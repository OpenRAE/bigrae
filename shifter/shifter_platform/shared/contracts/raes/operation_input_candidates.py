"""Closed image-candidate projection carried by a RAES operation generation.

Only resolver columns cross the Engine-to-provisioner boundary. Registry
management metadata and unbounded candidate collections fail at parse time.
"""

from __future__ import annotations

from typing import Annotated, Any, get_args

from pydantic import AfterValidator, BaseModel, Field, TypeAdapter, ValidationInfo, model_validator

from shared.contracts.model_validation import CLOSED_MAPPING, checked_by, one_of, validate_contract
from shared.contracts.raes.image_policy import (
    validate_management_ssh_port,
    validate_management_ssh_username,
    validate_provider_image_id,
)
from shared.contracts.runtime_plugin_binding import GceDiskInterface, GceNicType

from .operation_input_identity import _KEY_SEPARATOR, RaesOperationInputError

MAX_IMAGE_CANDIDATES = 64
MAX_IMAGE_KEYS = 256
_HARDWARE_KEYS = frozenset({"nic_type", "disk_interface", "enable_secure_boot"})
_PRECONFIGURED = "preconfigured-machine-host"


def _non_blank(value: str) -> str:
    """Reject a blank string."""
    if not value.strip():
        raise ValueError("is invalid")
    return value


class _Candidate(BaseModel):
    """Exactly the registry columns the resolver consumes.

    This includes the optional participant-host fields of a preconfigured machine
    image and the non-default GCE hardware choices of a worker host image profile.
    The resolver reads the raw row, so this model is the gate, not the projection.
    """

    model_config = CLOSED_MAPPING

    image_id: Annotated[Any, checked_by(validate_provider_image_id, "must be an immutable GCE numeric identity")] = ""
    source_version: object
    image_ref: Annotated[str, Field(strict=True), AfterValidator(_non_blank)]
    machine_type: object
    disk_size_gb: object
    disk_type: object
    management_ssh_port: Annotated[
        Any, checked_by(validate_management_ssh_port, "must be an integer between 1 and 65535")
    ] = None
    management_ssh_username: Annotated[
        Any, checked_by(validate_management_ssh_username, "must be a local OS username or blank")
    ] = ""
    image_kind: Annotated[str, Field(strict=True), one_of(frozenset({"image", "machine-image"}))] = "image"
    bootstrap_capability: Annotated[str, Field(strict=True, min_length=1)] = "standard"
    participant_container_name: Annotated[str, Field(strict=True)] = ""
    participant_username: Annotated[str, Field(strict=True)] = ""
    participant_readiness_contract: Annotated[str, Field(strict=True)] = ""
    participant_readiness_manifest_sha256: Annotated[str, Field(strict=True)] = ""
    nic_type: object = "GVNIC"
    disk_interface: object = "NVME"
    enable_secure_boot: object = False

    @model_validator(mode="after")
    def _host_contract(self, info: ValidationInfo) -> _Candidate:
        """Require a complete host contract only for a preconfigured machine image."""
        participant_fields = (
            self.participant_container_name,
            self.participant_username,
            self.participant_readiness_contract,
            self.participant_readiness_manifest_sha256,
        )
        preconfigured = self.bootstrap_capability == _PRECONFIGURED
        if preconfigured and not all(participant_fields):
            raise ValueError("preconfigured host fields are incomplete")
        if not preconfigured and any(participant_fields):
            raise ValueError("participant host fields require a preconfigured host")
        if self.image_kind == "machine-image" and not preconfigured:
            raise ValueError("machine-image requires a preconfigured host")
        self._hardware_choices((info.context or {}).get("provider"))
        return self

    def _hardware_choices(self, provider: object) -> None:
        """Accept only non-default GCE boot-image choices; defaults never cross the boundary."""
        if _HARDWARE_KEYS.isdisjoint(self.model_fields_set):
            return
        if (
            provider != "gce"
            or self.image_kind != "image"
            # A present interface key must name a choice: empty is a default and never crosses.
            or self.nic_type not in get_args(GceNicType)[1:]
            or self.disk_interface not in get_args(GceDiskInterface)[1:]
            or self.enable_secure_boot is not False
        ):
            raise ValueError("hardware choices are invalid")


_CANDIDATE_SETS: TypeAdapter[dict[str, list[dict[str, Any]]]] = TypeAdapter(
    Annotated[
        dict[str, Annotated[list[dict[str, Any]], Field(max_length=MAX_IMAGE_CANDIDATES)]],
        Field(max_length=MAX_IMAGE_KEYS),
    ]
)


def _validated_candidates(value: object) -> dict[str, tuple[dict[str, Any], ...]]:
    """Validate the ``(provider, source_name)``-keyed candidate projection."""
    candidate_sets = validate_contract(
        _CANDIDATE_SETS, value, error=RaesOperationInputError, label="raes operation input image_candidates"
    )
    projected: dict[str, tuple[dict[str, Any], ...]] = {}
    for key, rows in candidate_sets.items():
        if key.count(_KEY_SEPARATOR) != 1 or not all(key.split(_KEY_SEPARATOR)):
            raise RaesOperationInputError(
                f"raes operation input image_candidates key '{key}' must be '<provider>:<source_name>'"
            )
        provider = key.split(_KEY_SEPARATOR)[0]
        for index, row in enumerate(rows):
            validate_contract(
                _Candidate,
                row,
                error=RaesOperationInputError,
                label=f"raes operation input image_candidates['{key}'][{index}]",
                context={"provider": provider},
            )
        projected[key] = tuple(rows)
    return projected
