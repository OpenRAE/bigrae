"""Tests for range_terraform.runner module.

Covers provider and backend routing for the legacy-plan range runner.
"""

import os
from unittest.mock import Mock, call, patch

import pytest


def _range_cell_variables():
    from shared.contracts.range_cells import build_gcp_vm_range_cell_request, build_scenario_artifact

    artifact = build_scenario_artifact(
        {
            "spec_schema": "range_spec",
            "spec_version": "1",
            "payload": {"scenario_id": "scenario-a", "user_id": 7, "subnets": []},
        }
    )
    return build_gcp_vm_range_cell_request(
        request_id="req-123",
        range_id=42,
        scenario_artifact=artifact,
        network_bindings=[],
    )


class TestProviderRouting:
    """Test provider and backend routing for apply and destroy."""

    @pytest.mark.parametrize("provider", ["aws", "azure"])
    def test_apply_range_refuses_non_gcp_provider(self, monkeypatch, provider):
        """AWS ranges use the native ec2 backend, so the legacy runner refuses AWS."""
        from cloud.exceptions import CloudProviderNotImplementedError
        from range_terraform import runner

        monkeypatch.setattr(runner, "resolve_cloud_provider", lambda *a, **k: provider)

        with pytest.raises(CloudProviderNotImplementedError, match=provider):
            runner.apply_range("req-123", {"range_id": 42, "subnets": []})

    @pytest.mark.parametrize("provider", ["aws", "azure"])
    def test_destroy_range_refuses_non_gcp_provider(self, monkeypatch, provider):
        """Destroy refuses AWS and any other non-GCP provider in the same way."""
        from cloud.exceptions import CloudProviderNotImplementedError
        from range_terraform import runner

        monkeypatch.setattr(runner, "resolve_cloud_provider", lambda *a, **k: provider)

        with pytest.raises(CloudProviderNotImplementedError, match=provider):
            runner.destroy_range("req-123", variables={"range_id": 42, "subnets": []})

    @patch(
        "range_terraform.runner.vm_runtime_assets.apply_range_assets",
        return_value=[{"instance_id": "range-42-attack-attacker-1234"}],
    )
    @patch(
        "range_terraform.runner.scenario_pods.apply_range_assets",
        return_value=[{"instance_id": "range-42-attack-victim-5678-pod"}],
    )
    @patch(
        "range_terraform.runner.gdc_networks.apply_range_networks",
        return_value={"subnets": {"attack": {"subnet_id": "range-42-attack"}}, "instances": []},
    )
    def test_apply_range_gdc_purpose_gate(self, mock_network_apply, mock_pod_apply, mock_vm_apply):
        # Issue #1348 / ADR-030: the retained GDC substrate is reachable only under the
        # explicit non-user validation purpose. A generic (default live-fire) provision
        # is denied by the provisioner defense-in-depth check BEFORE any gdc_* apply
        # call, carrying the stable identity-or-policy code. Both branches share this
        # single patch set so no first-party seam mock count grows (ADR-019-R1).
        from shared.contracts.range_instantiation_policy import POLICY_DENIAL_CODE, InstantiationPurpose

        from cloud.exceptions import CloudError
        from range_terraform.runner import apply_range

        variables = {"range_id": 42, "subnets": []}
        subnets = {"attack": {"subnet_id": "range-42-attack"}}

        # Validation purpose: routes through the retained GDC runners.
        with patch.dict(os.environ, {"CLOUD_PROVIDER": "gcp", "GCP_RANGE_BACKEND": "gdc"}, clear=True):
            result = apply_range("req-123", variables, purpose=InstantiationPurpose.NON_USER_VALIDATION)

        assert result == {
            "subnets": subnets,
            "instances": [
                {"instance_id": "range-42-attack-attacker-1234"},
                {"instance_id": "range-42-attack-victim-5678-pod"},
            ],
        }
        mock_network_apply.assert_called_once_with("req-123", variables)
        mock_vm_apply.assert_called_once_with("req-123", variables, subnets)
        mock_pod_apply.assert_called_once_with("req-123", variables, subnets)

        mock_network_apply.reset_mock()
        mock_vm_apply.reset_mock()
        mock_pod_apply.reset_mock()

        # Default (live-fire) purpose: denied before any gdc_* apply call, and the
        # CloudError carries the permanent identity-or-policy classification.
        with (
            patch.dict(os.environ, {"CLOUD_PROVIDER": "gcp", "GCP_RANGE_BACKEND": "gdc"}, clear=True),
            pytest.raises(CloudError, match=r"not admitted for instantiation purpose 'live_fire'") as denial,
        ):
            apply_range("req-123", variables)

        assert denial.value.code == POLICY_DENIAL_CODE
        mock_network_apply.assert_not_called()
        mock_vm_apply.assert_not_called()
        mock_pod_apply.assert_not_called()

    @patch("range_terraform.runner.gdc_networks.destroy_range_networks")
    @patch("range_terraform.runner.vm_runtime_assets.destroy_range_assets")
    @patch("range_terraform.runner.scenario_pods.destroy_range_assets")
    def test_destroy_range_dispatches_to_gdc_asset_then_network_runner(
        self,
        mock_pod_destroy,
        mock_asset_destroy,
        mock_network_destroy,
    ):
        from range_terraform.runner import destroy_range

        order = Mock()
        order.attach_mock(mock_pod_destroy, "pod_destroy")
        order.attach_mock(mock_asset_destroy, "vm_destroy")
        order.attach_mock(mock_network_destroy, "network_destroy")

        with patch.dict(os.environ, {"CLOUD_PROVIDER": "gcp", "GCP_RANGE_BACKEND": "gdc"}, clear=True):
            destroy_range("req-123", variables={"range_id": 42, "subnets": []})

        mock_pod_destroy.assert_called_once_with("req-123", {"range_id": 42, "subnets": []})
        mock_asset_destroy.assert_called_once_with("req-123", {"range_id": 42, "subnets": []})
        mock_network_destroy.assert_called_once_with("req-123", {"range_id": 42, "subnets": []})
        assert order.mock_calls == [
            call.pod_destroy("req-123", {"range_id": 42, "subnets": []}),
            call.vm_destroy("req-123", {"range_id": 42, "subnets": []}),
            call.network_destroy("req-123", {"range_id": 42, "subnets": []}),
        ]

    def test_apply_range_dispatches_to_gce_range_cell_backend(self):
        from range_terraform.runner import apply_range

        variables = _range_cell_variables()
        calls = []

        def fake_apply(request_uuid, received_variables):
            calls.append((request_uuid, received_variables))
            return {"subnets": {"attack": {"subnet_id": "shifter-r-42-attack"}}, "instances": []}

        with patch.dict(os.environ, {"CLOUD_PROVIDER": "gcp", "GCP_RANGE_BACKEND": "gce"}, clear=True):
            result = apply_range("req-123", variables, gce_apply_range_cell=fake_apply)

        assert result == {"subnets": {"attack": {"subnet_id": "shifter-r-42-attack"}}, "instances": []}
        assert calls == [("req-123", variables)]

    def test_apply_range_uses_bound_gce_backend_after_selector_flip(self):
        from range_terraform.runner import apply_range

        variables = _range_cell_variables()

        # Exercise the real GCE dispatch and config loader. The persisted binding
        # must override the flipped deploy selector, reaching GCE config
        # validation (and no cloud boundary) rather than the GDC denial path.
        with (
            patch.dict(os.environ, {"CLOUD_PROVIDER": "gcp", "GCP_RANGE_BACKEND": "gdc"}, clear=True),
            pytest.raises(RuntimeError, match="Missing required GCE range-cell configuration"),
        ):
            apply_range("req-123", variables, backend="gce")

    def test_destroy_range_dispatches_to_gce_range_cell_backend(self):
        from range_terraform.runner import destroy_range

        variables = _range_cell_variables()
        calls = []

        def fake_destroy(request_uuid, received_variables):
            calls.append((request_uuid, received_variables))

        with patch.dict(os.environ, {"CLOUD_PROVIDER": "gcp", "GCP_RANGE_BACKEND": "gce"}, clear=True):
            destroy_range("req-123", variables=variables, gce_destroy_range_cell=fake_destroy)

        assert calls == [("req-123", variables)]

    def test_destroy_range_uses_bound_gce_backend_after_selector_flip(self):
        from range_terraform.runner import destroy_range

        variables = _range_cell_variables()

        # As above, the authored config error is observable evidence that real
        # destroy dispatch forwarded backend="gce" through to the GCE loader.
        with (
            patch.dict(os.environ, {"CLOUD_PROVIDER": "gcp", "GCP_RANGE_BACKEND": "gdc"}, clear=True),
            pytest.raises(RuntimeError, match="Missing required GCE range-cell configuration"),
        ):
            destroy_range("req-123", variables=variables, backend="gce")
