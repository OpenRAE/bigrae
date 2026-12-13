"""CloudWatch metric publisher."""

from __future__ import annotations

from typing import Any

import boto3
from botocore.client import BaseClient


class CloudWatchMetricPublisher:
    """Publish metric data with CloudWatch ``PutMetricData``."""

    def __init__(self, client: BaseClient | None = None) -> None:
        self._client = client or boto3.client("cloudwatch")

    def publish(self, *, namespace: str, metric_data: list[dict[str, Any]]) -> None:
        """Send one ``PutMetricData`` request."""
        self._client.put_metric_data(Namespace=namespace, MetricData=metric_data)
