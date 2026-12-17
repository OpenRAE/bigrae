"""Generic RAES sidecar validation primitives shared across record families.

Extracted from :mod:`shared.schemas.raes_operation` (#1288) so RAES
sidecar record families reuse the same secret rejection, bounded-ref, digest,
timestamp, and recursive JSON validation rules instead of copying them. Record-kind-specific vocabulary
(payload key allowlists, contract-version maps, etc.) stays in each family's
own module.

Every raising primitive accepts an ``error_cls`` keyword (default
:class:`RaesRecordError`) so each domain module can raise its own
domain-specific error subclass (for example ``RaesOperationRecordError``)
while sharing one validation implementation.
"""

from __future__ import annotations

import json
import re
from functools import partial
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, Field, TypeAdapter

from shared.contracts.model_validation import STRICT, UuidValue, validate_contract
from shared.contracts.operation_envelope import canonical_payload_digest

Scalar = str | int | float | bool | None
JsonValue = Scalar | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_REF_LEN = 512
_MAX_SCALAR_LEN = 2048
_MAX_JSON_BYTES = 65536
_FORBIDDEN_CHARS = ("\n", "\r", "\x00")
_SECRET_KEY_FRAGMENTS = (
    "access_key",
    "api_key",
    "bearer",
    "command",
    "credential",
    "flag",
    "package_body",
    "password",
    "private_key",
    "prompt",
    "provider_dump",
    "raw_payload",
    "script",
    "secret",
    "ssm_output",
    "ssh_output",
    "terraform_output",
    "token",
    "transcript",
)
# A bearer credential is a token with a digit or token symbol; prose such as
# "issue a bearer token" is not a credential.
_SECRET_VALUE_RE = re.compile(
    r"(-----BEGIN [A-Z ]*PRIVATE KEY-----|bearer\s+(?=[A-Za-z0-9._~+/-]*[0-9_~+/-])"
    r"|x-amz-signature=|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16})",
    re.IGNORECASE,
)


# AWS documentation uses this access key ID as a placeholder; it authorizes
# nothing. Synthetic scenario content uses it as a planted credential.
_DOCUMENTED_EXAMPLE_KEYS = frozenset({"AKIAIOSFODNN7EXAMPLE"})


class RaesRecordError(ValueError):
    """Raised when an RAES sidecar record violates a shared storage contract."""


def canonical_raes_payload_digest(payload: object, *, error_cls: type[Exception] = RaesRecordError) -> str:
    """Return the deterministic digest used for stored sidecar payloads."""
    try:
        return canonical_payload_digest(payload)
    except (TypeError, ValueError) as exc:
        raise error_cls("payload must be JSON-serializable") from exc


def _reject_secret_key(path: str, key: str, *, error_cls: type[Exception] = RaesRecordError) -> None:
    """Reject field names that indicate embedded secrets or raw provider data."""
    lowered = key.lower()
    if any(fragment in lowered for fragment in _SECRET_KEY_FRAGMENTS):
        raise error_cls(f"secret-bearing payload field rejected at {path}.{key}")


def _has_secret_value(value: str) -> bool:
    """Return whether ``value`` matches a high-confidence secret pattern."""
    return any(match.group(0).upper() not in _DOCUMENTED_EXAMPLE_KEYS for match in _SECRET_VALUE_RE.finditer(value))


def _reject_secret_value(path: str, value: str, *, error_cls: type[Exception] = RaesRecordError) -> None:
    """Reject string values that match high-confidence secret patterns."""
    if _has_secret_value(value):
        raise error_cls(f"secret-bearing payload value rejected at {path}")


def _none_as_empty(value: object) -> object:
    """Treat an absent reference as the empty reference."""
    return "" if value is None else value


def _single_line_reference(value: str, *, required: bool, scan_secrets: bool) -> str:
    """Return a bounded single-line reference, or ``""`` for a blank optional one."""
    if not value.strip():
        if required:
            raise ValueError("is required")
        return ""
    if len(value) > _MAX_REF_LEN:
        raise ValueError(f"exceeds {_MAX_REF_LEN} characters")
    if any(ch in value for ch in _FORBIDDEN_CHARS):
        raise ValueError("must be single-line, not embedded content")
    if scan_secrets and _has_secret_value(value):
        raise ValueError("contains a secret-bearing value")
    return value


def _sha256_digest(value: str, *, required: bool) -> str:
    """Return a canonical sha256 digest, or ``""`` for an empty optional one."""
    if not value and not required:
        return ""
    if not _DIGEST_RE.fullmatch(value):
        raise ValueError("must be a 'sha256:<64 hex>' digest")
    return value


def json_size_limit(max_bytes: int) -> AfterValidator:
    """Return a validator that enforces a canonical JSON byte budget."""

    def _within_budget(value: object) -> object:
        """Admit ``value`` only if its canonical JSON fits in ``max_bytes``."""
        try:
            encoded = json.dumps(value, sort_keys=True)
        except (TypeError, ValueError):
            raise ValueError("must be JSON-serializable") from None
        if len(encoded.encode("utf-8")) > max_bytes:
            raise ValueError(f"exceeds {max_bytes} bytes")
        return value

    return AfterValidator(_within_budget)


