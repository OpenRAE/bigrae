"""RAES-free validation of the versioned plan envelope and its semantic metadata.

The version header selects a reviewed transport/producer pair before any payload
is read (ADR-032-R7). The envelope models then validate the carrier identities,
authority ledger, substrate constraints, and operations, and check them against
the resource map.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, StrictStr, StringConstraints, field_validator, model_validator
from shifter_adapter_sdk.runtime import canonical_digest

from realization.plan.composition import AccountPayload, ContentPayload
from realization.plan.resources import Resource
from realization.plan.topology import TopologyCarrier
from realization.plan.types import RaesPlanError
from realization.plan.values import NamedPayload
from realization.plan.wire import Bounded256, Bounded1024, ClosedWireModel, Sha256Digest, WireModel

CONTRACT_VERSION = "raes-provisioning-plan-v2"
PRODUCER_VERSION = "12.0.0"
PLAN_KIND = "raes_provisioning_plan"
_LEGACY_PAIR = ("raes-provisioning-plan-v1", "2.0.0")
# Retained ranges keep their original producer and resource identities. These
# reviewed v2 pairs are accepted only for cleanup, with the same wire checks.
_PREVIOUS_CLEANUP_PAIRS = (
    (CONTRACT_VERSION, "11.0.1"),
    (CONTRACT_VERSION, "10.7.2"),
    (CONTRACT_VERSION, "10.6.0"),
    (CONTRACT_VERSION, "10.2.0"),
    (CONTRACT_VERSION, "3.5.0"),
)
_MAX_ROWS = 65536
_RECURSIVE_CONSTRAINT_CONTRACT = "recursive-realization-constraint-v1"
_JSON_POINTER = r"^(?:/(?:[^~/]|~[01])*)+$"


class PlanHeader(WireModel):
    """The plan kind and version pair, read before any payload."""

    kind: Literal["raes_provisioning_plan"]
    contract_version: StrictStr
    raes_version: StrictStr


def select_version(header: PlanHeader, *, cleanup_only: bool) -> bool:
    """Accept only a reviewed version pair; return whether it is the legacy v1 pair.

    Fresh realization accepts only the current pair. Cleanup also accepts the
    previous reviewed pairs, so retained ranges can still be removed.
    """
    pair = (header.contract_version, header.raes_version)
    if cleanup_only and pair == _LEGACY_PAIR:
        return True
    if cleanup_only and pair in _PREVIOUS_CLEANUP_PAIRS:
        return False
    if header.contract_version != CONTRACT_VERSION:
        raise RaesPlanError("unsupported contract_version")
    if header.raes_version != PRODUCER_VERSION:
        raise RaesPlanError("unsupported raes_version")
    return False


class CarrierIdentity(ClosedWireModel):
    """The plan's realization-envelope identity."""

    contract_id: Literal["realization-envelope-v1"]
    envelope_id: Bounded256
    schema_version: Literal["realization-envelope/v1"]
    digest: Sha256Digest
    configuration_digest: Sha256Digest


class CarrierConfiguration(WireModel):
    """The selected carrier configuration; only its identity is read."""

    configuration_digest: StrictStr


class SelectedCarrier(ClosedWireModel):
    """The runtime-selected realization envelope; RAES semantics stay opaque."""

    schema_version: Literal["realization-envelope/v1"]
    contract_id: Literal["realization-envelope-v1"]
    id: StrictStr
    expression: dict[str, JsonValue]
    configuration: CarrierConfiguration
    concerns: list[JsonValue]
    digest: StrictStr


class RecursiveConstraintDocument(WireModel):
    """A RAES 10 recursive constraint document, checked by contract only."""

    contract_id: Literal["recursive-realization-constraint-v1"]


