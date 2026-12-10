"""Pure instance lookup shared by the Range model and terminal service."""

from __future__ import annotations

from typing import Any


def find_instance_by_uuid(instances: list[dict[str, Any]] | None, uuid: str) -> dict[str, Any] | None:
    """Return the realized instance payload with the given UUID, or ``None``.

    Raises ``ValueError`` when ``uuid`` is empty, matching the historical
    ``Range.get_instance_by_uuid`` contract.
    """
    if not uuid:
        raise ValueError("uuid is required")
    if not instances:
        return None
    for instance in instances:
        if instance.get("uuid") == uuid:
            return instance
    return None
