"""Composition-root seam for Engine's read-only admin registrations (#3040)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from django.db.models import Model

    from shared.admin_policy import PolicyReadOnlyAdmin


def policy_admin_registrations() -> tuple[tuple[type[Model], type[PolicyReadOnlyAdmin]], ...]:
    """Return Engine-owned read-only admin registrations to the composition root."""
    # ``engine`` imports this facade while the app registry loads; the models load later.
    from engine.policy_admin import policy_admin_registrations as registrations

    return registrations()
