"""Tests for range_terraform.variables provider dispatch and per-instance shape.

The legacy-plan variable builders serve only the GCP backends. AWS ranges use
the native ``ec2`` backend, so ``_resolve_instance_type`` and
``_build_range_terraform_variables`` refuse AWS and any other non-GCP provider.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


class TestResolveInstanceTypeProviderDispatch:
    """``_resolve_instance_type`` must fail closed for every non-GCP provider."""

    @pytest.mark.parametrize("provider", ["aws", "azure"])
    @pytest.mark.parametrize("override", [None, "custom.type"])
    def test_raises_for_non_gcp_provider(self, monkeypatch, provider, override):
        from cloud.exceptions import CloudProviderNotImplementedError
        from range_terraform import variables as range_terraform_variables

        # Object-form monkeypatch on the module's own imported resolver reference
        # (ADR-019 boundary-mock-policy), so a third backend is also exercised.
        monkeypatch.setattr(range_terraform_variables, "resolve_cloud_provider", lambda *a, **k: provider)

        with pytest.raises(CloudProviderNotImplementedError, match=provider):
            range_terraform_variables._resolve_instance_type(override)

    def test_gcp_returns_the_override_or_empty(self, monkeypatch):
        """GCP sizes VMs from profiles, so only an explicit override is carried.

        No AWS ``*_INSTANCE_TYPE`` environment variable is needed (D24).
        """
        from range_terraform import variables as range_terraform_variables

        monkeypatch.setenv("CLOUD_PROVIDER", "gcp")
        for name in ("KALI_INSTANCE_TYPE", "VICTIM_INSTANCE_TYPE", "WINDOWS_INSTANCE_TYPE", "DC_INSTANCE_TYPE"):
            monkeypatch.delenv(name, raising=False)

        assert range_terraform_variables._resolve_instance_type("custom.type") == "custom.type"
        assert range_terraform_variables._resolve_instance_type(None) == ""


class TestBuildRangeTerraformVariablesProviderDispatch:
    """``_build_range_terraform_variables`` must fail closed for every non-GCP provider."""

    @pytest.mark.parametrize("provider", ["aws", "azure"])
    def test_raises_for_non_gcp_provider(self, monkeypatch, provider):
        from cloud.exceptions import CloudProviderNotImplementedError
        from range_terraform import variables as range_terraform_variables

        monkeypatch.setenv("CLOUD_PROVIDER", "gcp")
        monkeypatch.setenv("ENVIRONMENT", "dev")
        monkeypatch.setattr(
            range_terraform_variables,
            "load_range_network_config",
            lambda: SimpleNamespace(
                network_id="vpc-test",
                network_cidr="10.1.0.0/16",
                primary_portal_cidr="10.0.0.0/16",
            ),
        )
        monkeypatch.setattr(range_terraform_variables, "get_range_availability_zone", lambda: "us-east-2a")
        # The provider check at the end of _build_range_terraform_variables reads
        # db.state._get_cloud_provider (imported into range_terraform.variables); patch
        # that reference so no subnets/instances need to exist to reach it.
        monkeypatch.setattr(range_terraform_variables, "_get_cloud_provider", lambda: provider)

        with pytest.raises(CloudProviderNotImplementedError, match=provider):
            range_terraform_variables._build_range_terraform_variables(
                request_id="req-1",
                range_id=1,
                user_id=2,
                range_spec={"ngfw": False, "subnets": []},
            )


class TestBuildTfInstanceSftpRoot:
    """The guest SFTP root is operator image metadata, never scenario input (#375)."""

    @pytest.fixture(autouse=True)
    def _gcp_provider(self, monkeypatch):
        monkeypatch.setenv("CLOUD_PROVIDER", "gcp")

    def test_base_ami_keeps_the_reference_root_per_os(self):
        from range_terraform import variables as range_terraform_variables

        assert (
            range_terraform_variables._build_tf_instance({"os_type": "kali", "role": "attacker"})["sftp_root_directory"]
            == "/home/kali"
        )
        assert (
            range_terraform_variables._build_tf_instance({"os_type": "ubuntu", "role": "victim"})["sftp_root_directory"]
            == "/home/ubuntu"
        )
        # DC keeps the Windows Administrator root.
        assert (
            range_terraform_variables._build_tf_instance({"os_type": "ubuntu", "role": "dc"})["sftp_root_directory"]
            == "/C:/Users/Administrator/Downloads"
        )

    def test_scenario_supplied_root_is_ignored(self):
        """Tenant/scenario input must not widen the guest SFTP root (security)."""
        from range_terraform import variables as range_terraform_variables

        built = range_terraform_variables._build_tf_instance(
            {"os_type": "kali", "role": "attacker", "sftp_root_directory": "/"}
        )
        assert built["sftp_root_directory"] == "/home/kali"

    def test_ami_key_override_fails_closed_with_no_root(self):
        """An overridden image has no operator root source, so it retains no root."""
        from range_terraform import variables as range_terraform_variables

        inst = {"os_type": "kali", "role": "attacker", "ami_key": "custom-kali"}
        assert range_terraform_variables._build_tf_instance(inst)["sftp_root_directory"] == ""

    def test_unknown_os_has_empty_root(self):
        from range_terraform import variables as range_terraform_variables

        assert (
            range_terraform_variables._build_tf_instance({"os_type": "amazon-linux", "role": "victim"})[
                "sftp_root_directory"
            ]
            == ""
        )


class TestPinnedRangeEgressMode:
    """The pinned per-range egress decision drives the range egress mode (PLAT-238)."""

    def test_none_resolves_to_none_regardless_of_env(self, monkeypatch):
        from range_terraform import variables as range_terraform_variables

        # Even a deployment env of allowlist must not override a pinned `none`.
        monkeypatch.setenv("RANGE_EGRESS_MODE", "allowlist")
        assert range_terraform_variables._resolve_range_egress_mode("none") == "none"

    def test_status_quo_inherits_the_deployment_baseline(self, monkeypatch):
        from range_terraform import variables as range_terraform_variables

        monkeypatch.setenv("RANGE_EGRESS_MODE", "none")
        assert range_terraform_variables._resolve_range_egress_mode("status-quo") == "none"
        monkeypatch.setenv("RANGE_EGRESS_MODE", "allowlist")
        assert range_terraform_variables._resolve_range_egress_mode("status-quo") == "allowlist"

    def test_deny_all_and_allowlist_keep_a_routed_bridge(self):
        from range_terraform import variables as range_terraform_variables

        assert range_terraform_variables._resolve_range_egress_mode("deny-all") == "allowlist"
        assert range_terraform_variables._resolve_range_egress_mode("allowlist") == "allowlist"

    def test_unknown_pinned_mode_fails_closed_instead_of_routing(self):
        from range_terraform import variables as range_terraform_variables

        # A malformed/unknown pinned posture must never silently resolve to a routed
        # (egress-capable) bridge.
        with pytest.raises(ValueError, match="Unknown pinned range egress mode"):
            range_terraform_variables._resolve_range_egress_mode("wide-open")

    def test_pinned_none_yields_no_nat_terraform_vars(self, monkeypatch):
        from range_terraform import variables as range_terraform_variables

        monkeypatch.setenv("CLOUD_PROVIDER", "gcp")
        monkeypatch.setenv("ENVIRONMENT", "dev")
        # A permissive deployment baseline must not leak into a pinned-none range.
        monkeypatch.setenv("RANGE_EGRESS_MODE", "allowlist")
        monkeypatch.setenv("S3_ENDPOINT_ID", "vpce-s3")
        monkeypatch.setattr(
            range_terraform_variables,
            "load_range_network_config",
            lambda: SimpleNamespace(
                network_id="vpc-test",
                network_cidr="10.1.0.0/16",
                primary_portal_cidr="10.0.0.0/16",
            ),
        )
        monkeypatch.setattr(range_terraform_variables, "get_range_availability_zone", lambda: "us-east-2a")
        monkeypatch.setattr(range_terraform_variables, "_get_cloud_provider", lambda: "gcp")

        variables = range_terraform_variables._build_range_terraform_variables(
            request_id="req-1",
            range_id=1,
            user_id=2,
            range_spec={"ngfw": False, "subnets": []},
            pinned_egress_mode="none",
        )

        assert variables["range_egress_mode"] == "none"
        # No S3 gateway endpoint association is left as an accidental egress lane.
        assert variables["s3_endpoint_id"] == ""
