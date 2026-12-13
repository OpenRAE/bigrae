"""Google Pub/Sub adapter implementing EventBus protocol (Django-free)."""

from __future__ import annotations

import logging
from typing import Protocol

from shared.contracts.cloud.exceptions import CloudEventBusError
from shared.contracts.cloud.gcp.base import build_topic_path, import_google_module

logger = logging.getLogger(__name__)

_PUBSUB_MODULE = "google.cloud.pubsub_v1"
_PUBSUB_IMPORT_ERROR = "GCP event bus support requires google-cloud-pubsub"


class _PublishFuture(Protocol):
    """Minimal Pub/Sub publish future surface."""

    def result(self, timeout: float | None = None) -> object: ...


class _PubSubPublisher(Protocol):
    """Minimal Pub/Sub publisher client surface."""

    def topic_path(self, project: str, topic: str) -> str: ...

    def publish(self, topic: str, data: bytes, **attrs: str) -> _PublishFuture: ...


class GCPEventBus:
    """Pub/Sub implementation of EventBus protocol."""

    def __init__(self, *, project_id: str = "", client: _PubSubPublisher | None = None) -> None:
        self._project_id = project_id
        self._client = client

    def publish(
        self,
        topic_id: str,
        message: str,
        attributes: dict[str, str] | None = None,
    ) -> None:
        """Publish an event payload to Pub/Sub."""
        logger.debug("publish: topic_id=%s", topic_id)
        try:
            if self._client is not None:
                client = self._client
            else:
                pubsub = import_google_module(_PUBSUB_MODULE)
                client = pubsub.PublisherClient()
            topic = build_topic_path(topic_id, client, project_id=self._project_id)
            client.publish(topic, message.encode("utf-8"), **(attributes or {})).result(timeout=30)
            logger.debug("publish: success topic_id=%s", topic_id)
        except ImportError as e:
            raise CloudEventBusError(_PUBSUB_IMPORT_ERROR) from e
        except Exception as e:  # noqa: BLE001  # lazy Google SDK boundary
            logger.error("publish: failed topic_id=%s exc_type=%s", topic_id, type(e).__name__, exc_info=False)
            raise CloudEventBusError(f"Failed to publish Pub/Sub event ({type(e).__name__})") from None
