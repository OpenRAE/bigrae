"""Compatibility re-export shim for :mod:`shared.contracts.guest_probe`."""

from shared.contracts.guest_probe import (
    GuestProbeError,
    GuestProbeRequest,
    run_guest_probe,
)

__all__ = [
    "GuestProbeError",
    "GuestProbeRequest",
    "run_guest_probe",
]
