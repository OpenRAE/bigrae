"""Runtime-safe RAES profile and operation sidecar constants.

The manifest builder imports the RAES SDL tooling; normal Django runtime paths
must not. Keep constants that model validators need here so sidecar persistence
can check Shifter's supported profile/version set without importing the builder.
"""

from __future__ import annotations

import importlib.metadata

SHIFTER_BACKEND_NAME = "shifter"
SHIFTER_BACKEND_PROFILE = "provisioning-only"

# Outbox event types the RAES-native provisioner emits for operational evidence
# (#1478). MUST match the provisioner-side literals in
# ``shifter/engine/provisioner/events.py``. The platform consumer persists the
# corresponding operation_status / runtime_snapshot sidecar records.
EVENT_TYPE_RAES_OPERATION = "range.raes.operation"
EVENT_TYPE_RAES_SNAPSHOT = "range.raes.snapshot"

#: Contract version stamped on the serialized RAES ProvisioningPlan transport that
#: crosses the platform -> provisioner boundary (ADR-032-R7). The producer
#: (``shared.raes.runtime_target.serialize_provisioning_plan``) stamps it; the
#: provisioner consumer validates it against its own supported set (kept in lockstep
#: by a parity test, since the provisioner ships without ``shared``). A new transport
#: envelope shape is a new ``-vN`` value.
RAES_PROVISIONING_PLAN_CONTRACT_VERSION = "raes-provisioning-plan-v2"


def provisioning_plan_producer() -> str:
    """Return the transport contract and RAES producer that new plans carry."""
    return f"{RAES_PROVISIONING_PLAN_CONTRACT_VERSION}/{importlib.metadata.version('raes')}"


SHIFTER_SUPPORTED_CONTRACT_VERSIONS = frozenset(
    {
        "backend-manifest-v2",
        "operation-receipt-v1",
        "operation-status-v1",
        "runtime-snapshot-v1",
    }
)

# A generic backend manifest cannot publish one constructive realization
# envelope for every independently authored scenario.  The runtime adds this
# contract only after the loaded scenario has configured a target-specific
# carrier (issue #1583).
SHIFTER_CONFIGURED_CONTRACT_VERSIONS = SHIFTER_SUPPORTED_CONTRACT_VERSIONS | {"realization-envelope-v1"}

SHIFTER_SUPPORTED_SIDECAR_REFERENCE_VERSIONS = frozenset({"execution-plan-ref-v1"})

SHIFTER_SUPPORTED_OPERATION_RECORD_VERSIONS = (
    SHIFTER_SUPPORTED_CONTRACT_VERSIONS | SHIFTER_SUPPORTED_SIDECAR_REFERENCE_VERSIONS
) - {"backend-manifest-v2"}

OPERATION_RECORD_KIND_TO_CONTRACT_VERSIONS = {
    "operation_receipt": frozenset({"operation-receipt-v1"}),
    "operation_status": frozenset({"operation-status-v1"}),
    "runtime_snapshot": frozenset({"runtime-snapshot-v1"}),
    "execution_plan_ref": frozenset({"execution-plan-ref-v1"}),
}
