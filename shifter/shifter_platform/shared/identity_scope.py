"""Compatibility re-export shim for :mod:`shared.contracts.identity_scope`."""

from shared.contracts.identity_scope import (
    PrincipalRef,
    ResourceScope,
    ScopeContractError,
)

__all__ = [
    "PrincipalRef",
    "ResourceScope",
    "ScopeContractError",
]
