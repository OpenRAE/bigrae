"""Compatibility re-export shim for :mod:`shared.contracts.vpn_pki`."""

from shared.contracts.vpn_pki import (
    RevokedCertificate,
    VpnPkiInput,
    VpnPkiReceipt,
    parse_vpn_pki_input,
    parse_vpn_pki_receipt,
)

__all__ = [
    "RevokedCertificate",
    "VpnPkiInput",
    "VpnPkiReceipt",
    "parse_vpn_pki_input",
    "parse_vpn_pki_receipt",
]
