"""Rotate the provisioner-held credentials of one native EC2 RAES range.

``range-credentials rotate`` replaces every per-range access credential that
Secrets Manager holds for the range:

- the management SSH key of each guest (``host-ssh``);
- each enabled local account password or key (``account-password``,
  ``account-key``);
- each domain account password, the domain authority password, and the DSRM
  password of each domain (``domain-account``, ``domain-authority``,
  ``domain-dsrm``).

Each credential follows one order: stage the new value as ``AWSPENDING``,
apply it on the guest over the pinned management channel, then make it
``AWSCURRENT``. A retry of the same operation reuses the staged value. The
management key keeps the current key authorized until the new key is proven
and current, so the channel is never lost. Guest SSH host keys are not access
credentials and do not rotate: the provisioner and participants pin them.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from uuid import UUID, uuid5

from botocore.client import BaseClient

from executors.base import CommandExecutor
from executors.factory import GuestExecutionContext, build_guest_execution_context
from orchestrators.setup import SetupOrchestrator
from plans.base import SetupPlan
from plans.management_key import SetManagementKeysPlan
from plans.raes.active_directory import RaesDomainAccountPlan, RaesDomainControllerVerificationPlan, RaesDomainDsrmPlan
from realization.ec2.cleanup import Ec2CleanupScope
from realization.ec2.guest_secrets import Ec2GuestSecrets, new_password
from realization.ec2.image import Ec2ImageProfile
from realization.guest.account_credentials import RaesAccountCredentialOps, install_instance_account_credentials
from realization.guest.targets import _accounts_by_node
from realization.plan import RESERVED_MANAGEMENT_LOGIN, RaesPlan, RaesPlanAccount, RaesPlanDomain, RaesPlanNode
from utils.crypto import derive_ssh_public_key, generate_ssh_keypair

logger = logging.getLogger(__name__)

_READY_SECONDS = 300


class Ec2RotationError(RuntimeError):
    """Value-free failure at the range credential rotation boundary."""


@dataclass(frozen=True)
class Ec2RotationOptions:
    """Cloud clients and injectable guest boundaries for one rotation."""

    ec2: BaseClient
    secrets: Ec2GuestSecrets
    execution_builder: Callable[..., GuestExecutionContext] = build_guest_execution_context
    orchestrator_factory: Callable[[CommandExecutor], SetupOrchestrator] = SetupOrchestrator
    credential_installer: Callable[..., dict[str, str]] = install_instance_account_credentials


@dataclass
class _Rotation:
    """Shared state of one rotation pass."""

    scope: Ec2CleanupScope
    plan: RaesPlan
    operation_id: UUID
    options: Ec2RotationOptions
    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    rotated: int = 0

    def token(self, arn: str) -> str:
        """Bind one staged version to this operation and secret."""
        return str(uuid5(self.operation_id, arn))


def _instance_keys(node: RaesPlanNode) -> list[str]:
    """Return the instance keys of every count index of one plan node."""
    return [f"{node.address}#{index}" for index in range(node.count)]


def _guest_rows(scope: Ec2CleanupScope, ec2: BaseClient) -> dict[str, dict[str, Any]]:
    """Return the running guests of this exact range generation by opaque subject."""
    tags = {
        "shifter:environment": scope.environment,
        "shifter:request_id": str(scope.request_id),
        "shifter:range_id": str(scope.range_id),
        "shifter:generation": str(scope.generation),
    }
    filters = [{"Name": f"tag:{key}", "Values": [value]} for key, value in tags.items()]
    filters.append({"Name": "instance-state-name", "Values": ["running"]})
    response = ec2.describe_instances(Filters=filters)
    if response.get("NextToken"):
        raise Ec2RotationError("EC2 guest observation exceeded its bound")
    rows: dict[str, dict[str, Any]] = {}
    for reservation in response.get("Reservations", []):
        for row in reservation.get("Instances", []):
            subject = {item["Key"]: item["Value"] for item in row.get("Tags", [])}.get("shifter:subject", "")
            if not subject or subject in rows:
                raise Ec2RotationError("EC2 guest ownership is ambiguous")
            rows[subject] = row
    return rows


def management_outputs(
    plan: RaesPlan,
    scope: Ec2CleanupScope,
    options: Ec2RotationOptions,
    profile_for: Callable[[RaesPlanNode], Ec2ImageProfile],
) -> dict[str, dict[str, Any]]:
    """Rebuild the management projection of each guest from cloud and secret state."""
    rows = _guest_rows(scope, options.ec2)
    outputs: dict[str, dict[str, Any]] = {}
    for node in plan.nodes:
        profile = profile_for(node)
        os_family = node.os_family or "linux"
        username = profile.management_ssh_username or (
            "Administrator" if os_family == "windows" else RESERVED_MANAGEMENT_LOGIN
        )
        for key in _instance_keys(node):
            row = rows.get(hashlib.sha256(key.encode()).hexdigest())
            if row is None or not row.get("PrivateIpAddress"):
                raise Ec2RotationError("EC2 guest is not running")
            ref, _public = options.secrets.host_ssh(scope.range_id, key, create=False)
            _private, host_public = options.secrets.host_identity(scope.range_id, key, create=False)
            outputs[key] = {
                "uuid": key,
                "name": node.name,
                "os": os_family,
                "asset_type": "ec2_vm",
                "instance_id": row["InstanceId"],
                "private_ip": row["PrivateIpAddress"],
                "host_ssh_username": username,
                "host_ssh_port": profile.management_ssh_port,
                "host_ssh_key_secret_ref": ref,
                "host_public_key": host_public,
            }
    accounts = {account.address: account for account in plan.accounts}
    for domain in plan.domains:
        # A promoted controller accepts management only as its domain authority.
        authority = accounts[domain.authority_account_address]
        for controller in domain.controller_addresses:
            outputs[f"{controller}#0"]["host_ssh_username"] = authority.username
    return outputs


def _run(rotation: _Rotation, execution: GuestExecutionContext, plan: SetupPlan) -> None:
    """Run one plan and refuse any failed step."""
    result = rotation.options.orchestrator_factory(execution.executor).orchestrate(
        execution.target, plan, plan.get_context({}), execution.document_name
    )
    verification = getattr(result, "verification_result", None)
    if not result.success or (plan.verify_step is not None and (verification is None or not verification.success)):
        raise Ec2RotationError("credential rotation plan failed")


def _open(rotation: _Rotation, output: dict[str, Any], *, private_key: str | None = None) -> GuestExecutionContext:
    """Open the pinned management channel, optionally with an explicit key."""
    kwargs: dict[str, Any] = {"os_type": output["os"], "role": "raes-node"}
    if private_key is not None:

        def read_explicit_key(_ref: object) -> str:
            """Return the explicit management key for every secret reference."""
            return private_key

        kwargs["secret_reader"] = read_explicit_key
    execution = rotation.options.execution_builder(output, **kwargs)
    try:
        if execution.wait_for_ready(_READY_SECONDS) is False:
            raise Ec2RotationError("EC2 management channel is unavailable")
    except Exception:
        execution.close()
        raise
    return execution


def _rotate_management_key(rotation: _Rotation, output: dict[str, Any]) -> None:
    """Authorize the new key beside the current one, prove it, promote it, then retire the old key."""
    secrets = rotation.options.secrets
    arn = output["host_ssh_key_secret_ref"]
    token = rotation.token(arn)
    current_private = secrets.current(arn)
    current_public = derive_ssh_public_key(current_private)
    pending_private = secrets.stage(arn, token, lambda: generate_ssh_keypair()[0])
    pending_public = derive_ssh_public_key(pending_private)
    platform = output["os"]
    if current_public != pending_public:
        execution = _open(rotation, output, private_key=current_private)
        try:
            _run(
                rotation,
                execution,
                SetManagementKeysPlan(platform=platform, public_keys=(current_public, pending_public)),
            )
        finally:
            execution.close()
    proven = _open(rotation, output, private_key=pending_private)
    try:
        secrets.promote(arn, token)
        _run(rotation, proven, SetManagementKeysPlan(platform=platform, public_keys=(pending_public,)))
    finally:
        proven.close()
    rotation.rotated += 1


def _staged_account_ops(rotation: _Rotation, staged: list[tuple[str, str]]) -> RaesAccountCredentialOps:
    """Feed the account installer each account's staged value instead of its current one."""
    secrets, range_id = rotation.options.secrets, rotation.scope.range_id

    def password(_range_id: int, instance_key: str, username: str, strength: str) -> tuple[str, str]:
        """Stage a new account password and return its secret and value."""
        arn = secrets.existing(range_id, "account-password", (instance_key, username))
        value = secrets.stage(arn, rotation.token(arn), lambda: new_password(strength))
        staged.append((arn, rotation.token(arn)))
        return arn, value

    def public_key(_range_id: int, instance_key: str, username: str) -> tuple[str, str]:
        """Stage a new account key pair and return its secret and public key."""
        arn = secrets.existing(range_id, "account-key", (instance_key, username))
        value = secrets.stage(arn, rotation.token(arn), lambda: generate_ssh_keypair()[0])
        staged.append((arn, rotation.token(arn)))
        return arn, derive_ssh_public_key(value)

    def refuse(*_args: object) -> None:
        """Refuse account deletion, which rotation never does."""
        raise Ec2RotationError("credential rotation never deletes an account")

    return RaesAccountCredentialOps(
        password,
        public_key,
        refuse,
        execution_builder=rotation.options.execution_builder,
        orchestrator_factory=rotation.options.orchestrator_factory,
    )