class AuthorityRow(ClosedWireModel):
    """One realization-authority ledger row.

    The RAES planner admits recursive constraint semantics against the backend
    manifest before dispatch. This consumer checks their shape and pairing only.
    """

    address: Bounded1024
    field_path: Bounded1024
    domain: Bounded1024
    requirement_kind: Bounded1024
    payload_pointer: Annotated[Bounded1024, StringConstraints(pattern=_JSON_POINTER)]
    mode: Literal["closed", "open", "exact", "constrained"]
    source: Literal["authored-leaf", "authored-scope", "apparatus-default", "legacy-default", "processor-derived"]
    provenance: Bounded1024 | None = None
    governing_scope: Bounded1024 | None = None
    verification_scope: Bounded1024 | None = None
    required_observation_strength: Bounded1024 | None = None
    bounds: Annotated[tuple[JsonValue, ...], Field(max_length=0)] = ()
    structure: dict[str, JsonValue] | None = None
    constraint_document: RecursiveConstraintDocument | None = None
    constraint_binding: Sha256Digest | None = None

    @model_validator(mode="after")
    def _paired_recursive_constraint(self) -> Self:
        """Require the recursive constraint document and its binding together."""
        if (self.constraint_document is None) != (self.constraint_binding is None):
            raise ValueError("realization_authority has a malformed recursive constraint")
        return self


class _SubstrateConstraint(ClosedWireModel):
    """A compute-substrate constraint; this VM backend reads only its domain."""

    address: StrictStr
    field_path: JsonValue
    concern: Literal["compute-substrate"]
    governing_scope: JsonValue
    provenance: JsonValue


class OpenConstraint(_SubstrateConstraint):
    """An open substrate constraint."""

    posture: Literal["open"]
    value_domain: None


class ExactVirtualMachine(ClosedWireModel):
    """An exact virtual-machine substrate domain."""

    kind: Literal["exact"]
    value: Literal["virtual-machine"]


class ExactConstraint(_SubstrateConstraint):
    """An exact substrate constraint that names the virtual-machine substrate."""

    posture: Literal["exact"]
    value_domain: ExactVirtualMachine


