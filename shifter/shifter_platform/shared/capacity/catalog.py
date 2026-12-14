"""Deployment-owned partition and metric catalog (PLAT-201).

The catalog is the allowlist. A partition exists because a deployment declared
it, and a metric is assessed because the catalog says how to measure it -- never
because an event name, a scenario, an organizer hint, or a mutable global
setting implied one.

Parsing is deliberately strict and fails loud at the composition root rather
than defaulting. A misspelled ``enforcment`` key that silently left a metric
advisory, or an out-of-range safety margin that silently clamped, would change
admission behaviour with no signal; a deployment that cannot express its
intended policy should refuse to boot instead.

It uses the standard library and the Pydantic contract helpers in ``shared.contracts``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from shared.capacity.contract import (
    CapacityMetricSpec,
    EnforcementMode,
    MeasurementSource,
    PartitionRef,
    ProviderMetricRef,
)
from shared.contracts.model_validation import CLOSED_MAPPING, StrippedText, one_of, validate_contract
from shared.contracts.operation_envelope import canonical_payload_digest


class CapacityCatalogError(ValueError):
    """Raised when the declared capacity catalog is malformed.

    Deployment configuration, not user input: the correct response is to fail
    closed at startup so the deployment is fixed, never to fall back to a
    partial catalog that admits events against metrics nobody meant to declare.
    """


@dataclass(frozen=True)
class CapacityCatalog:
    """Parsed, validated capacity policy for one deployment."""

    partitions: dict[str, PartitionRef] = field(default_factory=dict)
    policy_version: str = ""
    _metrics: dict[str, tuple[CapacityMetricSpec, ...]] = field(default_factory=dict)

    def metrics_for(self, partition_name: str) -> tuple[CapacityMetricSpec, ...]:
        """Return the metrics declared for ``partition_name`` (empty when unknown)."""
        return self._metrics.get(partition_name, ())


_Name = Annotated[StrippedText, Field(strict=True)]
_Cost = Annotated[float, Field(strict=True, ge=0)]


def _member_of(enum_cls: type[StrEnum]) -> AfterValidator:
    """Return a validator that admits only a value of ``enum_cls``."""
    return one_of(frozenset(member.value for member in enum_cls.__members__.values()))


class _ProviderRef(BaseModel):
    """The provider limit and usage references of one metric."""

    model_config = CLOSED_MAPPING

    limit_ref: _Name
    usage_ref: Annotated[str, Field(strict=True), AfterValidator(str.strip)] = ""


class _Partition(BaseModel):
    """One declared capacity partition and its provider."""

    model_config = CLOSED_MAPPING

    name: _Name
    provider: _Name
    account: _Name
    region: _Name
    backend: _Name
    policy_profile: _Name = "default"


class _Metric(BaseModel):
    """One metric entry.

    A safety-margin ratio of one or more would reserve the entire limit, so every
    assessment would fail regardless of real headroom. A negative cost would
    subtract from demand and could admit an event that does not fit. Both are
    configuration errors, never clamped values.
    """

    model_config = CLOSED_MAPPING

    name: _Name
    dimension: _Name
    unit: _Name
    partition: _Name
    source: Annotated[str, BeforeValidator(str), _member_of(MeasurementSource)]
    freshness_seconds: Annotated[int, Field(strict=True, gt=0)]
    safety_margin_ratio: Annotated[float, Field(strict=True, ge=0, lt=1)] = 0.0
    enforcement: Annotated[str, BeforeValidator(str), _member_of(EnforcementMode)] = EnforcementMode.ADVISORY.value
    provider_ref: _ProviderRef | None = None
    per_range_cost: _Cost = 0.0
    per_node_cost: _Cost = 0.0


class _Catalog(BaseModel):
    """The closed capacity catalog: its partitions and metrics."""

    model_config = CLOSED_MAPPING

    partitions: list[_Partition] = []
    metrics: list[_Metric] = []


def load_catalog(payload: Mapping[str, object]) -> CapacityCatalog:
    """Parse and validate a capacity catalog payload.

    Raises :class:`CapacityCatalogError` on any structural problem: unknown
    keys, missing required fields, out-of-range numbers, unknown enum values,
    duplicate names, or a metric pointing at a partition that was not declared.
    """
    catalog = validate_contract(_Catalog, payload, error=CapacityCatalogError, label="capacity catalog")
    partitions = _declared_partitions(catalog.partitions)
    metrics = _declared_metrics(catalog.metrics, partitions)
    return CapacityCatalog(
        partitions=partitions,
        policy_version=_fingerprint(partitions, metrics),
        _metrics=metrics,
    )


def load_catalog_json(raw: str) -> CapacityCatalog:
    """Parse a catalog from its JSON deployment representation."""
    text = (raw or "").strip()
    if not text:
        return CapacityCatalog(policy_version=_fingerprint({}, {}))
    try:
        decoded = json.loads(text)
    except ValueError as exc:
        raise CapacityCatalogError(f"capacity catalog is not valid JSON: {exc}") from exc
    return load_catalog(decoded)


def _declared_partitions(entries: list[_Partition]) -> dict[str, PartitionRef]:
    """Return the declared partition allowlist, rejecting a duplicate name."""
    partitions: dict[str, PartitionRef] = {}
    for entry in entries:
        if entry.name in partitions:
            raise CapacityCatalogError(f"duplicate partition name: {entry.name}")
        partitions[entry.name] = PartitionRef(**entry.model_dump())
    return partitions


def _declared_metrics(
    entries: list[_Metric],
    partitions: Mapping[str, PartitionRef],
) -> dict[str, tuple[CapacityMetricSpec, ...]]:
    """Bind each metric to a declared partition, rejecting a duplicate per partition."""
    by_partition: dict[str, list[CapacityMetricSpec]] = {}
    for entry in entries:
        if entry.partition not in partitions:
            raise CapacityCatalogError(f"metric targets undeclared partition: {entry.partition}")
        spec = CapacityMetricSpec(
            **entry.model_dump(exclude={"source", "enforcement", "provider_ref"}),
            source=MeasurementSource(entry.source),
            enforcement=EnforcementMode(entry.enforcement),
            provider_ref=ProviderMetricRef(**entry.provider_ref.model_dump()) if entry.provider_ref else None,
        )
        declared = by_partition.setdefault(entry.partition, [])
        if any(existing.name == spec.name for existing in declared):
            raise CapacityCatalogError(f"duplicate metric '{spec.name}' in partition '{entry.partition}'")
        declared.append(spec)
    return {name: tuple(specs) for name, specs in by_partition.items()}


def _fingerprint(
    partitions: Mapping[str, PartitionRef],
    metrics: Mapping[str, tuple[CapacityMetricSpec, ...]],
) -> str:
    """Return a stable version identifier for the parsed catalog.

    Order-insensitive so a reordered deployment file does not read as a policy
    change, but sensitive to every value that affects an admission decision, so
    an assessment record can be tied to the policy that produced it.
    """
    normalized = {
        "partitions": sorted(
            [[p.name, p.provider, p.account, p.region, p.backend, p.policy_profile] for p in partitions.values()]
        ),
        "metrics": sorted(
            [
                [
                    spec.partition,
                    spec.name,
                    spec.dimension,
                    spec.unit,
                    str(spec.source),
                    str(spec.freshness_seconds),
                    f"{spec.safety_margin_ratio:.6f}",
                    str(spec.enforcement),
                    spec.provider_ref.limit_ref if spec.provider_ref else "",
                    spec.provider_ref.usage_ref if spec.provider_ref else "",
                    f"{spec.per_range_cost:.6f}",
                    f"{spec.per_node_cost:.6f}",
                ]
                for specs in metrics.values()
                for spec in specs
            ]
        ),
    }
    return canonical_payload_digest(normalized).removeprefix("sha256:")[:16]
