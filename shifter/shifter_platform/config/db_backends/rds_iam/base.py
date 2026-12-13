"""PostgreSQL backend that authenticates with an AWS RDS IAM token.

This wraps the stock ``django.db.backends.postgresql`` backend and, on every
new connection, mints a short-lived (15-minute) RDS IAM authentication token
and uses it as the database password. The running portal therefore holds no
long-lived database password: the credential is the IAM principal of the
instance role. ``shared.cloud.rds_iam_auth`` signs the token locally (no
network round-trip), so minting one per connection is cheap.

Everything except credential acquisition is inherited from the postgresql
backend. SSL is enforced by the connection ``OPTIONS`` (``sslmode``) configured
in ``config.settings``; RDS rejects IAM authentication over an unencrypted
connection, so a missing/looser ``sslmode`` fails at the database, not here.

The DB user (``DB_USER``) and host (``DB_HOST``) come from the connection
settings; the AWS region comes from ``DB_IAM_REGION`` or the standard
``AWS_REGION`` / ``AWS_DEFAULT_REGION`` environment variables.
"""

from __future__ import annotations

import os

from django.core.exceptions import ImproperlyConfigured
from django.db.backends.postgresql import base

from shared.cloud.rds_iam_auth import generate_iam_auth_token

__all__ = ["DatabaseWrapper", "generate_iam_auth_token"]


def _resolve_region() -> str:
    """Return the AWS region used to sign IAM tokens, failing loud if unset."""
    region = (
        os.environ.get("DB_IAM_REGION") or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
    ).strip()
    if not region:
        raise ImproperlyConfigured("RDS IAM authentication requires an AWS region; set DB_IAM_REGION or AWS_REGION.")
    return region


class DatabaseWrapper(base.DatabaseWrapper):
    """PostgreSQL wrapper that injects an RDS IAM token as the password."""

    def get_connection_params(self) -> dict[str, object]:
        params = super().get_connection_params()
        host = params.get("host")
        user = params.get("user")
        if not host or not user:
            raise ImproperlyConfigured("RDS IAM authentication requires DB_HOST and DB_USER to be set.")
        port = int(params.get("port") or 5432)
        params["password"] = generate_iam_auth_token(host, port, user, _resolve_region())
        return params
