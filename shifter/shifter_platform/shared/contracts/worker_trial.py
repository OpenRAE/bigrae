"""Closed input and receipt for the native ``worker-trial`` operations.

Engine writes the input; the provisioner reads it. The provisioner writes the
receipt; Engine applies it. No field carries a credential, a bucket name, or
scientific content. Staged files live in the provisioner's configured object
storage under fixed prefixes; their digests bind them to this operation.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.contracts.exceptions import ValidationError

TRIAL_INPUT_PREFIX = "trial-inputs/"
TRIAL_EXPORT_PREFIX = "trial-exports/"
STAGED_FILES = ("trial.json", "trial-unit.json", "scenario.sdl")
#: A staged file is at most the complete retained admission record bound.
MAX_STAGED_BYTES = 64 * 1024**2
MAX_ARCHIVE_BYTES = 8 * 1024**3

#: After the trial deadline: adapter drain, stop wait and archive copy, with margin.
RUN_OVERDUE_SECONDS = 2 * 3600

Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ObjectKey = Annotated[str, Field(min_length=1, max_length=512, pattern=r"^[A-Za-z0-9][A-Za-z0-9/._-]*$")]


class _Closed(BaseModel):
    """A frozen model that refuses unknown fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class StagedObject(_Closed):
    """One staged trial input object under the trial input prefix."""

    key: ObjectKey
    sha256: Sha256
    size_bytes: Annotated[int, Field(ge=1, le=MAX_STAGED_BYTES)]

    @model_validator(mode="after")
    def staged_prefix(self) -> Self:
        """Require staged trial input keys to stay within the input prefix."""
        if not self.key.startswith(TRIAL_INPUT_PREFIX) or ".." in self.key:
            raise ValueError("staged trial object is outside its prefix")
        return self


class WorkerTrialInput(_Closed):
    """One trial's native operation input."""

    trial_id: UUID
    generation: UUID
    range_request_id: UUID
    provision_operation_id: UUID
    deadline: Annotated[str, Field(min_length=20, max_length=40)]
    staged: dict[str, StagedObject]
    stop: bool = False
    #: The node address of the VM that runs the trial; empty for a one-VM worker.
    trial_host: str = Field(default="", max_length=256, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def complete_staging(self) -> Self:
        """Require all expected trial input files to be present."""
        if set(self.staged) != set(STAGED_FILES):
            raise ValueError("worker trial staging is incomplete")
        return self


class ArchiveObject(_Closed):
    """One exported trial archive object under the trial export prefix."""

    key: ObjectKey
    sha256: Sha256
    size_bytes: Annotated[int, Field(ge=1, le=MAX_ARCHIVE_BYTES)]

    @model_validator(mode="after")
    def export_prefix(self) -> Self:
        """Require exported trial archive keys to stay within the export prefix."""
        if not self.key.startswith(TRIAL_EXPORT_PREFIX) or ".." in self.key:
            raise ValueError("trial archive is outside its prefix")
        return self


class WorkerTrialReceipt(_Closed):
    """The observed trial state; ``archive`` is set only for a sealed export."""

    trial_id: UUID
    state: Literal["prepared", "running", "exited"]
    exit_code: Annotated[int, Field(ge=0, le=255)] | None = None
    sealed: bool = False
    archive: ArchiveObject | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Require exit codes only on exited trials and archives only on sealed trials."""
        if (self.state == "exited") != (self.exit_code is not None):
            raise ValueError("only an exited trial reports an exit code")
        if self.archive is not None and not self.sealed:
            raise ValueError("only a sealed trial has an archive")
        return self


def parse_worker_trial_input(payload: object) -> WorkerTrialInput:
    """Validate a native ``worker-trial`` operation input."""
    return WorkerTrialInput.model_validate(payload)


def parse_worker_trial_receipt(payload: object) -> WorkerTrialReceipt:
    """Validate a closed ``worker-trial`` operation receipt."""
    return WorkerTrialReceipt.model_validate(payload)


def parse_worker_trial_result(payload: dict[str, Any], _spec: object) -> dict[str, Any]:
    """Return the closed receipt of a terminal ``worker-trial`` operation result."""
    try:
        return parse_worker_trial_receipt(payload).model_dump(mode="json")
    except ValueError:
        raise ValidationError("Worker trial receipt unavailable") from None
