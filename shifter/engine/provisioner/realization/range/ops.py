"""Realize admitted RAES ranges and publish bounded native results (ADR-043).

Engine owns custody and authorization; cleanup reports exact provider absence.
The selected backend performs the provider effects; this module reports them.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from shared.contracts.operation_results import MAX_DIAGNOSTIC_CHARS, ResultStep
from shared.contracts.raes.completion_evidence import build_completion_evidence

from db import (
    OperationRef,
    RaesOperationRun,
    append_operation_step_result,
    get_activation_operation_input,
    get_raes_operation_input,
)
from realization.errors import RaesRealizationError
from realization.plan import parse_plan, snapshot_resources
from realization.range.backend import select_range_backend
from realization.range.contract import _classify_failure, verified_composition_addresses, vpn_access_fragment
from realization.range.members import realized_members as _realized_members
from runtime_plugin import cleanup_preparation

if TYPE_CHECKING:
    from realization.range.backend import ProvisionedRange, RangeBackend

logger = logging.getLogger(__name__)

#: The single closed failure code an RAES realization/teardown failure reports.
#: The bounded diagnostic rides the result payload; only this code reaches the
#: range's user-visible error text (ADR-043-R5).
_FAILURE_REASON_CODE = "cloud_operation_failed"

#: Reported when this generation's immutable input cannot be read or validated.
_INPUT_REASON_CODE = "dependency_unavailable"

_RESOURCE = "raes-range"


class RaesGenerationError(RuntimeError):
    """An RAES operation was invoked without its canonical operation generation."""


def _require_generation(request_id: str, operation_id: str | None, operation: str) -> tuple[OperationRef, str]:
    """Require the immutable input generation before any effect or result publication."""
    if not operation_id:
        raise RaesGenerationError(
            f"raes-range {operation} requires a canonical operation id; refusing to mutate cloud state without one"
        )
    return OperationRef(request_id=request_id, operation_id=operation_id), operation_id


def _report(ref: OperationRef, operation: str, step: ResultStep, payload: dict[str, Any]) -> None:
    """Append one closed result for this operation generation."""
    append_operation_step_result(ref, resource=_RESOURCE, operation=operation, step=step, result_payload=payload)


def _report_failure(
    ref: OperationRef, operation: str, diagnostic: str, reason_code: str = _FAILURE_REASON_CODE
) -> None:
    """Report terminal failure with a closed reason code and bounded diagnostic."""
    _report(
        ref,
        operation,
        ResultStep.RAES_TERMINAL_FAILED,
        {"reason_code": reason_code, "diagnostic": diagnostic[:MAX_DIAGNOSTIC_CHARS]},
    )


def _load_input(
    ref: OperationRef, operation_id: str, operation: str, request_id: str
) -> tuple[RaesOperationRun, RangeBackend]:
    """Validate input and select its backend, or report a bounded failure before effects.

    Engine fences the provisional ref.
    """
    try:
        run = get_raes_operation_input(operation_id, request_id=request_id, operation=operation)
        backend = select_range_backend(run.input)
        if operation == "provision":
            backend.admit_provision(run.input)
        return run, backend
    except Exception:
        _report_failure(ref, operation, "operation input could not be read or validated", _INPUT_REASON_CODE)
        raise


def run_raes_range_provision(request_id: str, *, operation_id: str | None = None) -> None:
    """Realize the serialized RAES plan for a generation through its selected backend.

    Reports ``running`` -> bounded runtime snapshot -> ``ready`` on the operation
    contract; the Engine applier turns those into range status, RAES sidecar
    evidence, audit, and the ADR-025 notification in one transaction.
    """
    operation = "provision"
    provisional_ref, generation = _require_generation(request_id, operation_id, operation)
    run, backend = _load_input(provisional_ref, generation, operation, request_id)
    # Correlate every result from the identity the input row proved, not from
    # the argv pair that was merely asserted.
    ref = OperationRef(request_id=run.request_id, operation_id=run.operation_id)

    logger.info("Starting RAES range provision for request_id=%s", request_id)
    _report(ref, operation, ResultStep.RAES_PROVISION_RUNNING, {"raes_status": "running"})
    preparation_ready = False
    try:
        from runtime_plugin.execution import load_prepared_plugin_run

        effective_run, plugin_plans = load_prepared_plugin_run(run)
        preparation_ready = True
        provisioned = backend.provision(run, effective_run, plugin_plans)
        resources, members, completion = _provision_evidence(run, provisioned)
    except Exception as exc:
        backend.compensate_failed_provision(run, prepared=preparation_ready)
        reason_code, diagnostic = _classify_failure(exc, "raes range provision")
        logger.error(
            "RAES range provision failed for request_id=%s exc_type=%s", request_id, type(exc).__name__, exc_info=False
        )
        _report_failure(ref, operation, diagnostic, reason_code)
        raise
    # The realized member/access projection rides the terminal result itself, so
    # the Engine validates it and transitions READY in one transaction against
    # this generation's own state (#1710, ADR-032-R10). So does the owner-free
    # OpenVPN realization, which the Engine binds to the range owner (#2030).
    _report_realized_provision(
        ref,
        request_id,
        resources,
        {
            "raes_status": "succeeded",
            "members": members,
            **provisioned.worker_observations,
            "completion": completion,
            **vpn_access_fragment(provisioned.result.get("vpn_access")),
        },
    )


def _provision_evidence(
    run: RaesOperationRun, provisioned: ProvisionedRange
) -> tuple[list[dict[str, str]], list[dict[str, object]], dict[str, Any]]:
    """Retain original plan identities and require provider-backed completion for cloud nodes."""
    result = provisioned.result
    cloud = provisioned.cloud_completion
    resources = snapshot_resources(
        parse_plan(run.input.plan, cloud_admitted=cloud is not None),
        verified_composition_addresses(result.get("composition_verified_addresses")),
    )
    members = _realized_members(result)
    completion = build_completion_evidence(
        run.input.plan,
        resources=resources,
        operating_systems=result.get("operating_systems"),
        compute_substrates=result.get("compute_substrates"),
        generation_id=run.operation_id,
        cloud_projects=cloud(result.get("instances")) if cloud is not None else None,
    )
    return resources, members, completion


def _report_realized_provision(
    ref: OperationRef, request_id: str, resources: list[dict[str, str]], ready: dict[str, Any]
) -> None:
    """Append the realized snapshot and terminal ready result for a provision generation."""
    operation = "provision"
    try:
        _report(ref, operation, ResultStep.RAES_PROVISION_SNAPSHOT, {"resources": resources})
        _report(ref, operation, ResultStep.RAES_TERMINAL_READY, ready)
    except Exception as exc:
        # A rejected result must terminate its generation. Retain allocations for
        # normal destroy, which also removes OpenVPN and registered cloud state.
        reason_code, diagnostic = _classify_failure(exc, "raes range provision result")
        logger.error(
            "RAES range provision result was rejected for request_id=%s exc_type=%s",
            request_id,
            type(exc).__name__,
            exc_info=False,
        )
        _report_failure(ref, operation, diagnostic, reason_code)
        raise


def run_raes_range_activate(request_id: str, *, operation_id: str | None = None) -> None:
    """Activate a warm claim only after old access is revoked and claimant access is verified.

    A failed generation terminates and retains its normal destroy authority.
    """
    operation = "activate"
    provisional_ref, generation = _require_generation(request_id, operation_id, operation)
    try:
        run = get_activation_operation_input(generation, request_id=request_id)
    except Exception:
        _report_failure(
            provisional_ref, operation, "operation input could not be read or validated", _INPUT_REASON_CODE
        )
        raise
    ref = OperationRef(request_id=run.request_id, operation_id=run.operation_id)

    logger.info("Starting RAES range activation for request_id=%s", request_id)
    _report(ref, operation, ResultStep.RAES_ACTIVATE_RUNNING, {"raes_status": "running"})
    try:
        operation_input = run.input.raes_input
        if operation_input.runtime_plugin is not None or operation_input.gcp_projects or operation_input.cloud_content:
            raise RaesRealizationError("Runtime plugin and cloud warm activation are not supported")
        result = select_range_backend(operation_input).activate(request_id, run)
        resources = result.completion["resources"]
    except Exception as exc:
        reason_code, diagnostic = _classify_failure(exc, "raes range activate")
        logger.error(
            "RAES range activation failed for request_id=%s exc_type=%s", request_id, type(exc).__name__, exc_info=False
        )
        _report_failure(ref, operation, diagnostic, reason_code)
        raise
    _report(ref, operation, ResultStep.RAES_ACTIVATE_SNAPSHOT, {"resources": resources})
    _report(
        ref,
        operation,
        ResultStep.RAES_TERMINAL_READY,
        {
            "raes_status": "succeeded",
            "members": result.members,
            "completion": result.completion,
            **vpn_access_fragment(result.vpn_access),
        },
    )


def run_raes_range_destroy(request_id: str, *, operation_id: str | None = None) -> None:
    """Tear down every resource owned by an RAES range for a generation."""
    operation = "destroy"
    provisional_ref, generation = _require_generation(request_id, operation_id, operation)
    run, backend = _load_input(provisional_ref, generation, operation, request_id)
    ref = OperationRef(request_id=run.request_id, operation_id=run.operation_id)

    logger.info("Starting RAES range destroy for request_id=%s", request_id)
    _report(ref, operation, ResultStep.RAES_DESTROY_RUNNING, {"raes_status": "running"})
    try:
        effective_run, no_effects = cleanup_preparation(run)
        cleanup_inventory = no_effects if no_effects is not None else backend.destroy(run, effective_run)
        _report(
            ref,
            operation,
            ResultStep.RAES_TERMINAL_DESTROYED,
            {"raes_status": "succeeded", "cleanup_inventory": cleanup_inventory},
        )
    except Exception as exc:
        reason_code, diagnostic = _classify_failure(exc, "raes range destroy")
        logger.error(
            "RAES range destroy failed for request_id=%s exc_type=%s", request_id, type(exc).__name__, exc_info=False
        )
        _report_failure(ref, operation, diagnostic, reason_code)
        raise
