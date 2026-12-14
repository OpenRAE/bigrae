"""Expected trial archive identity and the bounded JSON parser for archive readers.

Archive readers and record validation import these declarations from here, so
they stay below the archive scan and its record checks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from shifter_adapter_sdk.trial import TrialSeal

from shared.raes.json_ingress import parse_bounded_json_object
from shared.raes.trial_archive_paths import TrialArchiveError
from shared.schemas._raes_validation import JsonObject

MAX_JSON_BYTES = 4 * 1024**2
_SAFE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")

#: LilRAE seals its own archives; BigRAE's seal carries a partial RAES run record.
LILRAE_SEAL = "aptl.run-seal/v1"
BIGRAE_SEAL = TrialSeal.model_fields["schema_version"].default


@dataclass(frozen=True, slots=True)
class TrialArchiveIdentity:
    """Independently expected identifiers, never derived from submitted bytes."""

    experiment_id: str
    plan_id: str
    entry_id: str
    run_id: str
    attempt_id: str
    plan_digest: str
    entry_digest: str
    run_version: str
    #: The exact trial SDL digest; required for a LilRAE trial seal, absent otherwise.
    scenario_sha256: str = ""

    def __post_init__(self) -> None:
        """Require bounded expected identifiers and explicit admission digests."""
        for value in (self.experiment_id, self.plan_id, self.entry_id, self.run_id, self.attempt_id, self.run_version):
            if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
                raise TrialArchiveError("Invalid expected archive identity")
        for digest in (self.plan_digest, self.entry_digest):
            if not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                raise TrialArchiveError("Expected archive digest is required")
        if self.scenario_sha256 and not re.fullmatch(r"sha256:[a-f0-9]{64}", self.scenario_sha256):
            raise TrialArchiveError("Expected scenario digest is invalid")

    def as_record(self) -> dict[str, str]:
        """Return the stored identity; an absent scenario digest keeps earlier records unchanged."""
        record = {name: getattr(self, name) for name in self.__slots__}
        if not self.scenario_sha256:
            del record["scenario_sha256"]
        return record


def _json(raw: bytes) -> JsonObject:
    """Parse a bounded JSON object with the existing strict ingress rules."""
    return parse_bounded_json_object(raw, max_bytes=MAX_JSON_BYTES)
