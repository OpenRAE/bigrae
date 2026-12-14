"""AWS SNS adapter implementing EventBus protocol (Django-free)."""

from __future__ import annotations

import logging
from typing import Any

import boto3
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError

from shared.contracts.cloud.exceptions import CloudEventBusError

logger = logging.getLogger(__name__)


class AWSEventBus:
    """SNS implementation of EventBus protocol."""

    def __init__(
        self,
        *,
        region: str = "us-east-2",
        endpoint_url: str | None = None,
        client: BaseClient | None = None,
    ) -> None:
        self._region = region or "us-east-2"
        self._endpoint_url = endpoint_url or None
        self._client = client

    def _get_client(self) -> BaseClient:
        if self._client is not None:
            return self._client
        return boto3.client("sns", region_name=self._region, endpoint_url=self._endpoint_url)

    def publish(
        self,
        topic_id: str,
        message: str,
        attributes: dict[str, str] | None = None,
    ) -> None:
        """Publish an event payload to SNS."""
        logger.debug("publish: topic_id=%s", topic_id)
        try:
            client = self._get_client()
            kwargs: dict[str, Any] = {
                "TopicArn": topic_id,
                "Message": message,
            }
            if attributes:
                kwargs["MessageAttributes"] = {
                    k: {"DataType": "String", "StringValue": v} for k, v in attributes.items()
                }
            client.publish(**kwargs)
            logger.debug("publish: success topic_id=%s", topic_id)
        except ClientError as e:
            code = (e.response.get("Error") or {}).get("Code") or type(e).__name__
            logger.error("publish: failed topic_id=%s code=%s", topic_id, code, exc_info=False)
            raise CloudEventBusError(f"Failed to publish to SNS ({code})") from None
        except BotoCoreError as e:
            logger.error("publish: failed topic_id=%s exc_type=%s", topic_id, type(e).__name__, exc_info=False)
            raise CloudEventBusError(f"Failed to publish to SNS ({type(e).__name__})") from None
