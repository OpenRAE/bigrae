"""Dependency-light identity and shape checks for immutable operation inputs."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict

from shared.contracts.model_validation import validate_contract

_KEY_SEPARATOR = ":"
_NODE_RESOURCE_TYPE = "node"


@dataclass(frozen=True)
class RaesRangeIdentity:
    """Stable range naming and the original cloud-resource creation generation."""

    legacy_range_id: int
    resource_generation: str | None = None


class RaesOperationInputError(Exception):
    """The RAES operation input is not a valid, bounded projection."""


def image_lookup_key(*, source_name: str | None, os_family: str | None) -> str:
    """Return the registry lookup key for one plan node.

    The authored RAES ``source`` keys the lookup; a source-less node falls back
    to its ``os_family`` so the backend can supply a base OS image (ADR-032
    base-OS policy).

    This is the *single* rule. The Engine uses it to scope which registry rows
    it projects; the provisioner uses it to resolve each node against that
    projection. If the two derivations ever diverge, the Engine omits a key the
    provisioner later asks for and the image silently goes missing at
    realization -- so both sides call this, and neither re-derives it.
    """
    return (source_name or None) or (os_family or None) or ""


def candidate_key(provider: str, source_name: str) -> str:
    """Return the transport key for one ``(provider, source_name)`` candidate set."""
    return f"{provider}{_KEY_SEPARATOR}{source_name}"


#: A read-only view of a plan: it reads only the fields it names and leaves the
#: rest to the provisioner's fail-closed ``realization.plan.parse_plan``.
_PLAN_VIEW = ConfigDict(extra="ignore", frozen=True)


class _PlanNode(BaseModel):
    """The authored source of one plan node; other keys are ignored."""

    model_config = _PLAN_VIEW

    source: object = None


class _PlanSpec(BaseModel):
    """The plan node spec that carries the node."""

    model_config = _PLAN_VIEW

    # A falsy node (absent, null, or empty) is a node with no authored source.
    node: Annotated[_PlanNode | None, BeforeValidator(lambda value: value or None)] = None


class _PlanNodePayload(BaseModel):
    """The plan resource payload that carries the node spec."""

    model_config = _PLAN_VIEW

    spec: _PlanSpec
    os_family: object = None


class _PlanResource(BaseModel):
    """One plan resource as the image-key lookup reads it."""

    model_config = _PLAN_VIEW

    resource_type: object = None
    payload: object = None


class _PlanView(BaseModel):
    """The read-only plan view that image-key lookup uses."""

    model_config = _PLAN_VIEW

    resources: dict[str, _PlanResource] | None = None


def plan_image_lookup_keys(plan: object) -> tuple[str, ...]:
    """Return the distinct registry lookup keys a serialized plan references.

    Walks the serialized ``ProvisioningPlan`` resources, keeping node payloads
    only, and returns each node's :func:`image_lookup_key` in first-seen order
    with duplicates collapsed. Empty keys (a node with neither an authored
    source nor an ``os_family``) are dropped: they cannot select a registry row.
    A plan with no resources block yields no image lookups: validating the plan
    itself is the provisioner's fail-closed ``realization.plan.parse_plan``, and
    scoping the registry projection must not become a second plan parser.
    """
    view = validate_contract(_PlanView, plan, error=RaesOperationInputError, label="raes plan")
    keys: list[str] = []
    for address, resource in (view.resources or {}).items():
        if resource.resource_type != _NODE_RESOURCE_TYPE:
            continue
        label = f"raes plan resource '{address}' payload"
        payload = validate_contract(_PlanNodePayload, resource.payload, error=RaesOperationInputError, label=label)
        # A serialized node ``source`` is a mapping whose NAME selects the image
        # row (a bare string is the name); scope keys to the source, not os_family.
        source = payload.spec.node.source if payload.spec.node else None
        source_name = source.get("name") if isinstance(source, Mapping) else source
        key = image_lookup_key(
            source_name=_optional_str(source_name),
            os_family=_optional_str(payload.os_family),
        )
        if key and key not in keys:
            keys.append(key)
    return tuple(keys)


def _optional_str(value: object) -> str | None:
    """Return a non-empty string, or None for absent/blank/non-string values."""
    if isinstance(value, str) and value.strip():
        return value
    return None
