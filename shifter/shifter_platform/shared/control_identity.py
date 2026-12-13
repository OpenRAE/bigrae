"""Verify Google workload assertions from deployment-configured controllers."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shared.cloud.google_identity import GoogleRequest


class ControlAssertionError(ValueError):
    """A controller assertion failed verification. The message carries no token material."""


_UNAUTHORIZED = "control.unauthorized"
# Bound on the Google certificate request made during verification.
_CERTIFICATE_TIMEOUT_SECONDS = 5


def verify_google_control_assertion(
    assertion: str,
    *,
    audience: str,
    expected_subject: str,
    expected_subject_id: str,
    request: GoogleRequest | None = None,
) -> None:
    """Bind the verified email and immutable Google subject to applied identity.

    ``request`` replaces the default certificate transport.
    """
    from shared.cloud.google_identity import verify_google_id_token

    try:
        if (
            not assertion.startswith("Bearer ")
            or len(assertion) > 16_384
            or not re.fullmatch(r"\d{10,32}", expected_subject_id, flags=re.ASCII)
        ):
            raise ValueError
        claims = verify_google_id_token(
            assertion[7:], audience=audience, timeout=_CERTIFICATE_TIMEOUT_SECONDS, request=request
        )
        if (
            claims.get("email") != expected_subject
            or claims.get("email_verified") is not True
            or claims.get("sub") != expected_subject_id
        ):
            raise ValueError
    except Exception:  # noqa: BLE001  # fail-closed check; token errors can echo the bearer assertion
        raise ControlAssertionError(_UNAUTHORIZED) from None
