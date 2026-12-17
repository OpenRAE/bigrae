"""Hooks of the native provisioner resources (ADR-043).

A native resource owns its row generation, so it fences, authorizes, fails, and
cleans up its own operations. Each table maps a resource name to its hook.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from uuid import UUID

from engine.models import ProvisionerLaunchIntent
from engine.services._gcp_project.operations import authorize_project_operation, validate_project_operation
from engine.services._range_credentials import (
    authorize_rotation_operation,
    enqueue_interrupted_rotation,
    fail_rotation_dispatch,
    validate_rotation_operation,
)
from engine.services._vpn.profile_operations import (
    authorize_vpn_operation,
    enqueue_interrupted_vpn_cleanup,
    validate_vpn_operation,
)
from engine.services._worker.trials import (
    authorize_worker_trial_operation,
    enqueue_interrupted_worker_trial,
    fail_worker_trial_dispatch,
    validate_worker_trial_operation,
)

INPUT_FENCES: Mapping[str, Callable[[dict[str, object], UUID | str | None], object]] = {
    "range-project": validate_project_operation,
    "vpn-profile": validate_vpn_operation,
    "worker-trial": validate_worker_trial_operation,
    "range-credentials": validate_rotation_operation,
}
AUTHORIZERS: Mapping[str, Callable[[dict[str, object], UUID | str | None], None]] = {
    "range-project": authorize_project_operation,
    "vpn-profile": authorize_vpn_operation,
    "worker-trial": authorize_worker_trial_operation,
    "range-credentials": authorize_rotation_operation,
}
DISPATCH_FAILURES: Mapping[str, Callable[[dict[str, object], UUID | str], bool]] = {
    "worker-trial": fail_worker_trial_dispatch,
    "range-credentials": fail_rotation_dispatch,
}
INTERRUPT_CLEANUPS: Mapping[str, Callable[[ProvisionerLaunchIntent], bool]] = {
    "vpn-profile": enqueue_interrupted_vpn_cleanup,
    "worker-trial": enqueue_interrupted_worker_trial,
    "range-credentials": enqueue_interrupted_rotation,
}


def native_hook[HookT](table: Mapping[str, HookT], payload: Mapping[str, object]) -> HookT | None:
    """Return the payload resource's hook from ``table``, or None for a provider resource."""
    return table.get(str(payload.get("resource")))
