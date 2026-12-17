"""Deployment selection must reject retired inputs and isolate shared GCP state."""

import pytest

import preflight


@pytest.mark.parametrize("mode", [preflight.Mode.CI, preflight.Mode.LOCAL])
def test_preflight_rejects_an_invalid_aws_deployment_name_before_checking_dependencies(mode):
    def unexpected_tool_check(_name):
        pytest.fail("an invalid deployment name reached tool checks")

    report = preflight.run_preflight(
        preflight.Cloud.AWS, mode, "Proof_Name", host=preflight.PreflightHost(env={}, tool_exists=unexpected_tool_check)
    )
    assert not report.ok
    assert report.failures[0].name == "environment"
