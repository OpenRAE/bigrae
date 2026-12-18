"""RDS IAM database authentication and CA pinning (ADR-004-R12, #140).

Checkov CKV_AWS_161 accepts a variable that evaluates to true, and CKV_AWS_211
passes when ``ca_cert_identifier`` is absent. These policies require the
literal value and an explicit CA identifier on every ``aws_db_instance``.
"""

from __future__ import annotations

from checkov.common.models.enums import CheckCategories
from shifter_terraform_source import ResourceSource, SourcePolicy, attribute

_MISSING = object()


class RdsIamAuthenticationLiteral(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_1",
            name="Ensure RDS IAM database authentication is the literal true",
            resources=("aws_db_instance",),
            category=CheckCategories.IAM,
        )

    def violations(self, source: ResourceSource) -> list[str]:
        value = attribute(source.body, "iam_database_authentication_enabled", _MISSING)
        if value is _MISSING:
            return ["missing iam_database_authentication_enabled = true"]
        if value is not True:
            return ["iam_database_authentication_enabled must be literal true"]
        return []


class RdsCaCertificateExplicit(SourcePolicy):
    def __init__(self) -> None:
        super().__init__(
            check_id="CKV_SHIFTER_2",
            name="Ensure RDS sets an explicit non-empty CA certificate identifier",
            resources=("aws_db_instance",),
            category=CheckCategories.ENCRYPTION,
        )

    def violations(self, source: ResourceSource) -> list[str]:
        value = attribute(source.body, "ca_cert_identifier", _MISSING)
        if value is _MISSING:
            return ["missing ca_cert_identifier"]
        if value in ("", None):
            return ["ca_cert_identifier must not be empty or null"]
        return []


iam_authentication = RdsIamAuthenticationLiteral()
ca_certificate = RdsCaCertificateExplicit()
