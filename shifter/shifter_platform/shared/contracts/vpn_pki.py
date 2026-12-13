"""Public VPN PKI fields transported through the existing operation envelope."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

if TYPE_CHECKING:
    from datetime import datetime
    from typing import Any
    from uuid import UUID


def _within_x509_serial_limit(value: str) -> str:
    """Require a serial below the native X.509 certificate limit of 2**159."""
    if value and int(value) >= 2**159:
        raise ValueError("Invalid certificate serial")
    return value


#: A positive decimal certificate serial within the native X.509 limit.
CertificateSerial = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,48}$"), AfterValidator(_within_x509_serial_limit)]
#: A certificate serial, or the empty string before one is issued.
OptionalCertificateSerial = Annotated[
    str, Field(pattern=r"^(?:[1-9][0-9]{0,48})?$"), AfterValidator(_within_x509_serial_limit)
]


class RevokedCertificate(BaseModel):
    """Public serial and revocation time included in the signed CRL input."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    serial: CertificateSerial
    revoked_at: datetime

    @field_validator("revoked_at")
    @classmethod
    def aware_revocation_time(cls, value: datetime) -> datetime:
        """Require a timezone-aware revocation timestamp."""
        if value.utcoffset() is None:
            raise ValueError("Invalid PKI time")
        return value


class VpnPkiInput(BaseModel):
    """Closed immutable native PKI input with original storage and issuer bindings."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    profile_id: UUID
    generation: UUID
    expires_at: datetime
    crl_issued_at: datetime
    crl_revision: int = Field(strict=True, ge=1, lt=2**63)
    revocations: list[RevokedCertificate] = Field(max_length=4096)
    issuer_fingerprint: str = Field(pattern=r"^(?:[0-9a-f]{64})?$")
    certificate_serial: OptionalCertificateSerial
    secret_ref: str = Field(max_length=512)
    storage_project_id: str = Field(default="", pattern=r"^[a-z0-9-]{0,128}$")
    storage_environment: str = Field(default="", pattern=r"^[a-z0-9-]{0,64}$")
    issuer_secret_ref: str = Field(default="", max_length=512)

    @field_validator("expires_at", "crl_issued_at")
    @classmethod
    def aware_time(cls, value: datetime) -> datetime:
        """Require timezone-aware expiration and CRL issuance timestamps."""
        if value.utcoffset() is None:
            raise ValueError("Invalid PKI time")
        return value


class VpnPkiReceipt(BaseModel):
    """Public certificate and signed revocation evidence without private key material."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    profile_id: UUID
    issuer_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    issuer_certificate: str = Field(max_length=16384)
    certificate_serial: OptionalCertificateSerial
    certificate_fingerprint: str = Field(pattern=r"^(?:[0-9a-f]{64})?$")
    secret_ref: str = Field(max_length=512)
    crl_revision: int = Field(strict=True, ge=1, lt=2**63)
    crl: str = Field(max_length=262144)

    @field_validator("issuer_certificate", "crl")
    @classmethod
    def public_pem(cls, value: str) -> str:
        """Reject private key headers inside public certificate or CRL fields."""
        if "PRIVATE KEY" in value:
            raise ValueError("Invalid public PKI receipt")
        return value


def parse_vpn_pki_input(value: object) -> VpnPkiInput:
    """Validate native PKI input and map foreign parser details to an opaque failure."""
    try:
        return VpnPkiInput.model_validate(value)
    except Exception:  # noqa: BLE001  # parser errors echo secret references; one opaque failure
        raise ValueError("VPN operation input unavailable") from None


def parse_vpn_pki_receipt(value: object) -> dict[str, Any]:
    """Return the validated public PKI receipt as JSON-compatible fields."""
    try:
        return VpnPkiReceipt.model_validate(value).model_dump(mode="json")
    except Exception:  # noqa: BLE001  # parser errors echo secret references; one opaque failure
        raise ValueError("VPN operation receipt unavailable") from None
