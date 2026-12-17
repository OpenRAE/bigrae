"""Google ID-token verification with a bounded certificate transport.

Verifies the token signature, expiry, issuer family, and audience. Callers keep
their own claim, subject, and admission checks.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol

from google.auth.transport.requests import Request
from google.oauth2 import id_token

if TYPE_CHECKING:
    from google.auth.transport import Response


class GoogleRequest(Protocol):
    """Bounded HTTP callback consumed by Google's token verification transport."""

    def __call__(
        self,
        url: str,
        method: str = "GET",
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> Response:
        """Perform one bounded certificate request for token verification."""
        ...


def verify_google_id_token(
    token: str, *, audience: str, timeout: float, request: GoogleRequest | None = None
) -> Mapping[str, Any]:
    """Return the verified claims of a Google-signed ID token for ``audience``.

    The certificate request stops after ``timeout`` seconds. ``request`` replaces
    the default HTTP transport.
    """
    transport = request or partial(Request(), timeout=timeout)
    return id_token.verify_oauth2_token(token, transport, audience=audience)