def _rotate_accounts(rotation: _Rotation, node: RaesPlanNode, key: str, accounts: tuple[RaesPlanAccount, ...]) -> None:
    """Install and promote one account at a time, so a failure strands at most one value."""
    for account in accounts:
        staged: list[tuple[str, str]] = []
        rotation.options.credential_installer(
            range_id=rotation.scope.range_id,
            instance_key=key,
            platform=node.os_family,
            instance_output=dict(rotation.outputs[key]),
            accounts=(account,),
            secret_ops=_staged_account_ops(rotation, staged),
        )
        for arn, token in staged:
            rotation.options.secrets.promote(arn, token)
            rotation.rotated += 1


def _rotate_domain_value(
    rotation: _Rotation, execution: GuestExecutionContext, arn: str, strength: str, plan: Callable[[str], SetupPlan]
) -> None:
    """Stage, apply on the controller, and promote one directory password."""
    secrets = rotation.options.secrets
    token = rotation.token(arn)
    value = secrets.stage(arn, token, lambda: new_password(strength))
    _run(rotation, execution, plan(value))
    secrets.promote(arn, token)
    rotation.rotated += 1


def _domain_account_plan(dns_name: str, account: RaesPlanAccount, password: str) -> SetupPlan:
    """Build the reconcile plan of one domain account with its new password."""
    return RaesDomainAccountPlan(dns_name=dns_name, username=account.username, password=password, spn=account.spn)


