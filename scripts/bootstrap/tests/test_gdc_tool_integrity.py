"""Approved executable identities are required before bootstrap mutation."""

import subprocess

import pytest

from bootstrap_core import GDCBootstrapConfig
from gdc_cluster import render_gdc_prepare_workstation_script
from gdc_tool_integrity import validate_workstation_tools


def approved_config(**overrides):
    values = {
        "project_id": "synthetic-project",
        "docker_package_version": "26.1.3-0ubuntu1",
        "kubectl_version": "v1.34.2",
        "kubectl_sha256": "a" * 64,
        "bmctl_sha256": "b" * 64,
    }
    values.update(overrides)
    return GDCBootstrapConfig(**values)


@pytest.mark.parametrize(
    "field,value",
    [
        ("kubectl_version", "stable"),
        ("docker_package_version", ""),
        ("docker_package_version", "1\u0661"),
        ("kubectl_version", "v\uff11.2.3"),
        ("kubectl_sha256", ""),
        ("bmctl_sha256", "not-a-hash"),
    ],
)
def test_bootstrap_refuses_unpinned_executables(field, value):
    with pytest.raises(ValueError):
        render_gdc_prepare_workstation_script(approved_config(**{field: value}))


def test_bootstrap_renders_pinned_signed_packages_and_checked_binaries():
    script = render_gdc_prepare_workstation_script(approved_config())
    assert "get.docker.com" not in script and "stable.txt" not in script
    assert "docker.io=26.1.3-0ubuntu1" in script
    assert "/v1.34.2/bin/linux/amd64/kubectl" in script
    assert script.index("sha256sum --check") < script.index('install -m 755 "$kubectl_tmp"')
    assert subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).returncode == 0


def test_default_bootstrap_pins_fail_closed():
    with pytest.raises(ValueError):
        validate_workstation_tools(GDCBootstrapConfig(project_id="synthetic"))


@pytest.mark.parametrize("corrupt", [False, True])
def test_rendered_checksum_rejects_replaced_tool_bytes(tmp_path, corrupt):
    import hashlib
    import shlex

    approved = b"synthetic kubectl bytes"
    artifact = tmp_path / "kubectl"
    artifact.write_bytes(b"replaced bytes" if corrupt else approved)
    script = render_gdc_prepare_workstation_script(approved_config(kubectl_sha256=hashlib.sha256(approved).hexdigest()))
    check = next(line for line in script.splitlines() if "printf" in line and '"$kubectl_tmp"' in line)
    result = subprocess.run(
        ["/bin/bash", "-c", "kubectl_tmp=" + shlex.quote(str(artifact)) + "\n" + check],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode != 0) is corrupt
