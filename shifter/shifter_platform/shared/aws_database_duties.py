"""Compatibility re-export shim for :mod:`shared.contracts.aws_database_duties`."""

from shared.contracts.aws_database_duties import (
    AWS_APPLICATION_WORKLOADS,
    OPENFGA_LOGINS,
    ensure_iam_logins,
    ensure_password_login,
    master_connection_parameters,
    parse_iam_users,
    password_verifier,
    rds_ca_path,
)

__all__ = [
    "AWS_APPLICATION_WORKLOADS",
    "OPENFGA_LOGINS",
    "ensure_iam_logins",
    "ensure_password_login",
    "master_connection_parameters",
    "parse_iam_users",
    "password_verifier",
    "rds_ca_path",
]
