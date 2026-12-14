"""Closed contracts for platform-owned GCP VM range-cell lifecycle operations.

Scenario deployment content crosses this boundary only as an existing persisted
artifact.  The platform contract owns admission, network bindings, lifecycle,
membership, and logical access; it deliberately has no role, operating-system,
image, or scenario-topology taxonomy.

This module stays dependency-light because the standalone provisioner image
imports it without loading Django or the platform schema graph.
"""

from __future__ import annotations

import hmac
import ipaddress
from copy import deepcopy
from typing import Annotated, Any, cast

from pydantic import AfterValidator, BaseModel, field_validator, model_validator

from shared.contracts.exceptions import ValidationError as RangeCellContractError
from shared.contracts.model_validation import CLOSED_STRICT, Port, PositiveInt, StrippedText, one_of, validate_contract
from shared.contracts.operation_envelope import canonical_payload_digest
from shared.contracts.persisted_envelope import PAYLOAD_KEY, SPEC_SCHEMA_KEY, SPEC_VERSION, SPEC_VERSION_KEY

CONTRACT_KEY = "shifter.gcp-vm-range-cell"
CONTRACT_VERSION = "1"
CAPABILITY = "live-fire-vm-range-cell"
PROVIDER = "gcp"
BACKEND = "gce"

_DIGEST_KEY = "digest"
_PERSISTED_ENVELOPE_FIELD = "persisted scenario envelope"

# Closed range egress vocabulary, mirrored inline from
# ``installation.range_egress.RangeEgressMode`` so the provisioner bundle need not
# load the installation/pydantic machinery (same pattern as
# ``shared.raes.operation_input``). ``egress_mode`` is an optional operation field
# for rolling-deploy compatibility (PLAT-238); absence resolves to ``status-quo``.
_VALID_EGRESS_MODES = frozenset({"status-quo", "deny-all", "allowlist", "none"})
_DEFAULT_EGRESS_MODE = "status-quo"
_LIFECYCLE_STATES = frozenset({"pending", "provisioning", "ready", "destroying", "destroyed", "failed"})
_ACCESS_CHANNELS = frozenset({"ssh", "rdp"})
_MAX_NETWORK_BINDING_ADDRESSES = 1 << 16

ContractDict = dict[str, Any]


def _exactly(expected: str, label: str) -> AfterValidator:
    """Return a validator that admits only one closed contract value."""

    def _check(value: str) -> str:
        """Admit ``value`` only if it equals ``expected``."""
        if value != expected:
            raise ValueError(f"must be {label}")
        return value

    return AfterValidator(_check)


def _member(choices: frozenset[str]) -> AfterValidator:
    """Return a validator that admits only a member of a closed vocabulary."""

    def _check(value: str) -> str:
        """Admit ``value`` only if it is one of ``choices``."""
        if value not in choices:
            raise ValueError("is unsupported")
        return value

    return AfterValidator(_check)


def _ipv4_network_within_slash16(value: str) -> str:
    """Return a canonical IPv4 network no larger than ``/16``."""
    try:
        network = ipaddress.ip_network(value, strict=True)
    except ValueError:
        raise ValueError("is not a network") from None
    if not isinstance(network, ipaddress.IPv4Network):
        raise ValueError("must be IPv4")
    if network.num_addresses > _MAX_NETWORK_BINDING_ADDRESSES:
        raise ValueError("is larger than /16")
    return str(network)


def _ip_address(value: str) -> str:
    """Require a resolved IP address."""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        raise ValueError("must be a resolved IP address") from None
    return value


def _secret_manager_ref(value: str) -> str:
    """Require a GCP Secret Manager reference, never a secret value."""
    if not (value.startswith("projects/") and "/secrets/" in value):
        raise ValueError("must be a GCP Secret Manager reference")
    return value


_State = Annotated[StrippedText, _member(_LIFECYCLE_STATES)]
_Channel = Annotated[StrippedText, _member(_ACCESS_CHANNELS)]


class _Envelope(BaseModel):
    """The scenario spec envelope fields."""

    model_config = CLOSED_STRICT

    spec_schema: StrippedText
    spec_version: StrippedText
    payload: dict[str, Any]


