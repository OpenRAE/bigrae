"""Expected Guacamole bootstrap failure, below the bootstrap runner and its callers.

The session builders, the client binding, the bootstrap runner, and the API
adapter raise or catch this one class. It does not import those modules.
"""

from __future__ import annotations

from shared.errors import classify_user_message

_GENERIC_BOOTSTRAP_FAILURE = "Guacamole session bootstrap failed"


class BootstrapFailure(Exception):
    """Raised by a bootstrap builder for an expected user-facing failure."""

    def __init__(self, message: str, *, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = _normalise_status_code(status_code)
        # Select from authored messages before anything is persisted or reaches
        # an API response. Exact established messages are retained by the
        # classifier; an unexpected caller-provided value becomes generic.
        self.user_message = classify_user_message(
            message,
            default=_GENERIC_BOOTSTRAP_FAILURE,
        )


def _normalise_status_code(status_code: int) -> int:
    """Clamp persisted failure codes to HTTP error statuses."""
    if 400 <= status_code <= 599:
        return status_code
    return 500
