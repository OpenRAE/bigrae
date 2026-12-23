"""Pure GCP secret payload rotators, retirement helpers, and Pub/Sub validator (#3066).

Each helper operates strictly on structured payloads or notification metadata:
- ``rotate_django_payload`` rotates ``django_secret_key`` with fallback overlap
  while preserving sibling fields unchanged; ``retire_django_fallbacks`` removes
  superseded signing keys after consumer adoption is verified.
- ``rotate_field_encryption_payload`` rotates ``field_encryption_key`` using a
  valid ``Fernet`` key and fails closed instead of silently dropping an
  un-migrated fallback key; ``retire_field_encryption_fallbacks`` clears
  fallbacks only after zero encrypted rows require them.
- ``rotate_hex_key`` generates a 32-byte hex key for ``guacamole-json-auth``.
- ``rotate_sql_password`` generates a CSPRNG PostgreSQL password for
  ``guacamole-db``.
- ``rotate_openfga_preshared_keys`` maintains overlap in OpenFGA's key list;
  ``retire_openfga_previous_keys`` removes superseded keys after adoption.
- ``parse_rotation_notification`` validates Secret Manager ``SECRET_ROTATE``
  Pub/Sub attributes and ignores unrelated or looping events.
"""

from __future__ import annotations

import json
import secrets
import string
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from cryptography.fernet import Fernet

SECRET_KEY_FALLBACKS_MAX = 5
FIELD_ENCRYPTION_KEY_FALLBACKS_MAX = 5
_MIN_SQL_PASSWORD_LEN = 32
_SQL_PASSWORD_ALPHABET = string.ascii_letters + string.digits + "!@#%^*_-=+"
_DJANGO_KEY_ALPHABET = string.ascii_letters + string.digits + "!@#$%^&*(-_=+)"


class RotationExecutorError(ValueError):
    """Raised when a payload or notification cannot be safely rotated."""


@dataclass(frozen=True, slots=True)
class RotationNotification:
    """Validated Secret Manager ``SECRET_ROTATE`` Pub/Sub event."""

    secret_id: str
    event_type: str


def _load_bundle(raw_json: str) -> dict[str, object]:
    """Parse a JSON secret bundle object, rejecting non-dict payloads."""
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        raise RotationExecutorError("Secret bundle payload is not valid JSON.") from None
    if not isinstance(data, dict):
        raise RotationExecutorError("Secret bundle payload must be a JSON object.")
    return dict(data)


def _generate_django_key(length: int = 64) -> str:
    """Generate a high-entropy Django signing key."""
    return "".join(secrets.choice(_DJANGO_KEY_ALPHABET) for _ in range(length))


def rotate_django_payload(raw_json: str, *, new_key: str | None = None) -> str:
    """Rotate ``django_secret_key`` with bounded fallbacks; preserve sibling keys."""
    bundle = _load_bundle(raw_json)
    current = bundle.get("django_secret_key")
    if not isinstance(current, str) or not current.strip():
        raise RotationExecutorError("App secret bundle is missing django_secret_key.")
    raw_fallbacks = bundle.get("django_secret_key_fallbacks", [])
    if not isinstance(raw_fallbacks, list):
        raise RotationExecutorError("django_secret_key_fallbacks must be a list.")
    fallbacks = [current, *(str(item) for item in raw_fallbacks if isinstance(item, str) and item.strip())]
    bundle["django_secret_key"] = new_key if new_key is not None else _generate_django_key()
    bundle["django_secret_key_fallbacks"] = fallbacks[:SECRET_KEY_FALLBACKS_MAX]
    return json.dumps(bundle)


def retire_django_fallbacks(raw_json: str) -> str:
    """Remove superseded Django signing fallbacks after verified consumer adoption."""
    bundle = _load_bundle(raw_json)
    if not isinstance(bundle.get("django_secret_key"), str) or not str(bundle["django_secret_key"]).strip():
        raise RotationExecutorError("App secret bundle is missing django_secret_key.")
    bundle["django_secret_key_fallbacks"] = []
    return json.dumps(bundle)


