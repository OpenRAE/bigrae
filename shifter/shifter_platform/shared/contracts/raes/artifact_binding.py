"""Generation-fenced artifact-satisfaction binding transport (#1580, ADR-034-R8).

When the Engine resolves an authored artifact requirement at launch, it fences
the decision -- the upstream satisfaction disclosure plus the concrete backend
image it selected -- into the immutable ``OperationInput`` so the provisioner
realizes exactly that binding without re-resolving, querying the mutable
registry, choosing a different candidate, or falling back (ADR-034-R8).

This is a **plain-data**, byte-free carrier: it holds the portable disclosure
identity (requirement id + ``ArtifactIdentity`` fields + mechanism/acquisition/
timing) for audit and verification and the concrete provider ``image_ref`` (+
optional sizing) the provisioner applies. It carries no credential, URL, bucket,
signed URL, payload bytes, or secret. It is stdlib-only on purpose: the
standalone provisioner image imports it without RAES, Django, or pydantic
(ADR-031-R1 -- the provisioner consumes plain data, never the raes contracts).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field

from shared.contracts.model_validation import CLOSED_MAPPING, NonBlankText, checked_by, one_of, validate_contract

from .image_policy import validate_management_ssh_port, validate_management_ssh_username, validate_provider_image_id

__all__ = ["MAX_ARTIFACT_BINDINGS", "ArtifactBinding", "ArtifactBindingError"]

# Bounded well within MAX_ENVELOPE_BYTES: one binding per node with an artifact
# requirement, never a registry dump.
MAX_ARTIFACT_BINDINGS = 256

_SHA256_DIGEST = re.compile(r"^sha256:[a-f0-9]{64}$")
_ACQUISITIONS = frozenset({"pull", "copy", "import", "local-lookup", "none"})
_TIMINGS = frozenset({"publication", "pack-ingestion", "backend-preparation", "realization"})


def _canonical_digest(value: str) -> str:
    """Require a canonical ``sha256:<64 hex>`` digest."""
    if not _SHA256_DIGEST.fullmatch(value):
        raise ValueError("must be a canonical 'sha256:<64 hex>' value")
    return value


_Text = Annotated[NonBlankText, Field(strict=True)]


class _Transport(BaseModel):
    """The closed transport row; sizing and management fields are optional."""

    model_config = CLOSED_MAPPING

    target: _Text
    requirement_id: _Text
    artifact_id: _Text
    version: _Text
    digest: Annotated[_Text, AfterValidator(_canonical_digest)]
    media_type: _Text
    mechanism: _Text
    acquisition: Annotated[_Text, one_of(_ACQUISITIONS)]
    timing: Annotated[_Text, one_of(_TIMINGS)]
    image_ref: _Text
    image_id: Annotated[Any, checked_by(validate_provider_image_id, "must be an immutable GCE numeric identity")] = ""
    machine_type: object = None
    disk_size_gb: Annotated[int | None, Field(strict=True, gt=0)] = None
    disk_type: object = None
    management_ssh_port: Annotated[
        Any, checked_by(validate_management_ssh_port, "must be an integer between 1 and 65535")
    ] = 22
    management_ssh_username: Annotated[
        Any, checked_by(validate_management_ssh_username, "must be a local OS username or blank")
    ] = ""


class ArtifactBindingError(Exception):
    """The fenced artifact binding is not a valid, bounded, byte-free row."""


@dataclass(frozen=True)
class ArtifactBinding:
    """One node's fenced artifact-satisfaction decision.

    ``target`` is the compiled provisioning node address the binding realizes;
    ``image_ref`` is the concrete backend image the provisioner applies. The
    remaining fields echo the upstream satisfaction disclosure for audit and
    fail-closed verification. Sizing is optional (blank/``None`` lets the backend
    apply its default).
    """

    target: str
    requirement_id: str
    artifact_id: str
    version: str
    digest: str
    media_type: str
    mechanism: str
    acquisition: str
    timing: str
    image_ref: str
    machine_type: str = ""
    disk_size_gb: int | None = None
    disk_type: str = ""
    image_id: str = ""
    management_ssh_port: int = 22
    management_ssh_username: str = ""

    @classmethod
    def from_transport(cls, raw: Mapping[str, Any]) -> ArtifactBinding:
        """Rebuild a binding from transport, rejecting unknown keys and bad shapes."""
        row = validate_contract(_Transport, raw, error=ArtifactBindingError, label="artifact binding")
        return cls(
            **row.model_dump(exclude={"image_id", "machine_type", "disk_type"}),
            image_id=row.image_id,
            machine_type=_optional_str(row.machine_type),
            disk_type=_optional_str(row.disk_type),
        )

    def to_transport(self) -> dict[str, Any]:
        """Return the JSON-serialisable, byte-free transport row."""
        return {
            **({"management_ssh_port": self.management_ssh_port} if self.management_ssh_port != 22 else {}),
            **({"management_ssh_username": self.management_ssh_username} if self.management_ssh_username else {}),
            "target": self.target,
            "requirement_id": self.requirement_id,
            "artifact_id": self.artifact_id,
            "version": self.version,
            "digest": self.digest,
            "media_type": self.media_type,
            "mechanism": self.mechanism,
            "acquisition": self.acquisition,
            "timing": self.timing,
            "image_ref": self.image_ref,
            "image_id": self.image_id,
            "machine_type": self.machine_type,
            "disk_size_gb": self.disk_size_gb,
            "disk_type": self.disk_type,
        }


def _optional_str(value: object) -> str:
    """Return a stripped string, or '' for absent/blank/non-string values."""
    return value if isinstance(value, str) and value.strip() else ""
