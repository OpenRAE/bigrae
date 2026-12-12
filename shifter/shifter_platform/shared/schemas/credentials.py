"""Compatibility re-export shim for :mod:`shared.contracts.schemas.credentials`."""

from shared.contracts.schemas.credentials import (
    CredentialContext,
    CredentialContextBase,
    CredentialRef,
    CredentialSpecBase,
    DeploymentProfileContext,
    DeploymentProfileSpec,
    SCMCredentialContext,
    SCMCredentialSpec,
)

__all__ = [
    "CredentialContext",
    "CredentialContextBase",
    "CredentialRef",
    "CredentialSpecBase",
    "DeploymentProfileContext",
    "DeploymentProfileSpec",
    "SCMCredentialContext",
    "SCMCredentialSpec",
]