_Reference = Annotated[str, BeforeValidator(_none_as_empty), Field(strict=True)]
#: A required bounded, single-line reference that carries no secret-shaped value.
RequiredRef = Annotated[_Reference, AfterValidator(partial(_single_line_reference, required=True, scan_secrets=True))]
#: An optional bounded, single-line reference; blank becomes ``""``.
OptionalRef = Annotated[_Reference, AfterValidator(partial(_single_line_reference, required=False, scan_secrets=True))]
#: A required bounded, single-line reference, without the secret-value scan.
RequiredPlainRef = Annotated[
    _Reference, AfterValidator(partial(_single_line_reference, required=True, scan_secrets=False))
]
#: An optional bounded, single-line reference, without the secret-value scan.
OptionalPlainRef = Annotated[
    _Reference, AfterValidator(partial(_single_line_reference, required=False, scan_secrets=False))
]
#: A required canonical ``sha256:<64 hex>`` digest.
Sha256Digest = Annotated[_Reference, AfterValidator(partial(_sha256_digest, required=True))]
#: A canonical digest, or ``""`` when none is recorded.
OptionalSha256Digest = Annotated[_Reference, AfterValidator(partial(_sha256_digest, required=False))]
#: A UUID, or ``None`` when the projection carries none.
OptionalUuid = Annotated[UuidValue | None, BeforeValidator(lambda value: None if value == "" else value)]


def _validate_json_value(path: str, value: object, *, error_cls: type[Exception] = RaesRecordError) -> JsonValue:
    """Recursively validate JSON values against the sidecar safety rules."""
    validated: JsonValue
    if isinstance(value, dict):
        validated = _validate_json_object(path, value, error_cls=error_cls)
    elif isinstance(value, list):
        validated = [
            _validate_json_value(f"{path}[{index}]", item, error_cls=error_cls) for index, item in enumerate(value)
        ]
    else:
        validated = _validate_json_scalar(path, value, error_cls=error_cls)
    return validated


def _validate_json_scalar(path: str, value: object, *, error_cls: type[Exception] = RaesRecordError) -> Scalar:
    """Validate one scalar JSON value."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_SCALAR_LEN:
            raise error_cls(f"{path} exceeds {_MAX_SCALAR_LEN} characters")
        if any(ch in value for ch in _FORBIDDEN_CHARS):
            raise error_cls(f"{path} must be single-line, not embedded content")
        _reject_secret_value(path, value, error_cls=error_cls)
        return value
    raise error_cls(f"{path} must contain JSON-compatible values")


def _validate_json_object(
    path: str, value: dict[object, object], *, error_cls: type[Exception] = RaesRecordError
) -> JsonObject:
    """Validate a JSON object and its recursively nested fields."""
    validated: JsonObject = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise error_cls(f"{path} keys must be strings")
        _reject_secret_key(path, key, error_cls=error_cls)
        validated[key] = _validate_json_value(f"{path}.{key}", item, error_cls=error_cls)
    return validated


#: Allowlisted, reference-only diagnostic keys shared by every RAES sidecar
#: family. Diagnostic references are bounded single-line refs, never raw logs,
#: provider dumps, or nested payloads.
DIAGNOSTIC_REF_KEYS = frozenset(
    {
        "artifact_ref",
        "error_class",
        "fingerprint",
        "log_ref",
        "provider_ref",
        "report_ref",
        "source_event_id",
        "status_reason",
        "trace_ref",
    }
)
_MAX_DIAGNOSTIC_BYTES = 4096
_MAX_DIAGNOSTIC_LIST_LEN = 32


def validate_diagnostic_refs(
    diagnostic_refs: object,
    *,
    allowed_keys: frozenset[str] = DIAGNOSTIC_REF_KEYS,
    max_bytes: int = _MAX_DIAGNOSTIC_BYTES,
    max_list_len: int = _MAX_DIAGNOSTIC_LIST_LEN,
    error_cls: type[Exception] = RaesRecordError,
) -> JsonObject:
    """Validate a bounded, allowlisted diagnostic-reference map.

    Diagnostic refs are reference-only: keys must be in ``allowed_keys`` and
    values are bounded single-line refs (or a bounded list of them). This is the
    single implementation shared by every RAES sidecar family so the
    reference-only contract cannot drift between record types.
    """
    if diagnostic_refs is None:
        return {}
    budget: TypeAdapter[dict[Any, Any]] = TypeAdapter(
        Annotated[dict[Any, Any], json_size_limit(max_bytes)], config=STRICT
    )
    refs = validate_contract(budget, diagnostic_refs, error=error_cls, label="diagnostic_refs")
    ref_list: TypeAdapter[list[str]] = TypeAdapter(
        Annotated[list[OptionalRef], Field(max_length=max_list_len)], config=STRICT
    )
    validated: JsonObject = {}
    for key, value in refs.items():
        if not isinstance(key, str):
            raise error_cls("diagnostic_refs keys must be strings")
        if key not in allowed_keys:
            raise error_cls(f"diagnostic_refs key '{key}' is not an allowed reference key")
        label = f"diagnostic_refs.{key}"
        if isinstance(value, list):
            items = validate_contract(ref_list, value, error=error_cls, label=label)
            refs_list: list[JsonValue] = []
            refs_list.extend(items)
            validated[key] = refs_list
        else:
            validated[key] = validate_contract(_OPTIONAL_REF, value, error=error_cls, label=label)
    return validated


_OPTIONAL_REF: TypeAdapter[str] = TypeAdapter(OptionalRef, config=STRICT)
