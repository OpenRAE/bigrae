"""RDS IAM authentication token signing.

``generate_db_auth_token`` is a local SigV4 signing operation with no network
round-trip, so a caller can mint one fresh token for each connection. The
tokens are never cached or logged.
"""

from __future__ import annotations

import threading

import boto3
from botocore.client import BaseClient

# boto3 clients are thread-safe and cache instance-role credentials (which the
# SDK refreshes automatically), so one client per region is reused across
# connections rather than constructed per connect.
_clients: dict[str, BaseClient] = {}
_clients_lock = threading.Lock()


def _rds_client(region: str) -> BaseClient:
    """Return a cached boto3 RDS client for ``region`` (created once per region)."""
    client = _clients.get(region)
    if client is None:
        with _clients_lock:
            client = _clients.get(region)
            if client is None:
                client = boto3.client("rds", region_name=region)
                _clients[region] = client
    return client


def generate_iam_auth_token(host: str, port: int, user: str, region: str) -> str:
    """Return a fresh RDS IAM auth token for ``user`` on ``host``."""
    return _rds_client(region).generate_db_auth_token(DBHostname=host, Port=port, DBUsername=user, Region=region)
