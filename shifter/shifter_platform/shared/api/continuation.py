"""Opaque continuation tokens for bounded collection scans.

A scan position can identify a row the caller may not see. The token is
encrypted and authenticated with Fernet. HKDF derives one key for each purpose
from ``SECRET_KEY`` and each ``SECRET_KEY_FALLBACKS`` entry, so rotation keeps
issued tokens readable and one purpose cannot open another purpose's token.
"""

from __future__ import annotations

import base64
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

_INFO_PREFIX = "shifter.continuation.v1:"


class InvalidContinuation(ValueError):
    """The token is malformed, tampered, or sealed for another purpose or key."""


def _fernet(secret: str, purpose: str) -> Fernet:
    """Derive the Fernet key for one secret and one purpose."""
    key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=f"{_INFO_PREFIX}{purpose}".encode(),
    ).derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _keys(purpose: str) -> MultiFernet:
    """Return the purpose keys for the current secret and each fallback secret."""
    secrets = [settings.SECRET_KEY, *getattr(settings, "SECRET_KEY_FALLBACKS", ())]
    return MultiFernet([_fernet(secret, purpose) for secret in secrets])


def _flat_strings(payload: object) -> bool:
    """Return whether the payload is a non-empty map of strings to strings."""
    return (
        isinstance(payload, dict)
        and bool(payload)
        and all(isinstance(key, str) and isinstance(value, str) for key, value in payload.items())
    )


def seal_continuation(purpose: str, payload: dict[str, str]) -> str:
    """Encrypt a non-empty flat string payload for one named purpose."""
    if not _flat_strings(payload):
        raise ValueError("Continuation payload must map strings to strings")
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return _keys(purpose).encrypt(data).decode("ascii")


def open_continuation(purpose: str, token: str) -> dict[str, str]:
    """Decrypt a token sealed for ``purpose`` or raise ``InvalidContinuation``."""
    try:
        payload = json.loads(_keys(purpose).decrypt(token.encode("ascii")))
    except (InvalidToken, ValueError):
        raise InvalidContinuation("Invalid continuation") from None
    if not _flat_strings(payload):
        raise InvalidContinuation("Invalid continuation")
    return payload
