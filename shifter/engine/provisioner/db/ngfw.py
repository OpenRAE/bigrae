"""NGFW-specific database access helpers for the Shifter Engine provisioner.

Owns the NGFW range-attachment read/write helpers.
"""

from __future__ import annotations

import json
from typing import Any

from shared.contracts.enums import ResourceStatus
from shared.contracts.persisted_envelope import unwrap_persisted_spec

from config import resolve_ngfw_attachment_config
from config._crypto import decrypt_provisioning_spec
from db.connection import get_db_connection
from db.state import _get_cloud_provider


def get_user_ngfw_data(user_id: int) -> dict[str, Any] | None:
    """Get NGFW data for a user (if they have one provisioned)."""
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                r.request_id,
                i.state,
                i.status
            FROM engine_instance i
            JOIN engine_request r ON i.request_id = r.id
            WHERE r.user_id = %s
              AND i.role = 'ngfw'
              AND i.status IN (%s, %s, %s, %s)
            ORDER BY i.created_at DESC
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
        row = cur.fetchone()
        if not row:
            return None

        request_id = str(row[0])
        state = row[1] if row[1] else {}
        status = row[2]
        attachment = resolve_ngfw_attachment_config(state)

        return {
            "ngfw_request_id": request_id,
            "cloud_provider": attachment.cloud_provider,
            "ec2_instance_id": state.get("ec2_instance_id"),
            "management_ip": attachment.management_ip,
            "ssh_key_secret_arn": attachment.ssh_key_secret_ref,
            "ssh_key_secret_ref": attachment.ssh_key_secret_ref,
            "dataplane_ip": attachment.dataplane_ip,
            "route_next_hop_ip": attachment.route_next_hop_ip,
            "data_eni_id": attachment.data_attachment_id,
            "data_attachment_id": attachment.data_attachment_id,
            "attachment_mode": attachment.attachment_mode,
            "provider_metadata": attachment.provider_metadata,
            "attached_ranges": state.get("attached_ranges", []),
            "status": status,
        }


def _build_ngfw_range_attachment_record(
    *,
    range_id: int,
    request_id: str,
    subnets: list[dict[str, Any]],
    ngfw_data: dict[str, Any],
) -> dict[str, Any]:
    """Build the persisted attachment record for a range bound to an NGFW."""
    return {
        "range_id": range_id,
        "request_id": request_id,
        "cloud_provider": _get_cloud_provider(),
        "attachment_mode": ngfw_data.get("attachment_mode", ""),
        "route_next_hop_ip": ngfw_data.get("route_next_hop_ip", ""),
        "data_attachment_id": ngfw_data.get("data_attachment_id", ""),
        "subnets": [
            {
                "name": subnet.get("name", ""),
                "cidr": subnet.get("cidr", ""),
                "connected_to": list(subnet.get("connected_to", [])),
                "provider_metadata": subnet.get("provider_metadata", {}),
            }
            for subnet in subnets
        ],
    }


def update_ngfw_attachment_state(request_id: str, attached_ranges: list[dict[str, Any]]) -> None:
    """Merge the range-attachment list into the NGFW Instance state.

    Attachment bookkeeping is not a lifecycle transition: it records which ranges
    currently use a shared NGFW. It therefore stays a direct write (it carries no
    operation generation) but is now scoped to ``engine_instance.state`` only.
    The previous path routed through ``update_instance_state`` and re-wrote the
    NGFW's *current* status onto both the Instance and its App -- a no-op status
    write whose only real effect was to require an ``engine_app`` UPDATE grant.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.id, i.state
                FROM engine_request r
                JOIN engine_instance i ON i.request_id = r.id
                WHERE r.request_id = %s
                  AND i.role = 'ngfw'
                """,
                (request_id,),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError(f"NGFW instance not found for request: {request_id}")
            instance_id = row[0]
            state = row[1] if row[1] else {}
            state["attached_ranges"] = attached_ranges
            cur.execute(
                """
                UPDATE engine_instance
                SET state = %s, updated_at = NOW()
                WHERE id = %s
                """,
                (json.dumps(state), instance_id),
            )
        conn.commit()


def _record_ngfw_range_attachment(
    *,
    ngfw_request_id: str,
    attachment_record: dict[str, Any],
) -> None:
    """Merge the current range attachment into the NGFW instance state."""
    ngfw_data = get_ngfw_data_by_request_id(ngfw_request_id)
    current_state = ngfw_data.get("state") or {}
    current_attachments = list(current_state.get("attached_ranges") or [])
    current_attachments = [
        attachment
        for attachment in current_attachments
        if attachment.get("range_id") != attachment_record.get("range_id")
    ]
    current_attachments.append(attachment_record)
    update_ngfw_attachment_state(ngfw_request_id, current_attachments)


def _remove_ngfw_range_attachment(
    *,
    ngfw_request_id: str,
    range_id: int,
) -> None:
    """Remove a range attachment from the NGFW instance state."""
    ngfw_data = get_ngfw_data_by_request_id(ngfw_request_id)
    current_state = ngfw_data.get("state") or {}
    current_attachments = list(current_state.get("attached_ranges") or [])
    remaining_attachments = [attachment for attachment in current_attachments if attachment.get("range_id") != range_id]
    update_ngfw_attachment_state(ngfw_request_id, remaining_attachments)


def get_ngfw_data_by_request_id(request_id: str) -> dict[str, Any]:
    """Read NGFW request and instance data from Engine database."""
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                r.request_id,
                i.uuid AS instance_id,
                a.uuid AS app_id,
                i.spec,
                a.spec AS app_spec,
                i.state,
                i.status
            FROM engine_request r
            JOIN engine_instance i ON i.request_id = r.id
            LEFT JOIN engine_app a ON a.instance_id = i.id
            WHERE r.request_id = %s
              AND i.role = 'ngfw'
            """,
            (request_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError(f"NGFW request not found: {request_id}")
        return {
            "request_id": str(row[0]),
            "instance_id": str(row[1]),
            "app_id": str(row[2]) if row[2] else None,
            "spec": decrypt_provisioning_spec(unwrap_persisted_spec(row[3] if row[3] else {})),
            "app_spec": decrypt_provisioning_spec(unwrap_persisted_spec(row[4] if row[4] else {})),
            "state": row[5] if row[5] else {},
            "status": row[6],
        }
