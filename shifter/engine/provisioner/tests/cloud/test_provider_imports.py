"""Provider resolution imports stay acyclic and keep one resolver.

A fresh process imports the provisioner ``config`` and ``cloud`` packages in both
orders. Both packages expose the same ``resolve_cloud_provider`` object. Provider
SDKs are base dependencies, so these imports can load them (#2868).
"""

import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("order", ["import config; import cloud", "import cloud; import config"])
def test_fresh_import_order_preserves_one_resolver(order):
    script = (
        order
        + """
from cloud.provider import resolve_cloud_provider
assert config.resolve_cloud_provider is resolve_cloud_provider
assert cloud.resolve_cloud_provider is resolve_cloud_provider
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
