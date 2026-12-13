"""Cloud Monitoring metric publisher (PLAT-002, #671).

Translates CloudWatch-shaped metric data into Cloud Monitoring custom-metric
time series. Each series has one gauge point on the project-scoped ``global``
monitored resource. ``MetricSeriesNaming`` keeps the existing series names and
label keys of each caller. ``metric_kind`` and ``value_type`` belong to the
metric descriptor, so a written series does not set them.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from google.cloud import monitoring_v3

from shared.cloud.types import MetricSeriesNaming

if TYPE_CHECKING:
    from google.cloud.monitoring_v3 import MetricServiceClient

_TYPE_ROOT = "custom.googleapis.com/"
_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


def _label_key(dimension_name: str, naming: MetricSeriesNaming) -> str:
    """Return the label key for a dimension; ``NamePrefix`` becomes ``name_prefix`` in snake case."""
    name = str(dimension_name)
    return _CAMEL_BOUNDARY.sub("_", name).lower() if naming.snake_case_labels else name


def _metric_type(namespace: str, metric_name: str, naming: MetricSeriesNaming) -> str:
    """Return the custom metric type for one metric of ``namespace``."""
    prefix = naming.type_prefix or namespace.strip("/").replace("/", ".").lower()
    name = str(metric_name)
    return f"{_TYPE_ROOT}{prefix}/{name.lower() if naming.lowercase_names else name}"


def build_time_series(
    metric_data: list[dict[str, Any]],
    *,
    namespace: str,
    naming: MetricSeriesNaming,
    project_id: str,
    timestamp_seconds: int,
) -> list[dict[str, Any]]:
    """Translate metric data into ``monitoring_v3.TimeSeries`` mappings, one for each entry."""
    resource = {"type": "global", "labels": {"project_id": project_id}}
    return [
        {
            "metric": {
                "type": _metric_type(namespace, entry["MetricName"], naming),
                "labels": {_label_key(dim["Name"], naming): str(dim["Value"]) for dim in entry.get("Dimensions", [])},
            },
            "resource": resource,
            "points": [
                {
                    "interval": {"end_time": {"seconds": int(timestamp_seconds)}},
                    "value": {"double_value": float(entry["Value"])},
                }
            ],
        }
        for entry in metric_data
    ]


class GCPMetricPublisher:
    """Publish metric data with Cloud Monitoring ``CreateTimeSeries``."""

    def __init__(
        self,
        project_id: str,
        *,
        naming: MetricSeriesNaming | None = None,
        client: MetricServiceClient | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._project_id = project_id
        self._naming = naming or MetricSeriesNaming()
        self._client = client or monitoring_v3.MetricServiceClient()
        self._now = now

    def put_metric_data(self, *, Namespace: str, MetricData: list[dict[str, Any]]) -> None:
        """Write one gauge point for each metric entry."""
        mappings = build_time_series(
            MetricData,
            namespace=Namespace,
            naming=self._naming,
            project_id=self._project_id,
            timestamp_seconds=int(self._now()),
        )
        time_series = [monitoring_v3.TimeSeries(mapping) for mapping in mappings]
        self._client.create_time_series(name=f"projects/{self._project_id}", time_series=time_series)