def _rotate_domain(rotation: _Rotation, domain: RaesPlanDomain) -> None:
    """Rotate each domain account, the authority, and DSRM on the controller."""
    secrets, range_id = rotation.options.secrets, rotation.scope.range_id
    accounts = {account.address: account for account in rotation.plan.accounts}
    authority = accounts[domain.authority_account_address]
    execution = _open(rotation, rotation.outputs[f"{domain.controller_addresses[0]}#0"])
    try:
        for account in (item for item in rotation.plan.accounts if item.domain_ref == domain.domain_id):
            _rotate_domain_value(
                rotation,
                execution,
                secrets.existing(range_id, "domain-account", (domain.domain_id, account.address)),
                account.password_strength,
                partial(_domain_account_plan, domain.dns_name, account),
            )
        _rotate_domain_value(
            rotation,
            execution,
            secrets.existing(range_id, "domain-authority", (domain.domain_id,)),
            authority.password_strength,
            lambda value: RaesDomainControllerVerificationPlan(
                dns_name=domain.dns_name,
                netbios_name=domain.netbios_name,
                authority_username=authority.username,
                authority_password=value,
            ),
        )
        _rotate_domain_value(
            rotation,
            execution,
            secrets.existing(range_id, "domain-dsrm", (domain.domain_id,)),
            "strong",
            lambda value: RaesDomainDsrmPlan(dns_name=domain.dns_name, dsrm_password=value),
        )
    finally:
        execution.close()


def rotate_ec2_range_credentials(
    plan: RaesPlan,
    scope: Ec2CleanupScope,
    operation_id: str,
    options: Ec2RotationOptions,
    profile_for: Callable[[RaesPlanNode], Ec2ImageProfile],
) -> int:
    """Rotate every per-range access credential and return how many rotated."""
    rotation = _Rotation(scope=scope, plan=plan, operation_id=UUID(operation_id), options=options)
    rotation.outputs = management_outputs(plan, scope, options, profile_for)
    for key, output in rotation.outputs.items():
        _rotate_management_key(rotation, output)
        logger.info("Rotated management key range_id=%s instance_key=%s", scope.range_id, key)
    accounts = _accounts_by_node(plan)
    for node in plan.nodes:
        enabled = tuple(account for account in accounts[node.address] if not account.disabled)
        if enabled:
            for key in _instance_keys(node):
                _rotate_accounts(rotation, node, key, enabled)
    for domain in plan.domains:
        _rotate_domain(rotation, domain)
    return rotation.rotated
