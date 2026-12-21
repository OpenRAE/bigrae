"""Portal secret rotation policy Django settings (#3032).

Binds the deployment-owned portal secret rotation baseline policy at the
composition root. The policy is parsed and validated by
:mod:`shared.contracts.secret_rotation`; absent env yields the canonical
defaults (database=7, cognito=30, django=30, dc-domain-password=30).
"""

from __future__ import annotations

import os

from django.core.exceptions import ImproperlyConfigured

from shared.contracts.secret_rotation import (
    SecretRotationPolicy,
    SecretRotationPolicyError,
    load_policy_json,
)

__all__ = [
    "SECRET_ROTATION_POLICY",
]


def _load_policy() -> SecretRotationPolicy:
    """Parse the declared secret rotation baseline policy, failing closed on bad config."""
    try:
        return load_policy_json(os.environ.get("SECRET_ROTATION_POLICY_JSON"))
    except SecretRotationPolicyError as exc:
        raise ImproperlyConfigured(f"SECRET_ROTATION_POLICY_JSON is invalid: {exc}") from exc


#: Effective deployment secret rotation baseline policy (canonical defaults when unset).
SECRET_ROTATION_POLICY = _load_policy()
