"""Tests for MultiFernet field-encryption key-ring rotation (#3066)."""

from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet
from django.db import connection
from django.test import override_settings

from cms.services.field_encryption_rotation import rotate_encrypted_model_fields
from config._database_settings import (
    FIELD_ENCRYPTION_KEY_FALLBACKS_MAX,
    parse_field_encryption_key_fallbacks,
)
from shared.field_encryption import (
    ENCRYPTED_VALUE_PREFIX,
    decrypt_value,
    encrypt_value,
    encrypted_value_needs_rotation,
    rotate_encrypted_value,
)


def test_parse_field_encryption_key_fallbacks_formats_and_bounds():
    raw_key = Fernet.generate_key().decode("ascii").rstrip("=")
    padded = parse_field_encryption_key_fallbacks(json.dumps([raw_key]))
    assert len(padded) == 1
    assert len(padded[0]) % 4 == 0
    assert parse_field_encryption_key_fallbacks(f"{raw_key}\n{raw_key}") == [padded[0], padded[0]]
    assert parse_field_encryption_key_fallbacks("") == []
    with pytest.raises(ValueError, match="array of strings"):
        parse_field_encryption_key_fallbacks("{}")
    too_many = json.dumps([raw_key] * (FIELD_ENCRYPTION_KEY_FALLBACKS_MAX + 1))
    with pytest.raises(ValueError, match="maximum"):
        parse_field_encryption_key_fallbacks(too_many)


def test_multifernet_decrypts_fallback_and_rotates_to_primary():
    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")
    with override_settings(FIELD_ENCRYPTION_KEY=old_key, FIELD_ENCRYPTION_KEY_FALLBACKS=[]):
        old_token = encrypt_value("top-secret-value")

    with override_settings(FIELD_ENCRYPTION_KEY=new_key, FIELD_ENCRYPTION_KEY_FALLBACKS=[old_key]):
        assert encrypted_value_needs_rotation(old_token) is True
        assert decrypt_value(old_token) == "top-secret-value"
        rotated = rotate_encrypted_value(old_token)
        assert rotated.startswith(ENCRYPTED_VALUE_PREFIX)
        assert encrypted_value_needs_rotation(rotated) is False

    # After dropping the fallback key, rotated token decrypts under the primary key alone.
    with override_settings(FIELD_ENCRYPTION_KEY=new_key, FIELD_ENCRYPTION_KEY_FALLBACKS=[]):
        assert decrypt_value(rotated) == "top-secret-value"
        with pytest.raises(ValueError, match="invalid encrypted value"):
            decrypt_value(old_token)


@pytest.mark.django_db
def test_rotate_encrypted_model_fields_rewraps_raw_ciphertext_rows():
    from datetime import timedelta

    from django.utils import timezone

    from mission_control.models import GuacamoleBootstrapRequest

    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")
    table = connection.ops.quote_name(GuacamoleBootstrapRequest._meta.db_table)
    pk_col = connection.ops.quote_name(GuacamoleBootstrapRequest._meta.pk.column)

    with override_settings(FIELD_ENCRYPTION_KEY=old_key, FIELD_ENCRYPTION_KEY_FALLBACKS=[]):
        row = GuacamoleBootstrapRequest.objects.create(
            protocol=GuacamoleBootstrapRequest.Protocol.RDP,
            target_id="synthetic-target",
            result_url="https://example.invalid/session",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT result_url FROM {table} WHERE {pk_col} = %s", [row.pk.hex])
            raw_row = cursor.fetchone()
            if raw_row is None:
                cursor.execute(f"SELECT result_url FROM {table} WHERE {pk_col} = %s", [str(row.pk)])
                raw_row = cursor.fetchone()
            raw_before = raw_row[0]
        assert raw_before.startswith(ENCRYPTED_VALUE_PREFIX)

    with override_settings(FIELD_ENCRYPTION_KEY=new_key, FIELD_ENCRYPTION_KEY_FALLBACKS=[old_key]):
        result = rotate_encrypted_model_fields(batch_size=50)
        assert result.rotated_rows >= 1
        assert result.rotated_values >= 1

    with override_settings(FIELD_ENCRYPTION_KEY=new_key, FIELD_ENCRYPTION_KEY_FALLBACKS=[]):
        refreshed = GuacamoleBootstrapRequest.objects.get(pk=row.pk)
        assert refreshed.result_url == "https://example.invalid/session"
