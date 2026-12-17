"""Database access helpers for the Shifter Engine provisioner.

Owns the range/instance state writers and the range lookup helpers
that the rest of the provisioner needs to translate request IDs into
Range metadata. The psycopg connection factory lives in ``db/connection.py``.

The NGFW-specific read/write helpers (``get_user_ngfw_data``,
``get_ngfw_data_by_request_id``, and the range-attachment record helpers)
live in ``db/ngfw.py``. The RAES-native readers that once lived in
``provisioner_db_raes.py`` are gone entirely: those inputs now arrive through
the immutable operation-input projection (ADR-043 phase 5, #1837).
"""

from __future__ import annotations

import json
import logging
from typing import Any

import psycopg
from psycopg import sql
from shared.contracts.enums import ResourceStatus
from shared.contracts.persisted_envelope import unwrap_persisted_spec

from config import has_ngfw_attachment_state, resolve_ngfw_attachment_config
from db.appends import OperationRef, append_range_destroy_result, append_range_provision_result
from db.connection import get_db_connection
from db.state import (
    _build_instance_state,
    _build_provisioned_instance_payload,
    _build_subnet_state,
    _get_cloud_provider,
)
from utils.log_redact import safe_log_fingerprint

logger = logging.getLogger(__name__)


def _append_kwarg_assignment(assignments: list[Any], values: list[Any], key: str, value: str | int | None) -> None:
    """Append one SET-clause fragment for an UPDATE, handling NOW() specially."""
    if value == "NOW()":
        assignments.append(sql.SQL("{} = NOW()").format(sql.Identifier(key)))
        return
    assignments.append(sql.SQL("{} = %s").format(sql.Identifier(key)))
    values.append(value)


def update_range_status(
    range_id: int,
    status: str,
    **kwargs: str | int | None,
) -> None:
    """Update range status in database.

    Args:
        range_id: Primary key of the Range.
        status:   New status string.
        **kwargs: Additional column=value pairs for the UPDATE SET clause.
    """
    logger.debug("update_range_status: range_id=%s status=%s kwargs=%s", range_id, status, list(kwargs.keys()))
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            assignments = [
                sql.SQL("{} = %s").format(sql.Identifier("status")),
                sql.SQL("{} = NOW()").format(sql.Identifier("updated_at")),
            ]
            values: list[Any] = [status]

            for key, value in kwargs.items():
                if value is None:
                    continue
                _append_kwarg_assignment(assignments, values, key, value)

            values.append(range_id)
            query = sql.SQL("UPDATE mission_control_range SET {} WHERE id = %s").format(sql.SQL(", ").join(assignments))
            cur.execute(query, values)
        conn.commit()


def _write_subnet_states(
    cur: psycopg.Cursor[tuple[object, ...]],
    range_id: int,
    subnets: dict[str, dict[str, Any]],
    provider: str,
) -> None:
    """Mark each provisioned subnet ready and persist its provider state."""
    for subnet_name, subnet_data in subnets.items():
        subnet_uuid = subnet_data.get("uuid")
        if not subnet_uuid:
            logger.warning(
                "Subnet subnet_fp=%s missing UUID, skipping DB write",
                safe_log_fingerprint(subnet_name),
            )
            continue

        state = _build_subnet_state(subnet_data, provider=provider)

        cur.execute(
            """
            UPDATE engine_subnet
            SET state = %s, status = %s, destroyed_at = NULL
            WHERE uuid = %s AND range_id = %s
            """,
            (json.dumps(state), ResourceStatus.READY.value, subnet_uuid, range_id),
        )
        if cur.rowcount == 0:
            raise ValueError(f"No engine_subnet record found for uuid={subnet_uuid}, range_id={range_id}")
        logger.debug("Updated engine_subnet state: subnet_fp=%s", safe_log_fingerprint(subnet_uuid))


def _write_instance_states(
    cur: psycopg.Cursor[tuple[object, ...]],
    instances: list[dict[str, Any]],
    provider: str,
) -> list[dict[str, Any]]:
    """Mark each provisioned instance ready and return its closed payloads."""
    provisioned_instances: list[dict[str, Any]] = []
    for inst in instances:
        instance_uuid = inst.get("uuid")
        if not instance_uuid:
            logger.warning(
                "Instance (role_fp=%s) missing UUID, skipping DB write",
                safe_log_fingerprint(inst.get("role", "unknown")),
            )
            continue

        instance_state = _build_instance_state(inst, provider=provider)

        cur.execute(
            """
            UPDATE engine_instance
            SET status = %s, state = %s, destroyed_at = NULL
            WHERE uuid = %s
            """,
            (ResourceStatus.READY.value, json.dumps(instance_state), instance_uuid),
        )
        if cur.rowcount == 0:
            raise ValueError(f"No engine_instance record found for uuid={instance_uuid}")
        logger.debug("Updated engine_instance state: instance_fp=%s", safe_log_fingerprint(instance_uuid))

        provisioned_instances.append(_build_provisioned_instance_payload(inst, provider=provider))
    return provisioned_instances


