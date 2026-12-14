"""`packer validate` for the AWS and GCP template directories, with each directory's shared declarations.

Packer checks syntax, variable constraints, plugin configuration, and provisioner
file references. The synthetic values below exercise both accepted and rejected
inputs; no test builds an image or authenticates to a cloud.
"""

import os
import subprocess
from pathlib import Path

import pytest

PACKER_DIR = Path(__file__).parent.parent
GCP_DIR = PACKER_DIR / "gcp"
SYNTHETIC_WINRM_PASSWORD = "validate-only-placeholder-0"
# A Windows build needs the per-build WinRM certificate; validation reads only that it is set.
SYNTHETIC_TLS_PFX = "-var=winrm_tls_pfx=dmFsaWRhdGUtb25seQ=="

pytestmark = pytest.mark.integration


def _env() -> dict[str, str]:
    """The caller's environment without inherited Packer variables, which would change the configuration."""
    return {key: value for key, value in os.environ.items() if not key.startswith("PKR_VAR_")}


def _packer(packer_bin: str, directory: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603  # resolved Packer executable, fixed argv, test-owned inputs
        [packer_bin, *args],
        cwd=directory,
        env=_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


@pytest.fixture(scope="module")
def initialized(packer_bin):
    """Packer with the plugin versions in packer-plugins.lock installed.

    scripts/bake/install-packer-plugins.sh installs them from hash-checked
    archives. The tests do not run `packer init`, which would download a
    missing plugin without that check.
    """
    installed = _packer(packer_bin, PACKER_DIR, "plugins", "installed").stdout.split()
    for line in (PACKER_DIR / "packer-plugins.lock").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            source, version, _ = line.split()
            binary = f"/{source}/packer-plugin-{source.rsplit('/', 1)[1]}_v{version}_x5.0_linux_amd64"
            assert any(path.endswith(binary) for path in installed), (
                f"{source} {version} is not installed: run scripts/bake/install-packer-plugins.sh"
            )
    return packer_bin


@pytest.fixture
def content_seed(tmp_path):
    seed = tmp_path / "content-seed.ps1"
    seed.write_text("param([string]$DnsForwarder)\n")
    return seed


def _validate(packer_bin: str, directory: Path, *variables: str) -> subprocess.CompletedProcess:
    return _packer(packer_bin, directory, "validate", "-var-file=dev.pkrvars.hcl", *variables, ".")


@pytest.mark.parametrize("with_seed", [False, True], ids=["base-dc", "content-seed"])
def test_aws_templates_are_valid(initialized, content_seed, with_seed):
    variables = [f"-var=winrm_bootstrap_password={SYNTHETIC_WINRM_PASSWORD}", SYNTHETIC_TLS_PFX]
    if with_seed:
        variables.append(f"-var=dc_content_script={content_seed}")
    result = _validate(initialized, PACKER_DIR, *variables)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("password", ["", "short", "has a space in it 0123"], ids=["missing", "short", "charset"])
def test_aws_windows_bakes_reject_a_missing_or_malformed_winrm_password(initialized, password):
    result = _validate(initialized, PACKER_DIR, f"-var=winrm_bootstrap_password={password}", SYNTHETIC_TLS_PFX)
    assert result.returncode != 0


def test_aws_windows_bakes_require_the_winrm_certificate(initialized):
    result = _validate(initialized, PACKER_DIR, f"-var=winrm_bootstrap_password={SYNTHETIC_WINRM_PASSWORD}")
    assert result.returncode != 0
    assert "winrm_tls_pfx is required for Windows builds" in " ".join((result.stdout + result.stderr).split())


def test_gcp_templates_are_valid(initialized):
    result = _validate(initialized, GCP_DIR, SYNTHETIC_TLS_PFX)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("image_type", ["windows", "dc", "dc-prebaked"])
def test_gcp_windows_builds_require_the_winrm_certificate(initialized, image_type):
    result = _validate(initialized, GCP_DIR, f"-only=googlecompute.{image_type}")
    assert result.returncode != 0
    assert "winrm_tls_pfx is required for Windows builds" in " ".join((result.stdout + result.stderr).split())


@pytest.mark.parametrize("image_type", ["ubuntu", "kali"])
def test_gcp_linux_builds_need_no_winrm_certificate(initialized, image_type):
    result = _validate(initialized, GCP_DIR, f"-only=googlecompute.{image_type}")
    assert result.returncode == 0, result.stderr


def test_gcp_dc_profile_is_valid_with_a_content_seed(initialized, content_seed):
    result = _validate(
        initialized,
        GCP_DIR,
        "-var-file=dc-profiles/example.pkrvars.hcl",
        f"-var=dc_content_script={content_seed}",
        SYNTHETIC_TLS_PFX,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "variable",
    ["source_revision=main", "source_revision=" + "A" * 40, "build_id=123", "build_id=1-1 OR x"],
)
def test_gcp_templates_reject_a_malformed_build_binding(initialized, variable):
    result = _validate(initialized, GCP_DIR, f"-var={variable}", SYNTHETIC_TLS_PFX)
    assert result.returncode != 0