class _Artifact(_Envelope):
    """The scenario artifact: the envelope and its digest."""

    digest: StrippedText


class _Operation(BaseModel):
    """Operation correlation fields.

    ``egress_mode`` is optional (PLAT-238): a newer producer always emits the
    pinned effective posture, while an older request without it resolves to the
    compatibility ``status-quo`` (never a silent weakening, because ``none`` is
    always explicit). A present but unrecognized value fails closed at the wire.
    """

    model_config = CLOSED_STRICT

    request_id: StrippedText
    range_id: PositiveInt
    egress_mode: Annotated[str, one_of(_VALID_EGRESS_MODES)] = _DEFAULT_EGRESS_MODE


class _Admission(BaseModel):
    """The admission fields that select the GCP VM-cell backend."""

    model_config = CLOSED_STRICT

    provider: Annotated[StrippedText, _exactly(PROVIDER, repr(PROVIDER))]
    backend: Annotated[StrippedText, _exactly(BACKEND, repr(BACKEND))]


class _NetworkBinding(BaseModel):
    """One authored subnet bound to an IPv4 network."""

    model_config = CLOSED_STRICT

    subnet_ref: StrippedText
    cidr: Annotated[StrippedText, AfterValidator(_ipv4_network_within_slash16)]


class _AccessDeclaration(BaseModel):
    """One declared access target of the cell."""

    model_config = CLOSED_STRICT

    target_ref: StrippedText
    channel: _Channel


class _ContractHeader(BaseModel):
    """The contract key and version that every request and result carries."""

    model_config = CLOSED_STRICT

    contract: Annotated[str, _exactly(CONTRACT_KEY, repr(CONTRACT_KEY))]
    contract_version: Annotated[str, _exactly(CONTRACT_VERSION, f"version {CONTRACT_VERSION}")]
    capability: Annotated[str, _exactly(CAPABILITY, repr(CAPABILITY))]
    operation: _Operation


class _Request(_ContractHeader):
    """The only request shape the GCP VM-cell backend accepts."""

    admission: _Admission
    scenario_artifact: object
    network_bindings: list[_NetworkBinding]
    access_declarations: list[_AccessDeclaration]

    @model_validator(mode="after")
    def _distinct_bindings(self) -> _Request:
        """Reject duplicate subnet references, overlapping networks, and duplicate declarations."""
        networks: dict[str, ipaddress.IPv4Network] = {}
        for index, binding in enumerate(self.network_bindings):
            if binding.subnet_ref in networks:
                raise ValueError(f"has a duplicate subnet_ref in network_bindings: {binding.subnet_ref}")
            network = ipaddress.IPv4Network(binding.cidr)
            for subnet_ref, existing in networks.items():
                if network.overlaps(existing):
                    raise ValueError(f"network_bindings[{index}].cidr overlaps network binding for {subnet_ref}")
            networks[binding.subnet_ref] = network
        declared = [(item.target_ref, item.channel) for item in self.access_declarations]
        for target_ref, channel in declared:
            if declared.count((target_ref, channel)) > 1:
                raise ValueError(f"has a duplicate access declaration: {target_ref}/{channel}")
        return self


class _Cell(BaseModel):
    """The lifecycle state of the realized cell."""

    model_config = CLOSED_STRICT

    cell_id: StrippedText
    provider: Annotated[StrippedText, _exactly(PROVIDER, repr(PROVIDER))]
    backend: Annotated[StrippedText, _exactly(BACKEND, repr(BACKEND))]
    lifecycle_state: _State
    subnet_refs: list[StrippedText]

    @field_validator("subnet_refs")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        """Reject a duplicate subnet reference."""
        if len(value) != len(set(value)):
            raise ValueError("contains duplicates")
        return value


class _Member(BaseModel):
    """One realized cell member and its authored reference."""

    model_config = CLOSED_STRICT

    authored_ref: StrippedText
    resource_id: StrippedText
    subnet_ref: StrippedText
    lifecycle_state: _State