def write_provisioned_state(
    range_id: int,
    subnets: dict[str, dict[str, Any]],
    instances: list[dict[str, Any]],
    ngfw_instance_id: int | None = None,
    *,
    operation: OperationRef | None = None,
) -> None:
    """Write provisioned infrastructure state directly to database.

    Args:
        range_id:        Primary key of the Range.
        subnets:         Mapping of subnet name → subnet data dict.
        instances:       List of instance data dicts.
        ngfw_instance_id: FK to the NGFW Instance, if any.
        operation:       ADR-043 operation identity for the shadow result append;
                         ``None`` (or a ref without an operation_id) skips it.
    """
    provider = _get_cloud_provider()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            _write_subnet_states(cur, range_id, subnets, provider)
            provisioned_instances = _write_instance_states(cur, instances, provider)

            cur.execute(
                """
                UPDATE mission_control_range
                SET provisioned_instances = %s,
                    ngfw_instance_id = %s,
                    destroyed_at = NULL,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (
                    json.dumps(provisioned_instances),
                    ngfw_instance_id,
                    range_id,
                ),
            )
            if cur.rowcount == 0:
                raise ValueError(f"No mission_control_range record found for id={range_id}")
            logger.debug(
                "Updated Range.provisioned_instances: range_id=%s count=%d",
                range_id,
                len(provisioned_instances),
            )

            append_range_provision_result(
                cur,
                operation,
                range_id=range_id,
                subnet_count=len(subnets),
                instance_count=len(provisioned_instances),
                ngfw_instance_id=ngfw_instance_id,
            )

        conn.commit()
    logger.info(
        "Wrote provisioned state to DB: range_id=%s subnets=%d instances=%d",
        range_id,
        len(subnets),
        len(instances),
    )


def mark_range_instances_destroyed(
    range_id: int,
    *,
    operation: OperationRef | None = None,
) -> tuple[int, int]:
    """Mark all engine_instance and engine_subnet records for a range as destroyed.

    ``operation`` is the ADR-043 operation identity for the shadow result append
    (Phase 2, #1834); ``None`` (or a ref without an operation_id) skips it.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE engine_instance
                SET status = %s, destroyed_at = NOW()
                WHERE uuid IN (
                    SELECT DISTINCT i.uuid
                    FROM engine_instance i
                    JOIN engine_request r ON i.request_id = r.id
                    JOIN mission_control_range rng ON rng.request_id = r.id
                    WHERE rng.id = %s
                )
                """,
                (ResourceStatus.DESTROYED.value, range_id),
            )
            instance_count = cur.rowcount
            logger.debug(
                "Marked %d engine_instance records as destroyed for range_id=%s",
                instance_count,
                range_id,
            )

            cur.execute(
                """
                UPDATE engine_subnet
                SET status = %s, destroyed_at = NOW()
                WHERE range_id = %s
                """,
                (ResourceStatus.DESTROYED.value, range_id),
            )
            subnet_count = cur.rowcount
            logger.debug(
                "Marked %d engine_subnet records as destroyed for range_id=%s",
                subnet_count,
                range_id,
            )

            cur.execute(
                """
                UPDATE mission_control_range
                SET vpn_access_binding = NULL, updated_at = NOW()
                WHERE id = %s
                """,
                (range_id,),
            )
            if cur.rowcount == 0:
                raise ValueError(f"No mission_control_range record found for id={range_id}")

            append_range_destroy_result(
                cur,
                operation,
                range_id=range_id,
                instance_count=instance_count,
                subnet_count=subnet_count,
            )

        conn.commit()
    logger.info(
        "Marked engine records as destroyed: range_id=%s instances=%d subnets=%d",
        range_id,
        instance_count,
        subnet_count,
    )
    return instance_count, subnet_count


def get_range_data_by_request_id(request_id: str) -> dict[str, Any]:
    """Read Range request data from Engine database."""
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                r.request_id,
                rng.id AS range_id,
                rng.user_id,
                rng.range_config,
                rng.subnet_index,
                rng.status,
                rng.range_backend,
                rng.instantiation_purpose,
                rng.egress_mode,
                rng.placement_zone
            FROM engine_request r
            JOIN mission_control_range rng ON rng.request_id = r.id
            WHERE r.request_id = %s
            """,
            (request_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError(f"Range request not found: {request_id}")

        range_config_raw = row[3] if row[3] else {}
        range_config = unwrap_persisted_spec(range_config_raw)
        user_id = row[2]
        ngfw_instance_id = None

        if range_config.get("ngfw", False):
            cur.execute(
                """
                SELECT ei.id, ei.state
                FROM engine_instance ei
                JOIN engine_request er ON ei.request_id = er.id
                WHERE er.user_id = %s
                  AND ei.role = 'ngfw'
                  AND ei.status IN (%s, %s, %s, %s)
                ORDER BY ei.created_at DESC
                LIMIT 1
                """,
                (
                    user_id,
                    ResourceStatus.READY.value,
                    ResourceStatus.PAUSED.value,
                    ResourceStatus.PAUSING.value,
                    ResourceStatus.RESUMING.value,
                ),
            )
            ngfw_row = cur.fetchone()
            if ngfw_row and has_ngfw_attachment_state(ngfw_row[1]):
                ngfw_instance_id = ngfw_row[0]

        return {
            "request_id": str(row[0]),
            "range_id": row[1],
            "user_id": user_id,
            "spec": range_config,
            "spec_envelope": range_config_raw,
            "subnet_index": row[4],
            "status": row[5],
            "ngfw_instance_id": ngfw_instance_id,
            # #1666 write-once ownership binding (NULL for legacy/non-GCP rows).
            # Destroy/reconcile route from these persisted facts, never the
            # deploy-wide GCP_RANGE_BACKEND selector.
            "range_backend": row[6],
            "instantiation_purpose": row[7],
            # Effective egress posture pinned at create (PLAT-238, ADR-017-R5).
            # Read from the range's own pinned column (like range_config/backend),
            # never re-resolved from workspace state or the deployment env once
            # pinned. NULL-safe default keeps legacy rows on the compatibility path.
            "egress_mode": row[8] or "status-quo",
            # #2029 realized multi-region placement zone (empty for single-zone
            # and every pre-#2029 row); read back on destroy so teardown targets
            # the exact zone apply selected.
            "placement_zone": row[9],
        }


def get_range_from_db(range_id: int) -> dict[str, Any]:
    """Load range configuration from database.

    Returns range data with the new schema where range_config contains
    the full RangeSpec (scenario_id, user_id, subnets with instances).
    Also resolves provider-neutral NGFW attachment details from the user's
    active NGFW if the scenario has ngfw: true.

    Args:
        range_id: Database ID of the range.

    Returns:
        Dict with keys: id, user_id, request_uuid, range_config, ngfw_enabled,
        ngfw_data_eni_id, ngfw_instance_id, and ngfw_attachment.

    Raises:
        ValueError: If range not found.
    """
    logger.debug("Loading range %d from database", range_id)

    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
                SELECT
                    r.id,
                    r.user_id,
                    r.uuid,
                    r.range_config
                FROM mission_control_range r
                WHERE r.id = %s
                """,
            (range_id,),
        )
        row = cur.fetchone()
        if not row:
            logger.error("Range %d not found in database", range_id)
            raise ValueError(f"Range {range_id} not found")

        user_id = row[1]
        range_config = unwrap_persisted_spec(row[3] or {})

        # Check if scenario requires NGFW (ngfw: true in range_config)
        ngfw_enabled = range_config.get("ngfw", False)

        # Look up provider-neutral NGFW attachment data from the user's NGFW.
        ngfw_data_eni_id = ""
        ngfw_instance_id = None
        ngfw_attachment: dict[str, Any] = {}
        if ngfw_enabled:
            cur.execute(
                """
                SELECT ei.state, ei.id
                FROM engine_instance ei
                JOIN engine_request er ON ei.request_id = er.id
                WHERE er.user_id = %s
                  AND ei.role = 'ngfw'
                  AND ei.status IN (%s, %s, %s, %s)
                ORDER BY ei.created_at DESC
                LIMIT 1
                """,
                (
                    user_id,
                    ResourceStatus.READY.value,
                    ResourceStatus.PAUSED.value,
                    ResourceStatus.PAUSING.value,
                    ResourceStatus.RESUMING.value,
                ),
            )
            ngfw_row = cur.fetchone()
            if ngfw_row:
                resolved_attachment = resolve_ngfw_attachment_config(ngfw_row[0] or {})
                if resolved_attachment.is_attachable:
                    ngfw_data_eni_id = resolved_attachment.data_attachment_id
                    ngfw_instance_id = ngfw_row[1]
                    ngfw_attachment = {
                        "cloud_provider": resolved_attachment.cloud_provider,
                        "management_ip": resolved_attachment.management_ip,
                        "ssh_key_secret_ref": resolved_attachment.ssh_key_secret_ref,
                        "dataplane_ip": resolved_attachment.dataplane_ip,
                        "route_next_hop_ip": resolved_attachment.route_next_hop_ip,
                        "data_attachment_id": resolved_attachment.data_attachment_id,
                        "attachment_mode": resolved_attachment.attachment_mode,
                        "provider_metadata": resolved_attachment.provider_metadata,
                    }
                    logger.debug(
                        "Found NGFW attachment mode=%s instance_id=%s for user %d",
                        resolved_attachment.attachment_mode,
                        ngfw_instance_id,
                        user_id,
                    )

        result = {
            "id": row[0],
            "user_id": user_id,
            "request_uuid": str(row[2]) if row[2] else "",
            "range_config": range_config,
            "ngfw_enabled": ngfw_enabled,
            "ngfw_data_eni_id": ngfw_data_eni_id,
            "ngfw_instance_id": ngfw_instance_id,
            "ngfw_attachment": ngfw_attachment,
        }

        logger.debug(
            "Loaded range range_fp=%s: ngfw_enabled=%s, ngfw_attachment=%s",
            safe_log_fingerprint(range_id),
            result["ngfw_enabled"],
            "present" if result["ngfw_attachment"] else "none",
        )

        return result
