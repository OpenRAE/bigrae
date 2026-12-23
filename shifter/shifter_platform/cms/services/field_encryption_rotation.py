"""Bounded-batch MultiFernet re-encryption across all encrypted model fields (#3066).

Uses :func:`shared.field_encryption.rotate_encrypted_value` (backed by
``cryptography.fernet.MultiFernet.rotate``) directly against raw database
column values so ciphertexts are re-wrapped without invoking model
deserialization (``from_db_value``) or exposing plaintext.

Covers:
- Every ``EncryptedStringField`` column.
- Every ``EncryptedJSONField`` and ordinary ``models.JSONField`` column that
  contains ``enc:v1:`` ciphertexts (including range cloud-content envelopes and
  runtime plugin preparation results).

Protects concurrent application writers using row-level ``SELECT ... FOR UPDATE``
when supported by the database backend AND compare-and-swap (``WHERE pk = %s
AND col = %s``) with bounded conflict retries.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from django.apps import apps
from django.db import connection, models, transaction

from shared.field_encryption import (
    ENCRYPTED_VALUE_PREFIX,
    EncryptedJSONField,
    EncryptedStringField,
    encrypted_value_needs_rotation,
    rotate_encrypted_value,
)

DEFAULT_BATCH_SIZE = 200
_MAX_CAS_RETRIES = 3


@dataclass(frozen=True, slots=True)
class FieldEncryptionRotationResult:
    """Summary of one bounded re-encryption sweep."""

    scanned_rows: int
    rotated_rows: int
    rotated_values: int
    cas_conflicts: int = 0


# Immutable append-only models whose records must never be rewritten in place
# (ADR-043-R7, core-F11). Their ciphertexts remain readable via MultiFernet
# fallbacks for their retention period.
_IMMUTABLE_MODEL_LABELS: frozenset[str] = frozenset(
    {
        "engine.operationinput",
        "engine.operationresult",
    }
)

# Ordinary JSONField columns explicitly owned by application services that
# persist ``enc:v1:`` ciphertexts via ``encrypt_value`` (core-F11, security-F7).
_EXPLICIT_MUTABLE_JSON_FIELDS: frozenset[tuple[str, str]] = frozenset(
    {
        ("engine.range", "cloud_content"),
        ("engine.runtimeplugininvocation", "preparation_result"),
    }
)


def _encrypted_fields_by_model() -> list[tuple[type[models.Model], tuple[models.Field, ...]]]:
    """Discover explicitly owned mutable encrypted fields, excluding immutable records."""
    discovered: list[tuple[type[models.Model], tuple[models.Field, ...]]] = []
    for model in apps.get_models():
        label = model._meta.label_lower
        if label in _IMMUTABLE_MODEL_LABELS:
            continue
        fields = tuple(
            field
            for field in model._meta.concrete_fields
            if isinstance(field, (EncryptedStringField, EncryptedJSONField))
            or (isinstance(field, models.JSONField) and (label, field.name) in _EXPLICIT_MUTABLE_JSON_FIELDS)
        )
        if fields:
            discovered.append((model, fields))
    return discovered


def _coerce_raw_json(value: object) -> object | None:
    """Return parsed JSON value for raw JSON column values."""
    result: object | None = None
    if isinstance(value, str):
        try:
            result = json.loads(value)
        except json.JSONDecodeError:
            result = None
    elif isinstance(value, (dict, list)):
        result = value
    return result


def _rotate_any_encrypted_leaves(data: object) -> tuple[object, int]:
    """Recursively rotate every ``enc:v1:`` string leaf needing rotation in a JSON value."""
    result: tuple[object, int] = (data, 0)
    if isinstance(data, str):
        if data.startswith(ENCRYPTED_VALUE_PREFIX) and encrypted_value_needs_rotation(data):
            result = (rotate_encrypted_value(data), 1)
    elif isinstance(data, list):
        items = []
        total = 0
        for item in data:
            new_item, count = _rotate_any_encrypted_leaves(item)
            items.append(new_item)
            total += count
        result = (items, total)
    elif isinstance(data, dict):
        out: dict[str, object] = {}
        total = 0
        for key, value in data.items():
            new_val, count = _rotate_any_encrypted_leaves(value)
            out[key] = new_val
            total += count
        result = (out, total)
    return result


def _count_needing_rotation_leaves(data: object) -> int:
    """Count ``enc:v1:`` string leaves in a JSON value that still require a fallback key."""
    total = 0
    if isinstance(data, str):
        total = 1 if data.startswith(ENCRYPTED_VALUE_PREFIX) and encrypted_value_needs_rotation(data) else 0
    elif isinstance(data, list):
        total = sum(_count_needing_rotation_leaves(item) for item in data)
    elif isinstance(data, dict):
        total = sum(_count_needing_rotation_leaves(value) for value in data.values())
    return total


def _build_field_cas_clause(
    field: models.Field,
    value: object,
    quote: Callable[[str], str],
) -> tuple[str, str, str, int] | None:
    """Return ``(clause, new_val, old_val, rotated_count)`` for one column if rotation is needed."""
    col_name = field.column or field.attname
    if isinstance(field, EncryptedStringField) and isinstance(value, str) and encrypted_value_needs_rotation(value):
        return f"{quote(col_name)} = %s", rotate_encrypted_value(value), value, 1
    if isinstance(field, models.JSONField) and value is not None:
        parsed = _coerce_raw_json(value)
        if isinstance(parsed, (dict, list)):
            new_data, count = _rotate_any_encrypted_leaves(parsed)
            if count > 0:
                old_raw = value if isinstance(value, str) else json.dumps(value)
                return f"{quote(col_name)} = %s", json.dumps(new_data), old_raw, count
    return None


def _build_cas_clauses(
    fields: tuple[models.Field, ...],
    raw_values: tuple[object, ...],
    quote: Callable[[str], str],
) -> tuple[list[str], list[str], list[str], list[str], int]:
    """Build SET/WHERE compare-and-swap clauses for one row's encrypted columns."""
    set_clauses: list[str] = []
    where_clauses: list[str] = []
    set_params: list[str] = []
    where_params: list[str] = []
    rotated_values = 0
    for field, value in zip(fields, raw_values, strict=True):
        entry = _build_field_cas_clause(field, value, quote)
        if entry is None:
            continue
        clause, new_val, old_val, count = entry
        set_clauses.append(clause)
        set_params.append(new_val)
        where_clauses.append(clause)
        where_params.append(old_val)
        rotated_values += count
    return set_clauses, where_clauses, set_params, where_params, rotated_values