def rotate_field_encryption_payload(raw_json: str, *, new_key: str | None = None) -> str:
    """Rotate ``field_encryption_key`` with bounded ``MultiFernet`` fallbacks.

    Fails closed when the fallback ring is already at capacity so an un-migrated
    key is never silently dropped before rows are re-encrypted.
    """
    bundle = _load_bundle(raw_json)
    current = bundle.get("field_encryption_key")
    if not isinstance(current, str) or not current.strip():
        raise RotationExecutorError("Field encryption bundle is missing field_encryption_key.")
    candidate = new_key if new_key is not None else Fernet.generate_key().decode("ascii")
    try:
        Fernet(candidate.encode("utf-8"))
    except (ValueError, TypeError):
        raise RotationExecutorError("New field encryption key is not a valid Fernet key.") from None
    raw_fallbacks = bundle.get("field_encryption_key_fallbacks", [])
    if not isinstance(raw_fallbacks, list):
        raise RotationExecutorError("field_encryption_key_fallbacks must be a list.")
    existing = [str(item).strip() for item in raw_fallbacks if isinstance(item, str) and item.strip()]
    if len(existing) >= FIELD_ENCRYPTION_KEY_FALLBACKS_MAX:
        raise RotationExecutorError(
            "field_encryption_key_fallbacks is at maximum capacity; complete re-encryption and retire old keys first."
        )
    bundle["field_encryption_key"] = candidate
    bundle["field_encryption_key_fallbacks"] = [current, *existing]
    return json.dumps(bundle)


def retire_field_encryption_fallbacks(raw_json: str) -> str:
    """Clear ``field_encryption_key_fallbacks`` once zero stored values require them."""
    bundle = _load_bundle(raw_json)
    if not isinstance(bundle.get("field_encryption_key"), str) or not str(bundle["field_encryption_key"]).strip():
        raise RotationExecutorError("Field encryption bundle is missing field_encryption_key.")
    bundle["field_encryption_key_fallbacks"] = []
    return json.dumps(bundle)


def rotate_hex_key() -> str:
    """Generate a 32-byte lowercase hex signing key for Guacamole JSON auth."""
    return secrets.token_hex(32)


def rotate_sql_password(length: int = _MIN_SQL_PASSWORD_LEN) -> str:
    """Generate a CSPRNG PostgreSQL password meeting complexity requirements."""
    if length < _MIN_SQL_PASSWORD_LEN:
        raise RotationExecutorError(f"SQL password length must be at least {_MIN_SQL_PASSWORD_LEN}.")
    required = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("!@#%^*_-=+"),
    ]
    remainder = [secrets.choice(_SQL_PASSWORD_ALPHABET) for _ in range(length - len(required))]
    chars = required + remainder
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def rotate_openfga_preshared_keys(
    current_keys: Sequence[str],
    *,
    new_key: str | None = None,
    max_keys: int = 2,
) -> list[str]:
    """Prepend a new OpenFGA preshared key while keeping previous key(s) for overlap."""
    if max_keys < 2:
        raise RotationExecutorError("max_keys must be at least 2 to preserve overlap.")
    candidate = new_key if new_key is not None else secrets.token_urlsafe(32)
    existing = [str(key).strip() for key in current_keys if str(key).strip()]
    return [candidate, *existing][:max_keys]


def retire_openfga_previous_keys(current_keys: Sequence[str]) -> list[str]:
    """Keep only the primary OpenFGA preshared key once clients have adopted it."""
    existing = [str(key).strip() for key in current_keys if str(key).strip()]
    if not existing:
        raise RotationExecutorError("OpenFGA preshared key list is empty.")
    return [existing[0]]


def parse_rotation_notification(
    attributes: Mapping[str, str],
    *,
    expected_project: str,
    allowed_secret_ids: frozenset[str],
) -> RotationNotification | None:
    """Validate a Secret Manager Pub/Sub notification.

    Returns ``None`` for non-rotation events (such as ``SECRET_VERSION_ADD``)
    so version-publication notifications never trigger a rotation loop.
    Raises :class:`RotationExecutorError` for malformed or unauthorized
    ``SECRET_ROTATE`` events.
    """
    event_type = str(attributes.get("eventType", "")).strip()
    if event_type != "SECRET_ROTATE":
        return None
    secret_id = str(attributes.get("secretId", "")).strip()
    prefix = f"projects/{expected_project}/secrets/"
    if not secret_id.startswith(prefix):
        raise RotationExecutorError("Notification secretId does not belong to the expected project.")
    if secret_id not in allowed_secret_ids:
        raise RotationExecutorError("Notification secretId is not allow-listed for rotation.")
    return RotationNotification(secret_id=secret_id, event_type=event_type)
