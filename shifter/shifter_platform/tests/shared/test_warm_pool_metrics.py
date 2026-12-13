"""Tests for ``shared.warm_pool.metrics`` (#28).

Pins the observable contract: gauge/counter shape in the WarmPool namespace,
strictly low-cardinality dimensions (no user/request/scenario ids), closed claim
outcomes, and fail-soft emission (an observability blip never raises).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from shared.warm_pool.metrics import (
    CLAIM_FALLBACK,
    CLAIM_HIT,
    WarmPoolBucketSnapshot,
    build_gauge_metric_data,
    emit_claim_outcome,
    emit_gauges,
)


class _FakeClient:
    def __init__(self, *, boom: bool = False):
        self.calls: list[dict] = []
        self._boom = boom

    def put_metric_data(self, **kwargs):
        if self._boom:
            raise RuntimeError("cloud blip")
        self.calls.append(kwargs)


_SNAP = WarmPoolBucketSnapshot(
    bucket_id="gce-example", backend="gce", region="us-central1", ready=2, provisioning=1, unhealthy=0, claimed=3
)

_ALLOWED_DIMENSIONS = {"Bucket", "Backend", "Region", "Outcome"}


class TestGauges:
    def test_metric_data_shape_and_low_cardinality(self):
        data = build_gauge_metric_data([_SNAP])
        names = {d["MetricName"] for d in data}
        assert names == {"WarmPoolReady", "WarmPoolProvisioning", "WarmPoolUnhealthy", "WarmPoolClaimed"}
        for entry in data:
            assert entry["Unit"] == "Count"
            for dim in entry["Dimensions"]:
                assert dim["Name"] in _ALLOWED_DIMENSIONS

    def test_emit_gauges_uses_warm_pool_namespace(self):
        client = _FakeClient()
        assert emit_gauges([_SNAP], client=client) is True
        assert client.calls[0]["Namespace"] == "Shifter/WarmPool"

    def test_empty_snapshots_is_noop(self):
        client = _FakeClient()
        assert emit_gauges([], client=client) is True
        assert client.calls == []

    def test_emit_is_fail_soft(self):
        assert emit_gauges([_SNAP], client=_FakeClient(boom=True)) is False


class TestClaimOutcome:
    @pytest.mark.parametrize("outcome", [CLAIM_HIT, CLAIM_FALLBACK])
    def test_closed_outcomes_emit(self, outcome):
        client = _FakeClient()
        assert emit_claim_outcome(bucket_id="b", backend="gce", outcome=outcome, client=client) is True
        entry = client.calls[0]["MetricData"][0]
        assert entry["MetricName"] == "WarmPoolClaimOutcome"
        assert {d["Name"] for d in entry["Dimensions"]} <= _ALLOWED_DIMENSIONS

    def test_unknown_outcome_dropped(self):
        client = _FakeClient()
        assert emit_claim_outcome(bucket_id="b", backend="gce", outcome="weird", client=client) is False
        assert client.calls == []

    def test_fail_soft(self):
        assert (
            emit_claim_outcome(bucket_id="b", backend="gce", outcome=CLAIM_HIT, client=_FakeClient(boom=True)) is False
        )


class TestProviderPublisher:
    def test_emit_gauges_resolves_client_when_none(self, monkeypatch):
        import boto3
        from django.conf import settings

        seen: list = []
        monkeypatch.setattr(settings, "CLOUD_PROVIDER", "aws", raising=False)
        monkeypatch.setattr(
            boto3,
            "client",
            lambda name: SimpleNamespace(put_metric_data=lambda **kw: seen.append(kw)),
        )
        assert emit_gauges([_SNAP]) is True
        assert seen
        assert seen[0]["Namespace"] == "Shifter/WarmPool"

    def test_unsupported_provider_is_fail_soft(self, monkeypatch):
        from django.conf import settings

        monkeypatch.setattr(settings, "CLOUD_PROVIDER", "azure", raising=False)
        assert emit_gauges([_SNAP]) is False

    def test_gcp_series_keep_the_warm_pool_names(self, monkeypatch):
        from django.conf import settings
        from google.cloud import monitoring_v3

        created: list = []
        monkeypatch.setattr(settings, "CLOUD_PROVIDER", "gcp", raising=False)
        monkeypatch.setattr(settings, "GCP_PROJECT_ID", "proj-1", raising=False)
        monkeypatch.setattr(
            monitoring_v3,
            "MetricServiceClient",
            lambda: SimpleNamespace(create_time_series=lambda **kw: created.append(kw)),
        )
        assert emit_gauges([_SNAP]) is True
        assert created[0]["name"] == "projects/proj-1"
        series = created[0]["time_series"]
        assert len(series) == 4  # one point per gauge metric
        assert series[0].metric.type == "custom.googleapis.com/shifter.warmpool/warmpoolready"
        labels = {"Bucket": _SNAP.bucket_id, "Backend": _SNAP.backend, "Region": _SNAP.region}
        assert dict(series[0].metric.labels) == labels
        assert series[0].resource.labels["project_id"] == "proj-1"
