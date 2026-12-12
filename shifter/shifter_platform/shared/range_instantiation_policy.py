"""Compatibility re-export shim for :mod:`shared.contracts.range_instantiation_policy`."""

from shared.contracts.range_instantiation_policy import (
    POLICY_DENIAL_CODE,
    PREREQUISITE_DENIAL_CODE,
    RANGE_BACKENDS,
    UNSUPPORTED_CAPABILITY_CODE,
    BackendAdmission,
    GcpRangeBackendError,
    InstantiationPurpose,
    RangeBackendRegistration,
    assert_range_backend_egress_supported,
    backend_supports_warm_activation,
    evaluate_gcp_backend_admission,
    evaluate_range_backend_admission,
    normalize_gcp_range_backend,
    parse_instantiation_purpose,
)

__all__ = [
    "POLICY_DENIAL_CODE",
    "PREREQUISITE_DENIAL_CODE",
    "RANGE_BACKENDS",
    "UNSUPPORTED_CAPABILITY_CODE",
    "BackendAdmission",
    "GcpRangeBackendError",
    "InstantiationPurpose",
    "RangeBackendRegistration",
    "assert_range_backend_egress_supported",
    "backend_supports_warm_activation",
    "evaluate_gcp_backend_admission",
    "evaluate_range_backend_admission",
    "normalize_gcp_range_backend",
    "parse_instantiation_purpose",
]
