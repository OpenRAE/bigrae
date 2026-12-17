"""Compatibility re-export shim for :mod:`shared.contracts.range_cells`."""

from shared.contracts.range_cells import (
    BACKEND,
    CAPABILITY,
    CONTRACT_KEY,
    CONTRACT_VERSION,
    PROVIDER,
    RangeCellContractError,
    build_gcp_vm_range_cell_request,
    build_gcp_vm_range_cell_result,
    build_scenario_artifact,
    is_gcp_vm_range_cell_request,
    validate_gcp_vm_range_cell_request,
    validate_gcp_vm_range_cell_result,
    validate_scenario_artifact,
)

__all__ = [
    "BACKEND",
    "CAPABILITY",
    "CONTRACT_KEY",
    "CONTRACT_VERSION",
    "PROVIDER",
    "RangeCellContractError",
    "build_gcp_vm_range_cell_request",
    "build_gcp_vm_range_cell_result",
    "build_scenario_artifact",
    "is_gcp_vm_range_cell_request",
    "validate_gcp_vm_range_cell_request",
    "validate_gcp_vm_range_cell_result",
    "validate_scenario_artifact",
]