def _rotate_row_cas(
    model: type[models.Model],
    pk: object,
    fields: tuple[models.Field, ...],
) -> tuple[int, bool]:
    """Re-encrypt raw stored ciphertexts for one row with FOR UPDATE + compare-and-swap."""
    pk_field = model._meta.pk
    if pk_field is None:
        return 0, False
    quote = connection.ops.quote_name
    table = quote(model._meta.db_table)
    pk_col = quote(pk_field.column or pk_field.attname)
    db_pk = pk_field.get_db_prep_value(pk, connection=connection)
    col_sql = ", ".join(quote(field.column or field.attname) for field in fields)
    lock_suffix = " FOR UPDATE" if connection.features.has_select_for_update else ""
    select_sql = f"SELECT {col_sql} FROM {table} WHERE {pk_col} = %s{lock_suffix}"  # nosec B608  # NOSONAR

    result: tuple[int, bool] = (0, True)
    for _ in range(_MAX_CAS_RETRIES):
        with connection.cursor() as cursor:
            cursor.execute(select_sql, [db_pk])  # NOSONAR
            raw_values = cursor.fetchone()
        if raw_values is None:
            result = (0, False)
            break
        set_clauses, extra_where, set_params, extra_params, rotated_values = _build_cas_clauses(
            fields, raw_values, quote
        )
        if not set_clauses:
            result = (0, False)
            break
        where_clauses = [f"{pk_col} = %s", *extra_where]
        update_sql = f"UPDATE {table} SET {', '.join(set_clauses)} WHERE {' AND '.join(where_clauses)}"  # nosec B608  # NOSONAR
        with connection.cursor() as cursor:
            cursor.execute(update_sql, [*set_params, db_pk, *extra_params])  # NOSONAR
            if cursor.rowcount == 1:
                result = (rotated_values, False)
                break
    return result


