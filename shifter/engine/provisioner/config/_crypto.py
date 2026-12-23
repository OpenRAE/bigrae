"""Field decryption, presigned URLs, and provider-resolution compatibility exports.

Provider resolution lives in the dependency-light ``cloud.provider`` module.
"""

from __future__ import annotations

import base64
import json
import logging
import os

from cryptography.fernet import Fernet, MultiFernet

from cloud import get_object_storage
from cloud.provider import resolve_cloud_provider

__all__ = [
    "FieldDecryptError",
    "decrypt_field",
    "decrypt_provisioning_spec",
    "generate_presigned_url",
    "resolve_cloud_provider",
]

_ENCRYPTED_VALUE_PREFIX = "enc:v1:"


logger = logging.getLogger(__name__)


class FieldDecryptError(RuntimeError):
    """Raised when an encrypted field cannot be decrypted.

    Fail-closed (#1189): the provisioner refuses to continue with
    ciphertext or malformed values silently. Callers that catch this
    error must decide explicitly whether to abort the request or fall
    back to a documented test/local plaintext mode — the function
    itself never returns the raw input on failure.
    """


def decrypt_field(encrypted_value: str) -> str:
    """Decrypt a Fernet-encrypted field value.

    Used for sensitive fields that are encrypted at rest in the Django
    database using django-encrypted-model-fields. Fail-closed: any
    decryption failure raises ``FieldDecryptError`` rather than
    silently returning the input. Exception messages never include
    the input value.

    Args:
        encrypted_value: Legacy base64-wrapped Fernet ciphertext or a native
            provisioning field carrying the ``enc:v1:`` Fernet marker.

    Returns:
        Decrypted plaintext string. Empty input returns ``""`` as the
        "no field present" sentinel.

    Raises:
        FieldDecryptError: ``FIELD_ENCRYPTION_KEY`` is missing for a
            non-empty input; input is not valid base64-url; the Fernet
            token is malformed; the key is wrong; or any other decrypt
            failure.
    """
    if not encrypted_value:
        return ""

    key = os.environ.get("FIELD_ENCRYPTION_KEY")
    if not key:
        # Drift signal: caller supplied an encrypted-looking value but
        # the encryption key isn't configured. The previous behavior
        # (pass-through) hid mis-configured secret flows; refuse instead.
        raise FieldDecryptError("FIELD_ENCRYPTION_KEY is not set; cannot decrypt provisioner field")

    try:
        raw_fallbacks = os.environ.get("FIELD_ENCRYPTION_KEY_FALLBACKS", "").strip()
        fallback_keys: list[str] = []
        if raw_fallbacks:
            try:
                parsed = json.loads(raw_fallbacks)
                if isinstance(parsed, list):
                    fallback_keys = [str(item).strip() for item in parsed if str(item).strip()]
            except json.JSONDecodeError:
                fallback_keys = [line.strip() for line in raw_fallbacks.splitlines() if line.strip()]
        fernet = MultiFernet(
            [
                Fernet(key.encode() if isinstance(key, str) else key),
                *(Fernet(item.encode()) for item in fallback_keys),
            ]
        )
        encrypted_bytes = (
            encrypted_value.removeprefix(_ENCRYPTED_VALUE_PREFIX).encode("ascii")
            if encrypted_value.startswith(_ENCRYPTED_VALUE_PREFIX)
            else base64.urlsafe_b64decode(encrypted_value.encode("ascii"))
        )
        return fernet.decrypt(encrypted_bytes).decode("utf-8")
    except Exception as e:
        # Wrap the underlying cryptography / binascii error so callers
        # see one stable exception type. The original exception is
        # chained for diagnostic logs, but the message we surface here
        # never carries the input value.
        logger.warning("Failed to decrypt provisioner field (%s)", type(e).__name__)
        raise FieldDecryptError("failed to decrypt provisioner field") from e


def decrypt_provisioning_spec(value: object) -> object:
    """Decode versioned registration secrets read without Django field converters.

    Historical plaintext inputs remain readable. A prefixed encrypted input
    always requires the configured field key and successful authentication.
    """
    if isinstance(value, list):
        return [decrypt_provisioning_spec(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        key: decrypt_field(item)
        if key in {"authcode", "scm_pin_value", "otp_value"}
        and isinstance(item, str)
        and item.startswith(_ENCRYPTED_VALUE_PREFIX)
        else decrypt_provisioning_spec(item)
        for key, item in value.items()
    }


def generate_presigned_url(bucket: str, key: str, expires_in: int = 3600, *, object_version: str | None = None) -> str:
    """Generate a presigned URL for an S3 object.

    Delegates to the cloud abstraction layer's ObjectStorage implementation.

    This is called during config loading (before provisioning), not during
    resource creation. It's safe because it doesn't create any AWS resources.

    Args:
        bucket: S3 bucket name.
        key: S3 object key.
        expires_in: URL expiration time in seconds.

    Returns:
        Presigned URL string.
    """
    storage = get_object_storage()
    return storage.generate_presigned_download_url(
        bucket=bucket, key=key, expires_in=expires_in, **({"object_version": object_version} if object_version else {})
    )