class _Access(BaseModel):
    """One realized access endpoint and its credential reference."""

    model_config = CLOSED_STRICT

    target_ref: StrippedText
    channel: _Channel
    address: Annotated[StrippedText, AfterValidator(_ip_address)]
    port: Port
    credential_ref: Annotated[StrippedText, AfterValidator(_secret_manager_ref)]


class _Result(_ContractHeader):
    """Lifecycle, membership, and access output, scoped to the cell's authored subnets."""

    cell: _Cell
    members: list[_Member]
    access: list[_Access]

    @model_validator(mode="after")
    def _scoped_membership(self) -> _Result:
        """Bind members to the cell's subnets and access to realized members, without duplicates."""
        authored = [member.authored_ref for member in self.members]
        resources = [member.resource_id for member in self.members]
        for member in self.members:
            if authored.count(member.authored_ref) > 1:
                raise ValueError(f"has a duplicate authored_ref in members: {member.authored_ref}")
            if resources.count(member.resource_id) > 1:
                raise ValueError(f"has a duplicate resource_id in members: {member.resource_id}")
            if member.subnet_ref not in self.cell.subnet_refs:
                raise ValueError(f"has a foreign subnet_ref in members: {member.subnet_ref}")
        endpoints = [(record.target_ref, record.channel) for record in self.access]
        for target_ref, channel in endpoints:
            if target_ref not in authored:
                raise ValueError(f"has a dangling target_ref in access: {target_ref}")
            if endpoints.count((target_ref, channel)) > 1:
                raise ValueError(f"has a duplicate access target/channel: {target_ref}/{channel}")
        return self


