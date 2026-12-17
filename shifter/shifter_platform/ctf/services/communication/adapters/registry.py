"""Closed channel-adapter registry with the in-app and email adapters registered.

Registration is explicit and closed: it runs once when this module loads, not
through a plugin hook or ``AppConfig.ready``. Callers that resolve or list
adapters import them from here so the registration always precedes the lookup.
"""

from __future__ import annotations

from .contract import get_adapter, register_adapter, registered_channels
from .email import EmailAdapter
from .inapp import InAppAdapter

register_adapter(InAppAdapter())
register_adapter(EmailAdapter())

__all__ = ["get_adapter", "registered_channels"]
