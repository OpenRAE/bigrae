"""Installer identity is required before signing and privileged execution."""

import hashlib
from types import ModuleType

import pytest

from instances.agent_assets import get_agent_presigned_url
from orchestrators.setup import SetupOrchestrator
from plans.linux_xdr_agent_install import LinuxXDRAgentInstallPlan
from plans.xdr_agent_install import XDRAgentInstallPlan


@pytest.mark.parametrize("plan", [LinuxXDRAgentInstallPlan, XDRAgentInstallPlan])
def test_installer_context_requires_validated_digest(plan):
    with pytest.raises(ValueError, match="digest"):
        plan.get_context({"agent_presigned_url": "https://storage.example.test/file"})


def test_agent_signing_pins_retained_version(monkeypatch):
    observed = {}

    class Storage:
        def generate_presigned_download_url(self, **kwargs):
            observed.update(kwargs)
            return "https://storage.example.test/versioned"

    cloud = ModuleType("cloud")
    cloud.get_object_storage = lambda: Storage()
    monkeypatch.setattr("instances.agent_assets.get_object_storage", cloud.get_object_storage)
    monkeypatch.setenv("AGENT_STORAGE_BUCKET", "synthetic-bucket")
    assert get_agent_presigned_url({"agent": {"s3_key": "installer", "sha256": "a" * 64, "object_version": "v1"}})
    assert observed["object_version"] == "v1"


def test_unverified_agent_cannot_mint_download(monkeypatch):
    monkeypatch.setenv("AGENT_STORAGE_BUCKET", "synthetic-bucket")
    with pytest.raises(ValueError, match="identity"):
        get_agent_presigned_url({"agent": {"s3_key": "installer"}})


def test_linux_rejects_replaced_bytes_before_install(tmp_path):
    import subprocess

    material = b"#!/bin/sh\nexit 0\n"
    source = tmp_path / "installer"
    source.write_bytes(material)
    ctx = LinuxXDRAgentInstallPlan.get_context(
        {
            "agent_presigned_url": source.as_uri(),
            "agent_sha256": hashlib.sha256(b"approved").hexdigest(),
        }
    )
    step = LinuxXDRAgentInstallPlan.steps[0]
    script = SetupOrchestrator._render_script(step.script, ctx, step.name).replace(
        "/var/lib/bigrae-installer", str(tmp_path / "private-stage")
    )
    result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, timeout=10)  # noqa: S603
    assert result.returncode != 0
    assert "integrity" in (result.stdout + result.stderr).lower()


def test_windows_verifies_digest_and_keeps_certificate_checks():
    script = XDRAgentInstallPlan.steps[1].script
    assert "Get-FileHash" in script
    assert script.index("Get-FileHash") < script.index("Start-Process")
    assert "--ssl-no-revoke" not in XDRAgentInstallPlan.steps[0].script


@pytest.mark.parametrize("plan", [LinuxXDRAgentInstallPlan, XDRAgentInstallPlan])
@pytest.mark.parametrize("digest", ["", "a" * 63, "g" * 64, "a\n" * 32])
def test_installer_rejects_malformed_digest_before_rendering(plan, digest):
    with pytest.raises(ValueError, match="digest"):
        plan.get_context({"agent_presigned_url": "https://storage.example.test/file", "agent_sha256": digest})


def test_linux_certificate_failure_does_not_accept_partial_download(tmp_path, monkeypatch):
    # Model curl's certificate refusal at the process boundary; no network or installer executes.
    binary = tmp_path / "curl"
    binary.write_text("#!/bin/sh\nexit 60\n")
    binary.chmod(0o700)
    import os
    import subprocess

    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    ctx = LinuxXDRAgentInstallPlan.get_context(
        {
            "agent_presigned_url": "https://storage.example.test/installer",
            "agent_sha256": "a" * 64,
        }
    )
    step = LinuxXDRAgentInstallPlan.steps[0]
    script = SetupOrchestrator._render_script(step.script, ctx, step.name)
    script = script.replace("/var/lib/bigrae-installer", str(tmp_path / "private-stage")).replace(
        "max_retries=5", "max_retries=1"
    )
    result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, timeout=10)  # noqa: S603
    assert result.returncode != 0
    assert not (tmp_path / "private-stage" / "path").exists()
