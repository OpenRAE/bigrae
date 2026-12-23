"""Shared field-level encryption primitives for application secrets.

Uses :class:`cryptography.fernet.MultiFernet` so the primary
``FIELD_ENCRYPTION_KEY`` encrypts all new values while up to
``FIELD_ENCRYPTION_KEY_FALLBACKS_MAX`` previous keys in
``FIELD_ENCRYPTION_KEY_FALLBACKS`` continue decrypting existing rows during a
rotation (#3066). Use :func:`rotate_encrypted_value` (``MultiFernet.rotate``)
to re-encrypt stored tokens under the primary key before retiring old keys.
"""

from __future__ import annotations

from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

ENCRYPTED_VALUE_PREFIX = "enc:v1:"


def _pad_fernet_key(key: str) -> bytes:
    """Ensure standard base64 padding for a Fernet key string."""
    stripped = key.strip()
    padding = (4 - len(stripped) % 4) % 4
    return (stripped + "=" * padding).encode("utf-8")


def _primary_fernet() -> Fernet:
    """Build the primary Fernet instance from ``settings.FIELD_ENCRYPTION_KEY``."""
    key = settings.FIELD_ENCRYPTION_KEY
    if not key:
        raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY is not set")
    return Fernet(_pad_fernet_key(key))


def _fernet() -> MultiFernet:
    """Build the configured MultiFernet key ring (primary key first)."""
    primary = _primary_fernet()
    fallbacks = tuple(getattr(settings, "FIELD_ENCRYPTION_KEY_FALLBACKS", ()) or ())
    return MultiFernet([primary, *(Fernet(_pad_fernet_key(item)) for item in fallbacks if item)])


def encrypt_value(value: str) -> str:
    """Encrypt a non-empty plaintext value idempotently with the primary key."""
    if not value or value.startswith(ENCRYPTED_VALUE_PREFIX):
        return value
    encrypted = _fernet().encrypt(value.encode("utf-8")).decode("utf-8")
    return f"{ENCRYPTED_VALUE_PREFIX}{encrypted}"


def decrypt_value(value: str) -> str:
    """Decrypt a prefixed value idempotently across the configured key ring."""
    if not value.startswith(ENCRYPTED_VALUE_PREFIX):
        return value
    token = value.removeprefix(ENCRYPTED_VALUE_PREFIX)
    try:
        return _fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Encrypted field contains an invalid encrypted value") from exc


def rotate_encrypted_value(value: str) -> str:
    """Re-encrypt a prefixed token under the primary key via ``MultiFernet.rotate``."""
    if not value.startswith(ENCRYPTED_VALUE_PREFIX):
        return value
    token = value.removeprefix(ENCRYPTED_VALUE_PREFIX)
    try:
        rotated = _fernet().rotate(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Encrypted field contains an invalid encrypted value") from exc
    return f"{ENCRYPTED_VALUE_PREFIX}{rotated}"


def encrypted_value_needs_rotation(value: str) -> bool:
    """Return True when a prefixed token cannot be decrypted by the primary key alone."""
    if not value.startswith(ENCRYPTED_VALUE_PREFIX):
        return False
    token = value.removeprefix(ENCRYPTED_VALUE_PREFIX).encode("utf-8")
    try:
        _primary_fernet().decrypt(token)
    except InvalidToken:
        return True
    return False


def _transform_sensitive(data: object, keys: frozenset[str], *, encrypt: bool) -> object:
    """Transform declared string secrets throughout a JSON object without mutation."""
    if isinstance(data, list):
        return [_transform_sensitive(item, keys, encrypt=encrypt) for item in data]
    if not isinstance(data, dict):
        return data
    transform = encrypt_value if encrypt else decrypt_value
    return {
        key: transform(value)
        if key in keys and isinstance(value, str)
        else _transform_sensitive(value, keys, encrypt=encrypt)
        for key, value in data.items()
    }


class EncryptedStringField(models.TextField):
    """Text field encrypted at rest with the configured Fernet key ring."""

    def get_prep_value(self, value: Any) -> Any:
        value = super().get_prep_value(value)
        return encrypt_value(value) if isinstance(value, str) else value

    def from_db_value(self, value: Any, expression: Any, connection: Any) -> Any:
        return decrypt_value(value) if isinstance(value, str) else value

    def to_python(self, value: Any) -> Any:
        value = super().to_python(value)
        return decrypt_value(value) if isinstance(value, str) else value

    def deconstruct(self) -> tuple[Any, ...]:
        name, _path, args, kwargs = super().deconstruct()
        return name, "django.db.models.TextField", args, kwargs


class EncryptedJSONField(models.JSONField):
    """JSONField encrypting string values under declared sensitive keys."""

    sensitive_keys: frozenset[str] = frozenset()

    def get_prep_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            value = _transform_sensitive(value, self.sensitive_keys, encrypt=True)
        return super().get_prep_value(value)

    def from_db_value(self, value: Any, expression: Any, connection: Any) -> Any:
        value = super().from_db_value(value, expression, connection)
        return _transform_sensitive(value, self.sensitive_keys, encrypt=False) if isinstance(value, dict) else value

    def to_python(self, value: Any) -> Any:
        value = super().to_python(value)
        return _transform_sensitive(value, self.sensitive_keys, encrypt=False) if isinstance(value, dict) else value

    def deconstruct(self) -> tuple[Any, ...]:
        name, _path, args, kwargs = super().deconstruct()
        return name, "django.db.models.JSONField", args, kwargs
