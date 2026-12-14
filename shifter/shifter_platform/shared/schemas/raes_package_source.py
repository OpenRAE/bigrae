"""Shared-native validation contract for RAES package-source catalog records.

RAES package-source rows are *provenance-only*. They reference an authored RAES
package (path/key + version + digest), its lock artifact, the contract/profile
the package claims, bounded provenance, and a conformance status/report ref.
They MUST NOT carry raw RAES SDL, imported module bodies, generated content,
hydrated runtime specs, flags, credentials, tokens, or runtime config.

This module uses only the standard library, Pydantic, and ``shared.contracts``,
so it can validate at the model boundary without importing Django or ``cms``. See
``docs/adr/index.yaml``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, TypeAdapter

from shared.contracts.model_validation import CLOSED_STRICT, STRICT, validate_contract
from shared.contracts.schemas._raes_validation import (
    OptionalPlainRef,
    OptionalSha256Digest,
    RequiredPlainRef,
    Sha256Digest,
    json_size_limit,
)

# Bounded JSON value types allowed inside provenance.
Scalar = str | int | float | bool | None
ProvenanceValue = Scalar | list[Scalar]
Provenance = dict[str, ProvenanceValue]

# Extensible allowlists — the data-driven discriminator seam (repo vs
# object-backed source; the RAES contract kind; conformance readiness). Widen
# these module constants, not the call sites, when a new source or profile lands.
SOURCE_KINDS = frozenset({"repo", "object"})
CONTRACT_KINDS = frozenset({"raes"})
CONFORMANCE_STATUSES = frozenset({"pending", "passed", "failed"})

# Provenance is an *allowlist* of bounded reference keys. Anything else — sdl,
# module bodies, generated content, credentials, tokens, runtime config — is
# rejected by construction rather than by a fragile denylist.
PROVENANCE_KEYS = frozenset(
    {
        "repo",
        "commit",
        "ref",
        "tool",
        "tool_version",
        "conformance_report",
        "generated_at",
        "notes",
    }
)

_MAX_PROVENANCE_BYTES = 4096
_MAX_PROVENANCE_VALUE_LEN = 512
_MAX_PROVENANCE_LIST_LEN = 32
_FORBIDDEN_CHARS = ("\n", "\r", "\x00")


class RaesPackageSourceError(ValueError):
    """Raised when a package-source record violates the provenance-only contract."""


@dataclass(frozen=True)
class PackageSourceRecord:
    """Immutable bundle of package-source fields to validate as one unit.

    Grouping the fields keeps the validator's signature to a single argument
    and gives every field an explicit type.
    """

    source_kind: str
    contract_kind: str
    contract_profile: str
    package_ref: str
    package_version: str
    package_digest: str
    conformance_status: str
    lock_ref: str = ""
    lock_digest: str = ""
    conformance_report_ref: str = ""
    provenance: object = None


class _PackageReferences(BaseModel):
    """The reference and digest fields of a package-source record."""

    model_config = CLOSED_STRICT

    contract_profile: RequiredPlainRef
    package_ref: RequiredPlainRef
    package_version: RequiredPlainRef
    lock_ref: OptionalPlainRef
    conformance_report_ref: OptionalPlainRef
    package_digest: Sha256Digest
    lock_digest: OptionalSha256Digest


_PROVENANCE: TypeAdapter[dict[Any, Any]] = TypeAdapter(
    Annotated[dict[Any, Any], json_size_limit(_MAX_PROVENANCE_BYTES)], config=STRICT
)


def _validate_scalar(key: str, value: object) -> None:
    """Reject a provenance value that is not a bounded, single-line scalar."""
    # bool is a subclass of int; treat it (and None/int/float) as allowed scalars.
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        if len(value) > _MAX_PROVENANCE_VALUE_LEN:
            raise RaesPackageSourceError(f"provenance '{key}' value exceeds {_MAX_PROVENANCE_VALUE_LEN} characters")
        if any(ch in value for ch in _FORBIDDEN_CHARS):
            raise RaesPackageSourceError(f"provenance '{key}' value must be single-line, not embedded content")
        return
    raise RaesPackageSourceError(f"provenance '{key}' value must be a scalar or list of scalars")


def _check_provenance_entry(key: object, value: object) -> None:
    """Reject a provenance entry with a non-allowlisted key or an invalid value."""
    if not isinstance(key, str):
        raise RaesPackageSourceError("provenance keys must be strings")
    if key not in PROVENANCE_KEYS:
        raise RaesPackageSourceError(f"provenance key '{key}' is not an allowed reference key")
    if isinstance(value, list):
        if len(value) > _MAX_PROVENANCE_LIST_LEN:
            raise RaesPackageSourceError(f"provenance '{key}' list exceeds {_MAX_PROVENANCE_LIST_LEN} items")
        for item in value:
            _validate_scalar(key, item)
        return
    _validate_scalar(key, value)


def _validate_provenance(provenance: object) -> Provenance:
    """Validate bounded provenance: allowlisted keys, scalar/list values, size cap."""
    if provenance is None:
        return {}
    if not isinstance(provenance, dict):
        raise RaesPackageSourceError("provenance must be a JSON object")
    validate_contract(_PROVENANCE, provenance, error=RaesPackageSourceError, label="provenance")
    for key, value in provenance.items():
        _check_provenance_entry(key, value)
    return provenance


def validate_package_source(record: PackageSourceRecord) -> Provenance:
    """Validate a package-source record against the provenance-only contract.

    Raises:
        RaesPackageSourceError: on any violation.

    Returns:
        The validated provenance dict (``{}`` when ``record.provenance`` is ``None``).
    """
    if record.source_kind not in SOURCE_KINDS:
        raise RaesPackageSourceError(f"source_kind must be one of {sorted(SOURCE_KINDS)}")
    if record.contract_kind not in CONTRACT_KINDS:
        raise RaesPackageSourceError(f"contract_kind must be one of {sorted(CONTRACT_KINDS)}")
    if record.conformance_status not in CONFORMANCE_STATUSES:
        raise RaesPackageSourceError(f"conformance_status must be one of {sorted(CONFORMANCE_STATUSES)}")
    references = {name: getattr(record, name) for name in _PackageReferences.model_fields}
    validate_contract(_PackageReferences, references, error=RaesPackageSourceError, label="package source")
    return _validate_provenance(record.provenance)
