"""Hooks of the native provisioner resources (ADR-043).

A native resource owns its row generation, so it fences, authorizes, fails, and
cleans up its own operations. Each table maps a resource name to the dotted path
of its hook. The hooks load at call time, because their modules import the
launch-intent modules.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from django.utils.module_loading import import_string

INPUT_FENCES = {
    "range-project": "engine.services._gcp_project.operations.validate_project_operation",
    "vpn-profile": "engine.services._vpn.profile_operations.validate_vpn_operation",
    "worker-trial": "engine.services._worker.trials.validate_worker_trial_operation",
    "range-credentials": "engine.services._range_credentials.validate_rotation_operation",
}
AUTHORIZERS = {
    "range-project": "engine.services._gcp_project.operations.authorize_project_operation",
    "vpn-profile": "engine.services._vpn.profile_operations.authorize_vpn_operation",
    "worker-trial": "engine.services._worker.trials.authorize_worker_trial_operation",
    "range-credentials": "engine.services._range_credentials.authorize_rotation_operation",
}
DISPATCH_FAILURES = {
    "worker-trial": "engine.services._worker.trials.fail_worker_trial_dispatch",
    "range-credentials": "engine.services._range_credentials.fail_rotation_dispatch",
}
INTERRUPT_CLEANUPS = {
    "vpn-profile": "engine.services._vpn.profile_operations.enqueue_interrupted_vpn_cleanup",
    "worker-trial": "engine.services._worker.trials.enqueue_interrupted_worker_trial",
    "range-credentials": "engine.services._range_credentials.enqueue_interrupted_rotation",
}


def native_hook(table: Mapping[str, str], payload: Mapping[str, object]) -> Callable[..., Any] | None:
    """Return the payload resource's hook from ``table``, or None for a provider resource."""
    path = table.get(str(payload.get("resource")))
    return None if path is None else import_string(path)
