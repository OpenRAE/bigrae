"""Compatibility re-export shim for :mod:`shared.contracts.raes.participant_access`."""

from shared.contracts.raes.participant_access import (
    ACCESS_BINDING_VERSION,
    MAX_ACCESS_BINDINGS,
    SUPPORTED_ACCESS_CHANNELS,
    ParticipantAccessBinding,
    ParticipantAccessError,
    project_participant_access,
)

__all__ = [
    "ACCESS_BINDING_VERSION",
    "MAX_ACCESS_BINDINGS",
    "SUPPORTED_ACCESS_CHANNELS",
    "ParticipantAccessBinding",
    "ParticipantAccessError",
    "project_participant_access",
]
