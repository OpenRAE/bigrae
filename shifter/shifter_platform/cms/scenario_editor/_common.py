"""Errors for scenario editor services."""

from shared.exceptions import CMSError


class ScenarioEditorError(CMSError):
    """Error raised by scenario editor operations."""

    @property
    def public_message(self) -> str:
        """Return the user-facing service message without debug details."""
        return self.message