def _artifact_digest(envelope: ContractDict, field: str = "scenario artifact") -> str:
    """Return the versioned digest of a canonical envelope; its bytes keep literal Unicode."""
    try:
        return canonical_payload_digest(envelope, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise RangeCellContractError(f"{field} must be canonical JSON data") from exc


def _check_spec(schema: str, version: str, expected_schema: str) -> None:
    """Reject a different owning schema or an unsupported spec version."""
    if schema != expected_schema:
        raise RangeCellContractError(f"spec_schema mismatch: expected {expected_schema}, got {schema}")
    if version != SPEC_VERSION:
        raise RangeCellContractError(f"Unsupported spec_version: {version}")


def build_scenario_artifact(envelope: dict[str, object], *, expected_schema: str = "range_spec") -> ContractDict:
    """Canonically validate and bind a persisted scenario envelope to a digest.

    The full owning schema is imported only by this producer-side builder.  A
    standalone lifecycle consumer uses :func:`validate_scenario_artifact`, which
    remains dependency-light and verifies the already-minted digest without
    importing the scenario schema graph.
    """
    shape = validate_contract(_Envelope, envelope, error=RangeCellContractError, label=_PERSISTED_ENVELOPE_FIELD)
    _check_spec(shape.spec_schema, shape.spec_version, expected_schema)
    source = deepcopy(cast("ContractDict", envelope))
    try:
        from shared.contracts.schemas.persistence import validate_persisted_spec

        validated = validate_persisted_spec(source, expected_schema)
    except (LookupError, TypeError, ValueError) as exc:
        raise RangeCellContractError("persisted scenario envelope failed canonical validation") from exc
    # Digest the owning contract's normalized JSON representation.  This drops
    # fields ignored by legacy Pydantic defaults instead of blessing an
    # unvalidated extension bag as scenario intent.
    source[PAYLOAD_KEY] = validated.model_dump(mode="json")
    return source | {_DIGEST_KEY: _artifact_digest(source, _PERSISTED_ENVELOPE_FIELD)}


def validate_scenario_artifact(artifact: object, *, expected_schema: str = "range_spec") -> ContractDict:
    """Return a defensive copy of a valid digest-bound scenario artifact."""
    shape = validate_contract(_Artifact, artifact, error=RangeCellContractError, label="scenario_artifact")
    _check_spec(shape.spec_schema, shape.spec_version, expected_schema)
    candidate = deepcopy(cast("ContractDict", artifact))
    envelope = {key: candidate[key] for key in (SPEC_SCHEMA_KEY, SPEC_VERSION_KEY, PAYLOAD_KEY)}
    if not hmac.compare_digest(shape.digest, _artifact_digest(envelope)):
        raise RangeCellContractError("scenario artifact digest mismatch")
    return candidate


def build_gcp_vm_range_cell_request(
    *,
    request_id: str,
    range_id: int,
    scenario_artifact: dict[str, object],
    network_bindings: list[dict[str, object]],
    access_declarations: list[dict[str, object]] | None = None,
    egress_mode: str = _DEFAULT_EGRESS_MODE,
) -> ContractDict:
    """Build the only request shape accepted by the GCP VM-cell backend.

    ``egress_mode`` is the effective range egress posture pinned on the range
    (PLAT-238); it rides in the operation block so the cyberscript GCE cell plan
    realizes it (firewall + range-owned NAT) exactly like the RAES path.
    """
    return validate_gcp_vm_range_cell_request(
        {
            "contract": CONTRACT_KEY,
            "contract_version": CONTRACT_VERSION,
            "capability": CAPABILITY,
            "operation": {"request_id": request_id, "range_id": range_id, "egress_mode": egress_mode},
            "admission": {"provider": PROVIDER, "backend": BACKEND},
            "scenario_artifact": scenario_artifact,
            "network_bindings": network_bindings,
            "access_declarations": access_declarations or [],
        }
    )


def validate_gcp_vm_range_cell_request(value: object) -> ContractDict:
    """Validate and normalize a GCP VM range-cell request without side effects."""
    request = validate_contract(_Request, value, error=RangeCellContractError, label="range-cell request")
    normalized = request.model_dump()
    normalized["scenario_artifact"] = validate_scenario_artifact(request.scenario_artifact)
    return normalized


def is_gcp_vm_range_cell_request(value: object) -> bool:
    """Return whether ``value`` declares the GCP VM range-cell contract."""
    return isinstance(value, dict) and value.get("contract") == CONTRACT_KEY


def build_gcp_vm_range_cell_result(
    request: dict[str, object],
    *,
    cell_id: str,
    members: list[dict[str, object]],
    access: list[dict[str, object]],
    lifecycle_state: str = "ready",
) -> ContractDict:
    """Build a closed cell result without scenario semantics or secret values."""
    validated_request = validate_gcp_vm_range_cell_request(request)
    subnet_refs = [binding["subnet_ref"] for binding in validated_request["network_bindings"]]
    result = validate_gcp_vm_range_cell_result(
        {
            "contract": CONTRACT_KEY,
            "contract_version": CONTRACT_VERSION,
            "capability": CAPABILITY,
            "operation": validated_request["operation"],
            "cell": {
                "cell_id": cell_id,
                "provider": PROVIDER,
                "backend": BACKEND,
                "lifecycle_state": lifecycle_state,
                "subnet_refs": subnet_refs,
            },
            "members": members,
            "access": access,
        }
    )
    declared = {
        (declaration["target_ref"], declaration["channel"]) for declaration in validated_request["access_declarations"]
    }
    emitted = {(record["target_ref"], record["channel"]) for record in result["access"]}
    if emitted != declared:
        raise RangeCellContractError("range-cell result access does not match declared participant access")
    return result


def validate_gcp_vm_range_cell_result(value: object) -> ContractDict:
    """Validate and normalize range-cell lifecycle, membership, and access output."""
    return validate_contract(_Result, value, error=RangeCellContractError, label="range-cell result").model_dump()


__all__ = [
    "BACKEND",
    "CAPABILITY",
    "CONTRACT_KEY",
    "CONTRACT_VERSION",
    "PROVIDER",
    "RangeCellContractError",
    "build_gcp_vm_range_cell_request",
    "build_gcp_vm_range_cell_result",
    "build_scenario_artifact",
    "is_gcp_vm_range_cell_request",
    "validate_gcp_vm_range_cell_request",
    "validate_gcp_vm_range_cell_result",
    "validate_scenario_artifact",
]
