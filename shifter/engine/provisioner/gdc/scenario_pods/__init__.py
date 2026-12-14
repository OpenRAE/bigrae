"""GDC mixed-asset scenario Pod lifecycle for shared L2 subnets.

The package has three private submodules:

- ``_kube``: Kubernetes client construction and Pod apply and wait helpers.
- ``_manifest``: Pod names, labels, and manifest construction.
- ``_ops``: power operations and range-asset apply and destroy orchestration.

This package exports the public lifecycle entry points from ``_ops``.
"""

from __future__ import annotations

from ._ops import apply_range_assets, destroy_range_assets, run_power_operation

__all__ = [
    "apply_range_assets",
    "destroy_range_assets",
    "run_power_operation",
]