def _count_row_needing_rotation(fields: tuple[models.Field, ...], raw_values: tuple[object, ...]) -> int:
    """Count encrypted values in one raw DB row still requiring a fallback key."""
    total = 0
    for field, value in zip(fields, raw_values, strict=True):
        if isinstance(field, EncryptedStringField) and isinstance(value, str):
            if encrypted_value_needs_rotation(value):
                total += 1
        elif isinstance(field, models.JSONField) and value is not None:
            parsed = _coerce_raw_json(value)
            if isinstance(parsed, (dict, list)):
                total += _count_needing_rotation_leaves(parsed)
    return total


def _iter_model_pk_batches(model: type[models.Model], pk_name: str, batch_size: int) -> list[list[object]]:
    """Yield ordered primary-key batches for ``model`` without loading full model instances."""
    batches: list[list[object]] = []
    last_pk = None
    while True:
        qs = model._default_manager.order_by(pk_name)
        if last_pk is not None:
            qs = qs.filter(**{f"{pk_name}__gt": last_pk})
        batch_pks = list(qs.values_list(pk_name, flat=True)[:batch_size])
        if not batch_pks:
            break
        batches.append(batch_pks)
        last_pk = batch_pks[-1]
    return batches


def _count_model_needing_rotation(
    model: type[models.Model],
    fields: tuple[models.Field, ...],
    batch_size: int,
) -> int:
    """Count persisted ``enc:v1:`` values needing rotation across one model."""
    pk_field = model._meta.pk
    if pk_field is None:
        return 0
    quote = connection.ops.quote_name
    table = quote(model._meta.db_table)
    pk_col = quote(pk_field.column or pk_field.attname)
    col_sql = ", ".join(quote(field.column or field.attname) for field in fields)
    select_sql = f"SELECT {col_sql} FROM {table} WHERE {pk_col} = %s"  # nosec B608  # NOSONAR
    remaining = 0
    for batch_pks in _iter_model_pk_batches(model, pk_field.attname, batch_size):
        for pk in batch_pks:
            db_pk = pk_field.get_db_prep_value(pk, connection=connection)
            with connection.cursor() as cursor:
                cursor.execute(select_sql, [db_pk])  # NOSONAR
                raw_values = cursor.fetchone()
            if raw_values is not None:
                remaining += _count_row_needing_rotation(fields, raw_values)
    return remaining


def count_values_needing_rotation(*, batch_size: int = DEFAULT_BATCH_SIZE) -> int:
    """Return the count of persisted ``enc:v1:`` values still encrypted under fallback keys."""
    return sum(
        _count_model_needing_rotation(model, fields, batch_size) for model, fields in _encrypted_fields_by_model()
    )


def _rotate_model_batch(
    model: type[models.Model],
    batch_pks: list[object],
    fields: tuple[models.Field, ...],
) -> tuple[int, int, int, int]:
    """Rotate one transactional batch of rows for ``model``."""
    scanned = 0
    rotated_rows = 0
    rotated_values = 0
    cas_conflicts = 0
    with transaction.atomic():
        for pk in batch_pks:
            scanned += 1
            count, conflicted = _rotate_row_cas(model, pk, fields)
            if conflicted:
                cas_conflicts += 1
            elif count > 0:
                rotated_rows += 1
                rotated_values += count
    return scanned, rotated_rows, rotated_values, cas_conflicts


def rotate_encrypted_model_fields(*, batch_size: int = DEFAULT_BATCH_SIZE) -> FieldEncryptionRotationResult:
    """Re-encrypt all values stored under fallback Fernet keys onto the primary key.

    Reads and updates raw database column values via parameterized SQL with
    ``FOR UPDATE`` (when supported) and compare-and-swap so concurrent writers
    are never overwritten.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    scanned = 0
    rotated_rows = 0
    rotated_values = 0
    cas_conflicts = 0
    for model, fields in _encrypted_fields_by_model():
        pk_field = model._meta.pk
        if pk_field is None:
            continue
        for batch_pks in _iter_model_pk_batches(model, pk_field.attname, batch_size):
            b_scanned, b_rows, b_vals, b_conflicts = _rotate_model_batch(model, batch_pks, fields)
            scanned += b_scanned
            rotated_rows += b_rows
            rotated_values += b_vals
            cas_conflicts += b_conflicts
    return FieldEncryptionRotationResult(
        scanned_rows=scanned,
        rotated_rows=rotated_rows,
        rotated_values=rotated_values,
        cas_conflicts=cas_conflicts,
    )
