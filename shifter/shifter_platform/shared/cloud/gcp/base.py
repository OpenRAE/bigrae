"""Shared Django-backed helpers for platform GCP cloud adapters."""

from __future__ import annotations

from typing import Protocol

from django.conf import settings

from shared.contracts.cloud.gcp.base import (
    build_secret_version_name as _build_secret_version_name,
)
from shared.contracts.cloud.gcp.base import (
    build_subscription_path as _build_subscription_path,
)
from shared.contracts.cloud.gcp.base import (
    build_topic_path as _build_topic_path,
)
from shared.contracts.cloud.gcp.base import (
    import_google_module,
)

__all__ = [
    "build_secret_version_name",
    "build_subscription_path",
    "build_topic_path",
    "get_project_id",
    "get_region",
    "import_google_module",
]


class _TopicPathClient(Protocol):
    """Minimal Pub/Sub publisher surface used to resolve topic paths."""

    def topic_path(self, project: str, topic: str) -> str: ...


class _SubscriptionPathClient(Protocol):
    """Minimal Pub/Sub subscriber surface used to resolve subscription paths."""

    def subscription_path(self, project: str, subscription: str) -> str: ...


def get_project_id() -> str:
    """Return the active GCP project ID."""
    project_id = (
        getattr(settings, "GCP_PROJECT_ID", None)
        or getattr(settings, "GOOGLE_CLOUD_PROJECT", None)
        or getattr(settings, "CLOUD_PROJECT_ID", None)
        or ""
    )
    return str(project_id)


def get_region() -> str:
    """Return the active GCP region."""
    region = getattr(settings, "GCP_REGION", None) or getattr(settings, "CLOUD_REGION", None) or ""
    return str(region)


def build_topic_path(topic_id: str, publisher_client: _TopicPathClient) -> str:
    """Resolve a fully-qualified Pub/Sub topic path for ``topic_id``."""
    return _build_topic_path(topic_id, publisher_client, project_id=get_project_id())


def build_subscription_path(subscription_id: str, subscriber_client: _SubscriptionPathClient) -> str:
    """Resolve a fully-qualified Pub/Sub subscription path for ``subscription_id``."""
    return _build_subscription_path(subscription_id, subscriber_client, project_id=get_project_id())


def build_secret_version_name(secret_id: str) -> str:
    """Resolve a fully-qualified Secret Manager secret version name for ``secret_id``."""
    return _build_secret_version_name(secret_id, project_id=get_project_id())
