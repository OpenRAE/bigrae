"""Database connection acquisition for the Shifter Engine provisioner.

Owns the psycopg connection factory. It sits below the range state writers in
``db.core`` and the result appends in ``db.appends``, so both use one
connection factory without an import cycle.
"""

from __future__ import annotations

import logging
import os
import re

import psycopg
from shared.contracts.aws_database_duties import rds_ca_path

from cloud import get_db_auth
from cloud.provider import resolve_cloud_provider, runtime_allows_dev_defaults

logger = logging.getLogger(__name__)


def _connect_cloud_sql_proxy(
    db_host: str | None,
    db_port: int,
    db_user: str | None,
    db_name: str | None,
    db_password: str | None,
) -> psycopg.Connection:
    """Use only the attached native connector and its normalized IAM login."""
    if (
        resolve_cloud_provider() != "gcp"
        or db_host != "127.0.0.1"
        or not db_name
        or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]\.iam", db_user or "")
        or db_password
        or os.environ.get("DB_IAM_AUTH", "false").lower() == "true"
    ):
        raise RuntimeError("DB_AUTH_MODE cloud-sql-proxy requires GCP, loopback and its normalized IAM login")
    # This loopback connector owns native IAM authentication; the driver supplies no password.
    connector_password: str = ""
    return psycopg.connect(
        host=db_host,
        port=db_port,
        dbname=db_name,
        user=db_user,
        password=connector_password,
        sslmode="disable",
        connect_timeout=10,
    )


def _rds_tls_options() -> dict[str, str]:
    """Return verify-full TLS options with the deployment-supplied RDS CA bundle.

    The renderer publishes the region's public RDS CA bundle as base64 runtime
    configuration. Encryption without certificate and host-name checks does not
    prove the server identity, so a missing or malformed bundle refuses (#2313).
    """
    if os.environ.get("DB_SSLMODE", "").strip() != "verify-full":
        raise RuntimeError("RDS connections require verify-full TLS and the RDS CA bundle")
    try:
        return {"sslmode": "verify-full", "sslrootcert": rds_ca_path()}
    except ValueError as invalid:
        raise RuntimeError(str(invalid)) from None


def _password_tls_options(db_host: str) -> dict[str, str]:
    """Apply authenticated transport before sending a database password."""
    provider = resolve_cloud_provider()
    if db_host in {"127.0.0.1", "::1", "localhost"} and runtime_allows_dev_defaults():
        return {"sslmode": "disable"}
    if provider == "aws":
        return _rds_tls_options()
    raise RuntimeError("GCP password connections require DB_AUTH_MODE cloud-sql-proxy and its IAM login")


def get_db_connection() -> psycopg.Connection:
    """Get database connection.

    Explicit GCP native mode connects through the attached local IAM proxy.
    Otherwise, a configured password requires authenticated transport and the existing
    password-free AWS path uses RDS IAM authentication.
    """
    db_host = os.environ.get("DB_HOST")
    db_port = int(os.environ.get("DB_PORT", 5432))
    db_user = os.environ.get("DB_USER")
    db_name = os.environ.get("DB_NAME")
    db_password = os.environ.get("DB_PASSWORD")
    mode = os.environ.get("DB_AUTH_MODE", "password").strip().lower()
    if mode not in {"password", "cloud-sql-proxy"}:
        raise RuntimeError("Unsupported DB_AUTH_MODE")
    if mode == "cloud-sql-proxy":
        return _connect_cloud_sql_proxy(db_host, db_port, db_user, db_name, db_password)

    if db_password:
        if not all([db_host, db_user, db_name]):
            missing = [
                k
                for k, v in [
                    ("DB_HOST", db_host),
                    ("DB_USER", db_user),
                    ("DB_NAME", db_name),
                ]
                if not v
            ]
            raise RuntimeError(f"Missing env vars: {', '.join(missing)}")

        logger.debug("get_db_connection: password auth to %s:%s/%s", db_host, db_port, db_name)
        # Validated above.
        assert db_host is not None
        tls = _password_tls_options(db_host)
        return psycopg.connect(
            host=db_host,
            port=db_port,
            dbname=db_name,
            user=db_user,
            password=db_password,
            sslmode=tls["sslmode"],
            sslrootcert=tls.get("sslrootcert"),
        )

    cloud_region = os.environ.get("CLOUD_REGION") or os.environ.get("AWS_REGION")
    if not all([db_host, db_user, db_name, cloud_region]):
        missing = [
            k
            for k, v in [
                ("DB_HOST", db_host),
                ("DB_USER", db_user),
                ("DB_NAME", db_name),
                ("CLOUD_REGION", cloud_region),
            ]
            if not v
        ]
        raise RuntimeError(f"Missing env vars: {', '.join(missing)}")

    logger.debug("get_db_connection: cloud IAM auth to %s:%s/%s", db_host, db_port, db_name)
    # validated above
    assert db_host is not None
    # validated above
    assert db_user is not None
    # AWS RDS verifies the server identity with the published RDS CA bundle.
    tls = _rds_tls_options() if resolve_cloud_provider() == "aws" else {"sslmode": "require"}
    auth = get_db_auth()
    token = auth.generate_auth_token(
        hostname=db_host,
        port=db_port,
        username=db_user,
    )
    return psycopg.connect(
        host=db_host,
        port=db_port,
        dbname=db_name,
        user=db_user,
        password=token,
        sslmode=tls["sslmode"],
        sslrootcert=tls.get("sslrootcert"),
    )
