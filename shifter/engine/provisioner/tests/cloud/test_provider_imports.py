"""Provider resolution imports remain acyclic and have no SDK side effects."""

import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("order", ["import config; import cloud", "import cloud; import config"])
def test_fresh_import_order_preserves_one_resolver(order):
    script = (
        order
        + """
import sys
from cloud.provider import resolve_cloud_provider
assert config.resolve_cloud_provider is resolve_cloud_provider
assert cloud.resolve_cloud_provider is resolve_cloud_provider
assert 'google.cloud.secretmanager' not in sys.modules
assert 'boto3' not in sys.modules
"""
    )
    result = subprocess.run(  # noqa: S603 - fixed interpreter and parametrized literal import statements
        [sys.executable, "-c", script],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
