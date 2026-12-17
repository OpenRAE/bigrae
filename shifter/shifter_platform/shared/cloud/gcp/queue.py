"""Google Pub/Sub adapters implementing QueueConsumer and QueuePublisher."""

from __future__ import annotations

import logging

import google.cloud.pubsub_v1 as pubsub_v1

from shared.cloud.exceptions import CloudQueueError
from shared.cloud.gcp.base import build_subscription_path, build_topic_path

logger = logging.getLogger(__name__)


class GCPQueueConsumer:
    """Pub/Sub subscription consumer implementation of QueueConsumer."""

    @staticmethod
    def receive_messages(
        queue_id: str,
        max_messages: int = 10,
        wait_time: int = 20,
    ) -> list[dict[str, str]]:
        try:
            client = pubsub_v1.SubscriberClient()
            subscription = build_subscription_path(queue_id, client)
            response = client.pull(
                request={"subscription": subscription, "max_messages": max_messages},
                timeout=wait_time,
            )
            return [
                {
                    "message_id": msg.message.message_id,
                    "body": msg.message.data.decode("utf-8"),
                    "receipt_handle": msg.ack_id,
                }
                for msg in response.received_messages
            ]
        except Exception as e:
            if e.__class__.__name__ == "DeadlineExceeded":
                return []
            raise CloudQueueError(f"Failed to receive Pub/Sub messages: {e}") from e

    @staticmethod
    def delete_message(queue_id: str, receipt_handle: str) -> None:
        try:
            client = pubsub_v1.SubscriberClient()
            subscription = build_subscription_path(queue_id, client)
            client.acknowledge(request={"subscription": subscription, "ack_ids": [receipt_handle]})
        except Exception as e:
            raise CloudQueueError(f"Failed to ack Pub/Sub message: {e}") from e


class GCPQueuePublisher:
    """Pub/Sub topic publisher implementation of QueuePublisher."""

    @staticmethod
    def send_message(queue_id: str, body: str) -> None:
        logger.debug("send_message: queue=%s", queue_id)
        try:
            client = pubsub_v1.PublisherClient()
            topic = build_topic_path(queue_id, client)
            client.publish(topic, body.encode("utf-8")).result(timeout=30)
        except Exception as e:
            logger.exception("send_message: failed queue=%s", queue_id)
            raise CloudQueueError(f"Failed to publish Pub/Sub message: {e}") from e
