"""Tests for upload token verification across SECRET_KEY_FALLBACKS (#3032)."""

from __future__ import annotations

import time

import pytest
from django.test import override_settings

from cms.assets.upload_token import _sign_upload_payload, verify_upload_token


@override_settings(SECRET_KEY="old-signing-key", SECRET_KEY_FALLBACKS=[])
def _signed_with_old_key() -> str:
    return _sign_upload_payload(
        {
            "user_id": "user-1",
            "s3_key": "uploads/synthetic.bin",
            "name": "synthetic",
            "filename": "synthetic.bin",
            "os_slug": "linux",
            "file_size": 10,
            "agent_type": "test",
            "expires_at": int(time.time()) + 300,
            "upload_id": "upload-1",
        }
    )


def test_upload_token_verifies_with_fallback_key():
    token = _signed_with_old_key()
    with override_settings(SECRET_KEY="new-signing-key", SECRET_KEY_FALLBACKS=["old-signing-key"]):
        payload = verify_upload_token(token, "user-1")
    assert payload["upload_id"] == "upload-1"


def test_upload_token_rejects_unknown_key():
    token = _signed_with_old_key()
    with (
        override_settings(SECRET_KEY="new-signing-key", SECRET_KEY_FALLBACKS=["other-key"]),
        pytest.raises(ValueError, match="Invalid token signature"),
    ):
        verify_upload_token(token, "user-1")