class EnumDomain(ClosedWireModel):
    """An enumerated substrate domain that permits the virtual-machine substrate."""

    kind: Literal["enum"]
    values: tuple[StrictStr, ...]

    @field_validator("values")
    @classmethod
    def _permits_virtual_machine(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Require the virtual-machine substrate in the enumeration."""
        if "virtual-machine" not in value:
            raise ValueError("realization_constraints do not permit the virtual-machine substrate")
        return value


class ConstrainedConstraint(_SubstrateConstraint):
    """A constrained substrate constraint."""

    posture: Literal["constrained"]
    value_domain: EnumDomain


SubstrateConstraint = Annotated[
    OpenConstraint | ExactConstraint | ConstrainedConstraint, Field(discriminator="posture")
]


class Operation(WireModel):
    """One fresh-create operation; its payload stays raw for equality."""

    address: StrictStr
    resource_type: StrictStr
    action: Literal["create", "unchanged"]
    payload: JsonValue
    refresh_dependencies: tuple[StrictStr, ...] = ()
    ordering_dependencies: tuple[StrictStr, ...] = ()


class LegacyEnvelope(PlanHeader):
    """The v1 cleanup view: resources only."""

    resources: dict[str, Resource]


class PlanEnvelope(LegacyEnvelope):
    """A reviewed v2 envelope with its semantic metadata."""

    operation_id: Annotated[StrictStr, StringConstraints(pattern=r"\S", max_length=128)] | None = None
    realization_envelope: CarrierIdentity | None = None
    backend_realization_envelope: SelectedCarrier | None = None
    realization_authority: Annotated[tuple[AuthorityRow, ...], Field(max_length=_MAX_ROWS, fail_fast=True)] = ()
    realization_constraints: Annotated[
        tuple[SubstrateConstraint, ...], Field(max_length=_MAX_ROWS, fail_fast=True)
    ] = ()
    operations: Annotated[tuple[Operation, ...], Field(max_length=_MAX_ROWS, fail_fast=True)] = ()

    @model_validator(mode="after")
    def _metadata_matches_resources(self) -> Self:
        """Join the carrier, authority, constraint, and operation metadata to the plan."""
        self._validate_selected_carrier()
        authority = [(row.address, row.field_path) for row in self.realization_authority]
        if len(authority) != len(set(authority)) or any(address not in self.resources for address, _ in authority):
            raise ValueError("realization_authority has an invalid resource identity")
        constrained = [row.address for row in self.realization_constraints]
        if len(constrained) != len(set(constrained)) or any(address not in self.resources for address in constrained):
            raise ValueError("realization_constraints have an invalid resource identity")
        operated = [operation.address for operation in self.operations]
        if len(operated) != len(set(operated)):
            raise ValueError("operations contain duplicate resource identities")
        for operation in self.operations:
            self._validate_operation(operation)
        return self

    def _validate_selected_carrier(self) -> None:
        """Require the selected carrier to match the plan identity."""
        selected, identity = self.backend_realization_envelope, self.realization_envelope
        if selected is None:
            return
        if identity is None:
            raise ValueError("backend_realization_envelope requires a plan identity")
        if (selected.id, selected.digest) != (identity.envelope_id, identity.digest):
            raise ValueError("backend_realization_envelope diverges from the plan identity")
        if selected.configuration.configuration_digest != identity.configuration_digest:
            raise ValueError("backend_realization_envelope has an invalid configuration identity")

    def _validate_operation(self, operation: Operation) -> None:
        """Require a fresh-create operation that repeats its resource exactly."""
        resource = self.resources.get(operation.address)
        if resource is None:
            raise ValueError("operations reference an unknown resource")
        if not _same_wire_value(operation.payload, resource.payload):
            raise ValueError("operations diverge from resource payloads")
        if operation.resource_type != resource.resource_type:
            raise ValueError("operations diverge from resource types")
        refresh, ordering = operation.refresh_dependencies, operation.ordering_dependencies
        # On a fresh create, each dependent is realized after its prerequisites.
        # No incremental reapply is supported by this reader.
        if not set(refresh) <= set(ordering) or refresh != resource.refresh_dependencies:
            raise ValueError("operations refresh_dependencies require fresh-create ordering")
        # An omitted resource list is empty; an explicit null never matches a list.
        expected = resource.ordering_dependencies if "ordering_dependencies" in resource.model_fields_set else ()
        if ordering != expected or any(item not in self.resources for item in ordering):
            raise ValueError("operations ordering_dependencies diverge from the complete plan")


def _same_wire_value(left: object, right: object) -> bool:
    """Compare two JSON values exactly: ``true`` never equals ``1``, and ``1`` never equals ``1.0``."""
    try:
        return canonical_digest(left) == canonical_digest(right)
    except (TypeError, ValueError):
        return False


def legacy_cleanup_view(payloads: dict[str, TopologyCarrier]) -> dict[str, TopologyCarrier]:
    """Normalize the v1 cleanup view; persisted bytes and identities stay intact.

    An unnamed resource takes its address leaf as its name, and a ``publickey``
    account reads as the ``key`` credential strategy.
    """
    return {address: _legacy_payload(address, payload) for address, payload in payloads.items()}


def _legacy_payload(address: str, payload: TopologyCarrier) -> TopologyCarrier:
    """Return the legacy view of one validated payload."""
    update: dict[str, object] = {}
    unnamed_resource = isinstance(payload, NamedPayload) and not payload.name and not payload.node_name
    if unnamed_resource or (isinstance(payload, ContentPayload) and not payload.name):
        update["name"] = address.rsplit(".", 1)[-1]
    if isinstance(payload, AccountPayload) and payload.spec.auth_method == "publickey":
        update["spec"] = payload.spec.model_copy(update={"auth_method": "key"})
    return payload.model_copy(update=update) if update else payload
