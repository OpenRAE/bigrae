"""Deterministic CloudNativePG Cluster, ScheduledBackup, and Secret manifest rendering."""

from __future__ import annotations

import base64

from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_database_duties import build_pg_hba_rules
from onprem_database_tls import (
    BACKUP_CREDENTIALS_SECRET_NAME,
    CA_BUNDLE_SECRET_NAME,
    DATABASE_CLUSTER_NAME,
    DATABASE_NAMESPACE,
    REPLICATION_TLS_SECRET_NAME,
    SERVER_TLS_SECRET_NAME,
)
from onprem_storage_manifests import BLOCK_STORAGE_CLASS
from onprem_types import JsonObject


def _b64(text: str) -> str:
    """Base64-encode UTF-8 Secret payload data."""
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def build_database_secret_manifests(
    *,
    ca_pem: str,
    server_cert_pem: str,
    server_key_pem: str,
    client_cert_pem: str,
    client_key_pem: str,
    backup_access_key: str,
    backup_secret_key: str,
) -> list[JsonObject]:
    """Build the four named Secrets consumed by CloudNativePG in bigrae-database."""
    return [
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "kubernetes.io/tls",
            "metadata": {"name": SERVER_TLS_SECRET_NAME, "namespace": DATABASE_NAMESPACE},
            "data": {"tls.crt": _b64(server_cert_pem), "tls.key": _b64(server_key_pem)},
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "kubernetes.io/tls",
            "metadata": {"name": REPLICATION_TLS_SECRET_NAME, "namespace": DATABASE_NAMESPACE},
            "data": {"tls.crt": _b64(client_cert_pem), "tls.key": _b64(client_key_pem)},
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "Opaque",
            "metadata": {"name": CA_BUNDLE_SECRET_NAME, "namespace": DATABASE_NAMESPACE},
            "data": {"ca.crt": _b64(ca_pem)},
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "type": "Opaque",
            "metadata": {"name": BACKUP_CREDENTIALS_SECRET_NAME, "namespace": DATABASE_NAMESPACE},
            "data": {
                "ACCESS_KEY_ID": _b64(backup_access_key),
                "SECRET_ACCESS_KEY": _b64(backup_secret_key),
            },
        },
    ]


def build_cnpg_cluster_manifest(
    settings: OnpremSettings,
    *,
    postgres_image: str,
    rgw_endpoint_url: str,
) -> JsonObject:
    """Render the hardened three-instance CloudNativePG Cluster manifest without inline secrets."""
    db = settings.database
    if db is None or settings.storage is None:
        raise DeploymentInputError("database and storage settings are required to render the CNPG Cluster")
    if "@sha256:" not in postgres_image:
        raise DeploymentInputError("CloudNativePG PostgreSQL image must be pinned by sha256 digest")
    if not rgw_endpoint_url.startswith("https://"):
        raise DeploymentInputError("CloudNativePG backup endpointURL must use HTTPS")

    return {
        "apiVersion": "postgresql.cnpg.io/v1",
        "kind": "Cluster",
        "metadata": {
            "name": DATABASE_CLUSTER_NAME,
            "namespace": DATABASE_NAMESPACE,
            "labels": {"bigrae.io/component": "database"},
        },
        "spec": {
            "instances": db.instances,
            "imageName": postgres_image,
            "enableSuperuserAccess": False,
            "primaryUpdateStrategy": "supervised",
            "primaryUpdateMethod": "switchover",
            "enablePDB": True,
            "certificates": {
                "serverTLSSecret": SERVER_TLS_SECRET_NAME,
                "serverCASecret": CA_BUNDLE_SECRET_NAME,
                "replicationTLSSecret": REPLICATION_TLS_SECRET_NAME,
                "clientCASecret": CA_BUNDLE_SECRET_NAME,
            },
            "storage": {
                "storageClass": BLOCK_STORAGE_CLASS,
                "size": f"{db.storage_size_gib}Gi",
            },
            "walStorage": {
                "storageClass": BLOCK_STORAGE_CLASS,
                "size": f"{db.wal_size_gib}Gi",
            },
            "affinity": {
                "enablePodAntiAffinity": True,
                "topologyKey": "kubernetes.io/hostname",
                "podAntiAffinityType": "required",
            },
            "postgresql": {
                "parameters": {
                    "max_connections": str(db.max_connections),
                    "ssl_min_protocol_version": "TLSv1.3",
                    "password_encryption": "scram-sha-256",  # nosec B105  # NOSONAR
                    "log_connections": "on",
                    "log_disconnections": "on",
                },
                "pg_hba": build_pg_hba_rules(db),
                "synchronous": {
                    "method": "any",
                    "number": db.synchronous_min,
                },
            },
            "backup": {
                "retentionPolicy": f"{db.backup_retention_days}d",
                "barmanObjectStore": {
                    "destinationPath": f"s3://{db.backup_bucket}/{db.backup_prefix}",
                    "endpointURL": rgw_endpoint_url,
                    "endpointCA": {"name": CA_BUNDLE_SECRET_NAME, "key": "ca.crt"},
                    "s3Credentials": {
                        "accessKeyId": {"name": BACKUP_CREDENTIALS_SECRET_NAME, "key": "ACCESS_KEY_ID"},
                        "secretAccessKey": {"name": BACKUP_CREDENTIALS_SECRET_NAME, "key": "SECRET_ACCESS_KEY"},
                    },
                    "wal": {"compression": "gzip"},
                    "data": {"compression": "gzip"},
                },
            },
            "bootstrap": {
                "initdb": {
                    "database": db.application_database,
                    "encoding": "UTF8",
                    "dataChecksums": True,
                }
            },
        },
    }


def build_scheduled_backup_manifest(settings: OnpremSettings, *, schedule: str = "0 0 2 * * *") -> JsonObject:
    """Render the daily CloudNativePG ScheduledBackup referencing the hardened Cluster."""
    if settings.database is None:
        raise DeploymentInputError("database settings are required to render ScheduledBackup")
    return {
        "apiVersion": "postgresql.cnpg.io/v1",
        "kind": "ScheduledBackup",
        "metadata": {
            "name": f"{DATABASE_CLUSTER_NAME}-daily",
            "namespace": DATABASE_NAMESPACE,
        },
        "spec": {
            "schedule": schedule,
            "backupOwnerReference": "cluster",
            "cluster": {"name": DATABASE_CLUSTER_NAME},
            "immediate": True,
        },
    }
