"""Native ``range-credentials rotate``: rotate one ready range's access credentials.

The operation input carries the range's immutable RAES projection. The
provisioner rotates every per-range access credential over the pinned
management channel and appends a count-only receipt. Failures report an
authored reason only; guest and provider output never leaves this boundary.
"""

from __future__ import annotations

import logging

from shared.contracts.raes.operation_input import RaesOperationInputError, parse_raes_operation_input
from shared.contracts.range_credentials import RESOURCE, RangeCredentialRotationReceipt, parse_rotation_input

from db.operation_input import RaesOperationRun

logger = logging.getLogger(__name__)


class RangeCredentialRotationError(RuntimeError):
    """A refused or failed rotation; never carries guest or provider output."""


def _rotation_run(payload: dict[str, object], operation_id: str) -> RaesOperationRun:
    """Project the embedded RAES input onto the range it realized."""
    value = parse_rotation_input(payload)
    try:
        projection = parse_raes_operation_input(value.raes_input)
    except RaesOperationInputError:
        raise RangeCredentialRotationError("range credential rotation input is invalid") from None
    if projection.range_backend != "ec2":
        raise RangeCredentialRotationError("range credential rotation supports native EC2 ranges only")
    return RaesOperationRun(operation_id=operation_id, request_id=str(value.range_request_id), input=projection)


def run_range_credentials_operation(request_id: str, rotation_id: str, operation: str, operation_id: str) -> None:
    """Load the immutable input, rotate, and append the terminal result."""
    from db.appends import OperationRef, append_operation_step_result
    from db.operation_input import get_operation_input
    from realization.ec2.runtime import rotate_ec2_run

    validated = get_operation_input(
        operation_id=operation_id, request_id=request_id, resource=RESOURCE, operation=operation
    )
    value = parse_rotation_input(validated.payload)
    if str(value.rotation_id) != rotation_id or str(value.generation) != validated.request_id:
        raise RangeCredentialRotationError("range credential rotation identity unavailable")
    ref = OperationRef(validated.request_id, validated.operation_id)
    try:
        rotated = rotate_ec2_run(_rotation_run(validated.payload, validated.operation_id), validated.operation_id)
    except Exception as exc:  # noqa: BLE001
        # Guest boundary: a cause can carry credential material, so only an authored failure is reported.
        logger.error(
            "Range credential rotation failed rotation_id=%s exc_type=%s",
            rotation_id,
            type(exc).__name__,
            exc_info=False,
        )
        append_operation_step_result(
            ref,
            resource=RESOURCE,
            operation=operation,
            step="range_credentials_failed",
            result_payload={"reason_code": "cloud_operation_failed", "diagnostic": "Range credential rotation failed"},
        )
        raise RangeCredentialRotationError("range credential rotation failed") from None
    receipt = RangeCredentialRotationReceipt(rotation_id=value.rotation_id, rotated=rotated)
    append_operation_step_result(
        ref,
        resource=RESOURCE,
        operation=operation,
        step="range_credentials_rotated",
        result_payload=receipt.model_dump(mode="json"),
    )
