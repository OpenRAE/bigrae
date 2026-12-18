"""Secret-safe local guest password setup for legacy-plan GCP ranges.

GCP guests already use SSH, so the password step reuses their existing
execution context. AWS ranges use the native ``ec2`` backend, so this path
refuses AWS. This module keeps ``instances.setup`` focused on role
orchestration.
"""

from __future__ import annotations

from typing import Any

from cloud import get_secrets_store
from cloud.exceptions import CloudProviderNotImplementedError
from db.state import _get_cloud_provider
from executors.factory import GuestExecutionContext
from orchestrators.setup import SetupError, SetupOrchestrator
from plans.set_local_password import SetLocalPasswordPlan


def _resolve_rdp_password_from_secret_ref(rdp_password_secret_arn: str | None) -> str | None:
    """Fetch an RDP password from the active provider's secret store."""
    if not rdp_password_secret_arn:
        return None
    return get_secrets_store().get_secret(rdp_password_secret_arn)


def _run_password_plan(
    orchestrator: SetupOrchestrator,
    execution: GuestExecutionContext,
    plan: SetLocalPasswordPlan,
    context: dict[str, Any],
    failure_prefix: str,
) -> None:
    """Run the local-password plan and translate orchestration failure."""
    result = orchestrator.orchestrate(
        execution.target,
        plan,
        context,
        document_name=execution.document_name,
    )
    if not result.success:
        raise SetupError(f"{failure_prefix}: {result.error}")


def set_local_password_or_raise(
    orchestrator: SetupOrchestrator,
    execution: GuestExecutionContext,
    instance_data: dict[str, Any],
    *,
    ssh_user: str,
    platform: str,
    failure_prefix: str,
    target_container: str | None = None,
) -> None:
    """Push the per-instance local password over the guest SSH execution.

    The password travels on stdin and never appears in the rendered script.
    """
    cloud_provider = _get_cloud_provider()
    if cloud_provider != "gcp":
        raise CloudProviderNotImplementedError(cloud_provider)
    instance_id = execution.target
    secret_ref = instance_data.get("gcp_bootstrap_rdp_password_secret_ref") or instance_data.get(
        "rdp_password_secret_arn"
    )
    if not secret_ref:
        raise SetupError(
            f"{failure_prefix}: instance {instance_id} has no RDP secret reference in its provisioned state"
        )

    password = _resolve_rdp_password_from_secret_ref(str(secret_ref))
    if not password:
        raise SetupError(f"{failure_prefix}: per-instance RDP password fetch returned empty for {instance_id}")
    plan = SetLocalPasswordPlan(platform=platform, target_container=target_container)
    context = plan.get_context({"rdp_username": ssh_user, "rdp_password": password})
    _run_password_plan(orchestrator, execution, plan, context, failure_prefix)
