"""Installation recognition must not authorize cloud-specific runtime startup."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from config._runtime_env import resolve_cloud_provider


@pytest.mark.parametrize("testing", ["0", "1"])
def test_contract_only_backend_refused_before_runtime_defaults(testing):
    with pytest.raises(ImproperlyConfigured, match="runtime"):
        resolve_cloud_provider({"CLOUD_PROVIDER": "onprem", "TESTING": testing})


def test_onprem_factories_deny_all_capabilities(settings):
    from installation.contract import BackendCapability

    from shared.cloud import _provider_with_capability, get_object_storage
    from shared.cloud.exceptions import CloudProviderNotImplementedError

    settings.CLOUD_PROVIDER = "onprem"
    for capability in BackendCapability:
        with pytest.raises(CloudProviderNotImplementedError):
            _provider_with_capability(capability)
    with pytest.raises(CloudProviderNotImplementedError):
        get_object_storage()


def test_shell_secret_hydration_refuses_before_cloud_sdk(tmp_path):
    import installation

    # A provider stub makes an accidental fallback observable without network access.
    (tmp_path / "boto3.py").write_text(
        "def client(*args, **kwargs):\n    raise AssertionError('cloud-client-constructed')\n"
    )
    library = Path(__file__).resolve().parents[2] / "entrypoint-lib.sh"
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603
        [bash, "-c", 'source "$1"; fetch_runtime_secret "$2"', "test", str(library), "synthetic-reference"],
        env={
            **os.environ,
            "CLOUD_PROVIDER": "onprem",
            "PYTHONPATH": os.pathsep.join((str(tmp_path), str(Path(installation.__file__).resolve().parent.parent))),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "cloud-client-constructed" not in result.stderr
    assert "synthetic-reference" not in result.stderr
    assert "runtime" in result.stderr


def test_shell_secret_hydration_normalizes_registered_backend(tmp_path):
    import installation

    (tmp_path / "boto3.py").write_text(
        "def client(*args, **kwargs):\n"
        "    return Client()\n"
        "class Client:\n"
        "    def get_secret_value(self, **kwargs):\n"
        "        return {'SecretString': 'synthetic-payload'}\n"
    )
    library = Path(__file__).resolve().parents[2] / "entrypoint-lib.sh"
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603
        [bash, "-c", 'source "$1"; fetch_runtime_secret "$2"', "test", str(library), "synthetic-reference"],
        env={
            **os.environ,
            "CLOUD_PROVIDER": " AWS ",
            "PYTHONPATH": os.pathsep.join((str(tmp_path), str(Path(installation.__file__).resolve().parent.parent))),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "synthetic-payload"
