"""Select the one range backend that realizes an operation.

This module is the composition root of the native range lifecycle: it alone maps
a persisted ``range_backend`` slug to its implementation. ``realization.backend_interface``
defines what a backend provides.
``shared.contracts.range_instantiation_policy.RANGE_BACKENDS`` remains the
registration and purpose policy (ADR-039-R7); this mapping is dispatch, not
authorization.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from realization.backend_interface import RangeBackend, UnsupportedRangeBackend
from realization.ec2.range_backend import Ec2RangeBackend
from realization.gcp.cloud_projects import prepare_cloud_plan
from realization.gcp.range_backend import GceRangeBackend

if TYPE_CHECKING:
    from shared.contracts.raes.operation_input import RaesOperationInput


def _gce() -> RangeBackend:
    """Return a GCE range-cell backend."""
    return GceRangeBackend()


def _ec2() -> RangeBackend:
    """Return a native EC2 backend that refuses GCP native cloud work during preparation."""
    return Ec2RangeBackend(prepare=prepare_cloud_plan)


def _unsupported() -> RangeBackend:
    """Return the refusal for a binding without an implementation."""
    return UnsupportedRangeBackend(prepare=prepare_cloud_plan)


_BACKENDS: Mapping[str, Callable[[], RangeBackend]] = {"ec2": _ec2, "gce": _gce}


def select_range_backend(operation_input: RaesOperationInput) -> RangeBackend:
    """Return a new backend for one operation, selected from its immutable input."""
    return _BACKENDS.get(operation_input.range_backend or "", _unsupported)()
