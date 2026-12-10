"""Scope moves authorize both persisted parents and fence all range projections."""

from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cms.exceptions import CMSError, RangeScopeAdminError
from shared.authorization import AuthorizationDecision, DecisionKind, port
from tests.cms.services.test_principal_range_authority import principal_range
from workspaces.models import WorkspaceMembership

__all__ = ["principal_range"]
pytestmark = [pytest.mark.django_db]


@pytest.fixture
def transferable_range(principal_range, monkeypatch):
    from management.models import ProviderBinding, ServiceCredentialAdmission
    from management.services import resolve_service_credential
    from workspaces.services import (
        add_account_member,
        create_account,
        create_account_organization,
        create_account_workspace,
    )

    fixture = principal_range
    admission = ServiceCredentialAdmission.objects.select_related("binding").get(
        uuid=fixture.credential.credential_uuid
    )
    binding = ProviderBinding.objects.create(
        principal=admission.binding.principal, issuer=admission.binding.issuer, subject=str(uuid4())
    )
    admission = ServiceCredentialAdmission.objects.create(
        binding=binding,
        audience=admission.audience,
        scopes=[
            *admission.scopes,
            "authorization:account.manage_range_scope",
            "authorization:workspace.manage_range_scope",
        ],
    )
    fixture.credential = resolve_service_credential(
        issuer=binding.issuer, subject=binding.subject, audience=admission.audience
    )
    account = create_account(kind="team", name="Synthetic destination")
    organization = create_account_organization(account.uuid, "Synthetic organization")
    workspace = create_account_workspace(account.uuid, organization.uuid, "Synthetic workspace")
    add_account_member(account.uuid, fixture.owner)
    WorkspaceMembership.objects.create(workspace_id=workspace.id, principal_uuid=fixture.owner.uuid, role="")
    fixture.destination = SimpleNamespace(account=account, organization=organization, workspace=workspace)
    fixture.seen.clear()

    def check(request):
        fixture.seen.append(request)
        return AuthorizationDecision(DecisionKind.ALLOWED, "policy_allowed")

    confirmed_moves = set()

    def publish(move):
        confirmed_moves.add(move.receipt_uuid)

    monkeypatch.setattr(
        port,
        "_provider_factory",
        lambda: SimpleNamespace(
            check=check,
            write_range_parent_move=publish,
            range_parent_move_confirmed=lambda move: move.receipt_uuid in confirmed_moves,
        ),
    )
    return fixture


def test_service_administrator_moves_all_projections_after_both_parent_decisions(transferable_range):
    from cms.services import policy_list_range_scope_bindings, policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from shared.models import AuditLog

    fixture = transferable_range
    result = policy_rebind_range_workspace(
        fixture.credential,
        configured_authorization_provider(),
        request_id=fixture.request.request_id,
        target_workspace_uuid=fixture.destination.workspace.uuid,
        audit=RequestAudit(),
    )
    assert result.changed
    fixture.instance.refresh_from_db()
    fixture.request.refresh_from_db()
    fixture.realized.refresh_from_db()
    for row in (fixture.instance, fixture.request, fixture.realized, fixture.realized.request):
        assert row.account_id == fixture.destination.account.id
        assert row.organization_id == fixture.destination.organization.id
        assert row.workspace_id == fixture.destination.workspace.id
        assert row.owner_principal_uuid == fixture.owner.uuid
    assert {request.scope.account_uuid for request in fixture.seen} == {
        fixture.account.uuid,
        fixture.destination.account.uuid,
    }
    assert AuditLog.objects.filter(actor_principal_uuid=fixture.credential.principal.uuid, action="update").exists()
    assert list(
        policy_list_range_scope_bindings(
            fixture.credential, configured_authorization_provider(), workspace_uuid=fixture.destination.workspace.uuid
        )
    ) == [fixture.instance]


def test_native_scope_move_rejects_mismatched_engine_request_scope(transferable_range):
    from cms.services import policy_rebind_range_workspace
    from shared.authorization import configured_authorization_provider

    fixture = transferable_range
    fixture.realized.request.account_id = fixture.destination.account.id
    fixture.realized.request.save(update_fields=["account_id"])
    with pytest.raises(RangeScopeAdminError) as caught:
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
        )
    assert caught.value.kind is RangeScopeAdminError.Kind.CONFLICT
    fixture.realized.refresh_from_db()
    assert fixture.realized.account_id == fixture.account.id


def test_historical_scope_receipt_backfills_publication_and_engine_request(transferable_range):
    from django.apps import apps
    from django.db import connection

    from cms.services import policy_rebind_range_workspace
    from engine.models import RangeParentPublication
    from shared.authorization import configured_authorization_provider

    fixture = transferable_range
    destination = fixture.destination
    result = policy_rebind_range_workspace(
        fixture.credential,
        configured_authorization_provider(),
        request_id=fixture.request.request_id,
        target_workspace_uuid=destination.workspace.uuid,
    )
    assert result.changed
    RangeParentPublication.objects.all().delete()
    request = fixture.realized.request
    request.account_id, request.organization_id, request.workspace_id = fixture.account.id, None, None
    request.save(update_fields=["account_id", "organization_id", "workspace_id"])
    migration = import_module("engine.migrations.0129_range_parent_publication")
    migration.backfill_range_parent_moves(apps, SimpleNamespace(connection=connection))
    migration.backfill_range_parent_moves(apps, SimpleNamespace(connection=connection))

    publication = RangeParentPublication.objects.get()
    assert publication.previous_parent_type == "account"
    assert publication.previous_parent_uuid == fixture.account.uuid
    assert publication.receipt.authority_parent_uuid == destination.workspace.uuid
    assert publication.confirmed_at is None
    request.refresh_from_db()
    assert (request.account_id, request.organization_id, request.workspace_id) == (
        destination.account.id,
        destination.organization.id,
        destination.workspace.id,
    )


def test_listing_uses_custody_and_nullable_owner_for_native_ranges(transferable_range):
    from cms.api.policy_range_scope import RangeScopeBindingSerializer
    from cms.services import principal_range_scope_move_candidates

    fixture = transferable_range
    request_id = fixture.request.request_id
    assert principal_range_scope_move_candidates([request_id]) == {request_id}
    fixture.realized.status = "provisioning"
    fixture.realized.save(update_fields=["status"])
    candidates = principal_range_scope_move_candidates([request_id])
    assert not candidates
    binding = RangeScopeBindingSerializer(fixture.instance, context={"principal_move_candidates": candidates}).data
    assert binding["owner_id"] is None
    assert binding["is_reassignable"] is False


@pytest.mark.parametrize("mismatch", [None, "scope_kind", "account_id", "organization_id", "workspace_id", "unbound"])
def test_mounted_listing_checks_engine_request_ancestry(transferable_range, monkeypatch, mismatch):
    from django.test import override_settings
    from rest_framework.test import APIClient

    fixture = transferable_range
    destination = fixture.destination
    rows = (fixture.instance, fixture.request, fixture.realized, fixture.realized.request)
    for row in rows:
        row.scope_kind = "account"
        row.account_id = destination.account.id
        row.organization_id = destination.organization.id
        row.workspace_id = destination.workspace.id
        row.save(update_fields=["scope_kind", "account_id", "organization_id", "workspace_id"])
    intent = fixture.realized.request
    if mismatch == "unbound":
        intent.scope_kind, intent.account_id, intent.organization_id, intent.workspace_id = "", None, None, None
        intent.save(update_fields=["scope_kind", "account_id", "organization_id", "workspace_id"])
    elif mismatch is not None:
        setattr(intent, mismatch, "" if mismatch == "scope_kind" else None)
        intent.save(update_fields=[mismatch])

    def authenticate(_self, incoming):
        incoming.credential_context = fixture.credential
        return None, fixture.credential

    monkeypatch.setattr("shared.api_tokens.authentication.ApiTokenAuthentication.authenticate", authenticate)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer admitted-service")
    with override_settings(ROOT_URLCONF="config.account_admin_urls"):
        response = client.get(f"/api/v1/cms/workspaces/{destination.workspace.uuid}/range-scoping/")
    assert response.status_code == 200
    assert response.data["count"] == 1
    assert response.data["results"][0]["is_reassignable"] is (mismatch in {None, "unbound"})


def test_destination_denial_cannot_partially_move_source_range(transferable_range, monkeypatch):
    from cms.services import policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider

    fixture = transferable_range

    def check(request):
        return AuthorizationDecision(
            DecisionKind.ALLOWED if request.scope.account_uuid == fixture.account.uuid else DecisionKind.DENIED,
            "synthetic_policy",
        )

    monkeypatch.setattr(port, "_provider_factory", lambda: SimpleNamespace(check=check))
    with pytest.raises(CMSError):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
            audit=RequestAudit(),
        )
    fixture.instance.refresh_from_db()
    fixture.realized.refresh_from_db()
    assert fixture.instance.account_id == fixture.realized.account_id == fixture.account.id
    assert fixture.instance.workspace_id is None


@pytest.mark.parametrize("existing", [True, False])
def test_range_move_hides_an_unavailable_source(transferable_range, existing):
    from cms.services import policy_rebind_range_workspace

    fixture = transferable_range
    deny = SimpleNamespace(check=lambda _: AuthorizationDecision(DecisionKind.DENIED, "synthetic_policy"))
    with pytest.raises(RangeScopeAdminError) as caught:
        policy_rebind_range_workspace(
            fixture.credential,
            deny,
            request_id=fixture.request.request_id if existing else uuid4(),
            target_workspace_uuid=fixture.destination.workspace.uuid,
        )
    assert caught.value.kind is RangeScopeAdminError.Kind.NOT_FOUND


def test_scope_move_checks_the_locked_owner_after_an_intervening_transfer(transferable_range, monkeypatch):
    from cms.services import _scoped_range_scope, policy_rebind_range_workspace
    from management.services import create_service_principal
    from shared.authorization import configured_authorization_provider
    from workspaces.services import add_account_member

    fixture = transferable_range
    replacement = create_service_principal("Synthetic replacement owner")
    add_account_member(fixture.account.uuid, replacement)
    add_account_member(fixture.destination.account.uuid, replacement)
    prepare = _scoped_range_scope.prepare_range_scope_move

    def prepare_after_transfer(*args, **kwargs):
        for projection in (fixture.instance, fixture.request, fixture.realized, fixture.realized.request):
            type(projection).objects.filter(pk=projection.pk).update(owner_principal_uuid=replacement.uuid)
        return prepare(*args, **kwargs)

    monkeypatch.setattr(_scoped_range_scope, "prepare_range_scope_move", prepare_after_transfer)
    with pytest.raises(RangeScopeAdminError):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
        )
    fixture.instance.refresh_from_db()
    fixture.realized.refresh_from_db()
    assert fixture.instance.account_id == fixture.realized.account_id == fixture.account.id


def test_scope_move_cannot_bypass_destination_concurrent_range_quota(transferable_range):
    from cms.services import policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from workspaces.models import WorkspaceQuotaDecision, WorkspaceQuotaPolicy

    fixture = transferable_range
    WorkspaceQuotaPolicy.objects.create(
        workspace_id=fixture.destination.workspace.id, resource="concurrent_ranges", limit=0, mode="enforcing"
    )
    with pytest.raises(CMSError):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
            audit=RequestAudit(),
        )
    fixture.instance.refresh_from_db()
    assert fixture.instance.account_id == fixture.account.id
    assert WorkspaceQuotaDecision.objects.get().actor_principal_uuid == fixture.credential.principal.uuid


@pytest.mark.django_db(transaction=True)
@pytest.mark.postgres
def test_concurrent_launch_quota_admission_and_scope_move_use_account_before_workspace(transferable_range):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import close_old_connections, connection, connections, transaction

    from cms.services import policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from workspaces.models import WorkspaceQuotaReservation
    from workspaces.services import (
        WorkspaceQuotaAuditContext,
        hierarchy_target_scope,
        reserve_workspace_concurrent_range,
        resolve_range_scope_binding,
    )

    fixture = transferable_range
    target = hierarchy_target_scope("workspace", fixture.destination.workspace.uuid)
    launch_has_account, move_needs_account, launch_can_reserve = Event(), Event(), Event()
    launch_id = uuid4()

    def launch_admission():
        close_old_connections()
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '4s'")
                resolve_range_scope_binding(target, member=fixture.owner, for_update=True)
                launch_has_account.set()
                assert launch_can_reserve.wait(8)
                reserve_workspace_concurrent_range(
                    fixture.destination.workspace.id,
                    launch_id,
                    WorkspaceQuotaAuditContext(
                        actor_type="service", actor_id=None, actor_principal_uuid=fixture.owner.uuid
                    ),
                )
        finally:
            connections.close_all()

    def transfer():
        close_old_connections()

        def observe_account(execute, sql, params, many, context):
            if '"workspaces_account"' in sql and "FOR UPDATE" in sql:
                move_needs_account.set()
            return execute(sql, params, many, context)

        try:
            with connection.execute_wrapper(observe_account):
                return policy_rebind_range_workspace(
                    fixture.credential,
                    configured_authorization_provider(),
                    request_id=fixture.request.request_id,
                    target_workspace_uuid=fixture.destination.workspace.uuid,
                    audit=RequestAudit(),
                )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        launched = pool.submit(launch_admission)
        try:
            assert launch_has_account.wait(8)
            moved = pool.submit(transfer)
            assert move_needs_account.wait(8)
        finally:
            launch_can_reserve.set()
        launched.result(timeout=10)
        assert moved.result(timeout=10).changed
    assert (
        WorkspaceQuotaReservation.objects.filter(
            workspace_id=fixture.destination.workspace.id,
            released_at__isnull=True,
            correlation_key__in=[str(launch_id), str(fixture.request.request_id)],
        ).count()
        == 2
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.postgres
def test_moving_back_to_a_previous_workspace_rechecks_quota(transferable_range):
    from cms.services import policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from workspaces.models import WorkspaceQuotaPolicy
    from workspaces.services import create_account_workspace

    fixture = transferable_range
    second = create_account_workspace(
        fixture.destination.account.uuid, fixture.destination.organization.uuid, "Synthetic second workspace"
    )
    WorkspaceMembership.objects.create(workspace_id=second.id, principal_uuid=fixture.owner.uuid, role="")
    audit = RequestAudit()
    for workspace in (fixture.destination.workspace, second):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=workspace.uuid,
            audit=audit,
        )
    WorkspaceQuotaPolicy.objects.create(
        workspace_id=fixture.destination.workspace.id, resource="concurrent_ranges", limit=0, mode="enforcing"
    )
    with pytest.raises(CMSError):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
            audit=audit,
        )
    fixture.instance.refresh_from_db()
    assert fixture.instance.workspace_id == second.id


def test_scope_move_audit_failure_rolls_back_all_projections(transferable_range, monkeypatch):
    from cms.services import policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider

    fixture = transferable_range

    def unavailable(*args, **kwargs):
        raise RuntimeError("Synthetic audit outage")

    monkeypatch.setattr("cms.services._scoped_range_scope.audit_log", unavailable)
    with pytest.raises(CMSError):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
            audit=RequestAudit(),
        )
    fixture.instance.refresh_from_db()
    fixture.request.refresh_from_db()
    fixture.realized.refresh_from_db()
    assert all(row.account_id == fixture.account.id for row in (fixture.instance, fixture.request, fixture.realized))


def test_scope_move_cannot_strand_an_owner_outside_destination(transferable_range):
    from cms.services import policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from workspaces.models import AccountMembership

    fixture = transferable_range
    AccountMembership.objects.filter(
        account_id=fixture.destination.account.id, principal_uuid=fixture.owner.uuid
    ).delete()
    with pytest.raises(CMSError):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
            audit=RequestAudit(),
        )
    fixture.instance.refresh_from_db()
    assert fixture.instance.account_id == fixture.account.id


@pytest.mark.parametrize("membership", ["workspace", "engine_duplicate"])
def test_scope_move_requires_workspace_membership_and_one_engine_projection(transferable_range, membership):
    from cms.services import policy_rebind_range_workspace
    from engine.models import Range
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider

    fixture = transferable_range
    if membership == "workspace":
        # Account membership alone is not destination workspace membership.
        WorkspaceMembership.objects.filter(
            workspace_id=fixture.destination.workspace.id, principal_uuid=fixture.owner.uuid
        ).delete()
    else:
        # An older duplicate behind the newest, matching projection.
        duplicate = Range.objects.get(pk=fixture.realized.pk)
        duplicate.pk = None
        duplicate.uuid = uuid4()
        duplicate.cms_range_uuid = None
        duplicate.save()
        Range.objects.filter(pk=duplicate.pk).update(created_at=fixture.realized.created_at - timedelta(days=1))
    with pytest.raises(CMSError):
        policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=fixture.destination.workspace.uuid,
            audit=RequestAudit(),
        )
    fixture.instance.refresh_from_db()
    fixture.realized.refresh_from_db()
    assert fixture.instance.workspace_id is None and fixture.realized.workspace_id is None
    assert fixture.instance.account_id == fixture.realized.account_id == fixture.account.id


def test_native_scope_admission_independently_requires_destination_owner_membership(transferable_range):
    from engine.services import prepare_range_scope_move
    from workspaces.models import AccountMembership
    from workspaces.services import hierarchy_target_scope

    fixture = transferable_range
    AccountMembership.objects.filter(
        account_id=fixture.destination.account.id, principal_uuid=fixture.owner.uuid
    ).delete()
    target = hierarchy_target_scope("workspace", fixture.destination.workspace.uuid)
    with pytest.raises(ValueError):
        prepare_range_scope_move(fixture.credential, fixture.request.request_id, target)


def test_service_administrator_reassigns_business_owner_without_fabricating_user(transferable_range):
    from cms.services import reassign_range_owner
    from management.services import create_service_principal
    from workspaces.services import add_account_member

    fixture = transferable_range
    new_owner = create_service_principal("Synthetic replacement owner")
    add_account_member(fixture.account.uuid, new_owner)
    reassign_range_owner(fixture.instance.pk, new_owner, credential=fixture.credential)
    fixture.instance.refresh_from_db()
    fixture.request.refresh_from_db()
    fixture.realized.refresh_from_db()
    fixture.realized.request.refresh_from_db()
    for row in (fixture.instance, fixture.request, fixture.realized, fixture.realized.request):
        assert row.owner_principal_uuid == new_owner.uuid
    assert fixture.instance.user_id is None
    assert fixture.realized.user_id is None
    assert fixture.instance.account_id == fixture.account.id


@pytest.mark.parametrize("operation", ["owner", "scope"])
@pytest.mark.parametrize("revoked", ["credential", "principal"])
def test_prepared_native_move_rejects_revoked_initiator(transferable_range, operation, revoked):
    from engine.models import RangeAuthorityChange
    from engine.services import (
        commit_range_owner_move,
        commit_range_scope_move,
        prepare_range_owner_move,
        prepare_range_scope_move,
    )
    from management.models import Principal, ServiceCredentialAdmission
    from management.services import create_service_principal
    from shared.models import AuditLog
    from workspaces.services import add_account_member, hierarchy_target_scope

    fixture = transferable_range
    if operation == "owner":
        owner = create_service_principal("Synthetic revoked move destination")
        add_account_member(fixture.account.uuid, owner)
        prepared = prepare_range_owner_move(fixture.credential, fixture.request.request_id, owner)
        commit = commit_range_owner_move
    else:
        target = hierarchy_target_scope("workspace", fixture.destination.workspace.uuid)
        prepared = prepare_range_scope_move(fixture.credential, fixture.request.request_id, target)
        commit = commit_range_scope_move
    before_audit = AuditLog.objects.count()
    if revoked == "credential":
        ServiceCredentialAdmission.objects.filter(uuid=fixture.credential.credential_uuid).update(is_active=False)
    else:
        Principal.objects.filter(uuid=fixture.credential.principal.uuid).update(is_active=False)

    with pytest.raises(ValueError):
        commit(prepared)
    fixture.realized.refresh_from_db()
    fixture.realized.request.refresh_from_db()
    assert fixture.realized.owner_principal_uuid == fixture.realized.request.owner_principal_uuid == fixture.owner.uuid
    assert fixture.realized.account_id == fixture.account.id
    assert fixture.realized.workspace_id is None
    assert not RangeAuthorityChange.objects.exists()
    assert AuditLog.objects.count() == before_audit


@pytest.mark.parametrize("operation", ["owner", "scope"])
def test_cms_move_rolls_back_every_projection_if_credential_revoked_after_admission(
    transferable_range, operation, monkeypatch
):
    from cms.services import policy_rebind_range_workspace, reassign_range_owner
    from management.models import ServiceCredentialAdmission
    from management.services import create_service_principal
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from workspaces.models import WorkspaceQuotaReservation
    from workspaces.services import add_account_member

    fixture = transferable_range
    module_name = f"cms.services._scoped_range_{operation}"
    module = import_module(module_name)
    prepare_name = f"prepare_range_{operation}_move"
    original = getattr(module, prepare_name)

    def prepare_then_revoke(*args, **kwargs):
        prepared = original(*args, **kwargs)
        ServiceCredentialAdmission.objects.filter(uuid=fixture.credential.credential_uuid).update(is_active=False)
        return prepared

    monkeypatch.setattr(module, prepare_name, prepare_then_revoke)
    with pytest.raises(CMSError):
        if operation == "owner":
            owner = create_service_principal("Synthetic revoked CMS move destination")
            add_account_member(fixture.account.uuid, owner)
            reassign_range_owner(fixture.instance.pk, owner, credential=fixture.credential)
        else:
            policy_rebind_range_workspace(
                fixture.credential,
                configured_authorization_provider(),
                request_id=fixture.request.request_id,
                target_workspace_uuid=fixture.destination.workspace.uuid,
                audit=RequestAudit(),
            )
    fixture.instance.refresh_from_db()
    fixture.request.refresh_from_db()
    fixture.realized.refresh_from_db()
    assert all(
        (row.owner_principal_uuid, row.account_id, row.workspace_id) == (fixture.owner.uuid, fixture.account.id, None)
        for row in (fixture.instance, fixture.request, fixture.realized)
    )
    assert not WorkspaceQuotaReservation.objects.filter(
        workspace_id=fixture.destination.workspace.id, correlation_key=str(fixture.request.request_id)
    ).exists()


def test_ownership_audit_failure_rolls_back_all_projections(transferable_range, monkeypatch):
    from cms.services import reassign_range_owner
    from management.services import create_service_principal
    from workspaces.services import add_account_member

    fixture = transferable_range
    new_owner = create_service_principal("Synthetic replacement owner")
    add_account_member(fixture.account.uuid, new_owner)

    def unavailable(*args, **kwargs):
        raise RuntimeError("Synthetic audit outage")

    monkeypatch.setattr("cms.services._scoped_range_owner.audit_log", unavailable)
    with pytest.raises(CMSError):
        reassign_range_owner(fixture.instance.pk, new_owner, credential=fixture.credential)
    fixture.instance.refresh_from_db()
    fixture.request.refresh_from_db()
    fixture.realized.refresh_from_db()
    fixture.realized.request.refresh_from_db()
    assert all(
        row.owner_principal_uuid == fixture.owner.uuid
        for row in (fixture.instance, fixture.request, fixture.realized, fixture.realized.request)
    )


def test_anonymous_native_owner_reassignment_cannot_mutate_principal_range(principal_range, django_user_model):
    from engine.services import reassign_range_owner_by_request

    user = django_user_model.objects.create_user(username="synthetic-unrelated-contact")
    with pytest.raises(PermissionError):
        reassign_range_owner_by_request(principal_range.request.request_id, user)
    principal_range.realized.refresh_from_db()
    assert principal_range.realized.user_id is None


def test_ambient_native_workspace_rebind_cannot_rehome_principal_range(transferable_range):
    from cms.services import policy_rebind_range_workspace
    from engine.services import rebind_range_workspace_by_request
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from workspaces.services import create_account_workspace

    fixture = transferable_range
    policy_rebind_range_workspace(
        fixture.credential,
        configured_authorization_provider(),
        request_id=fixture.request.request_id,
        target_workspace_uuid=fixture.destination.workspace.uuid,
        audit=RequestAudit(),
    )
    other = create_account_workspace(
        fixture.destination.account.uuid, fixture.destination.organization.uuid, "Synthetic second workspace"
    )

    with pytest.raises(PermissionError):
        rebind_range_workspace_by_request(
            fixture.request.request_id,
            expected_workspace_id=fixture.destination.workspace.id,
            new_workspace_id=other.id,
        )
    fixture.realized.refresh_from_db()
    assert fixture.realized.workspace_id == fixture.destination.workspace.id


def test_expiry_cleanup_retains_custody_after_authorized_scope_move(transferable_range, settings):
    from datetime import timedelta

    from django.utils import timezone

    from cms.services import policy_rebind_range_workspace
    from cms.services._range_destroy import destroy_expired_range
    from engine.launch_intents import authorize_provisioner_payload
    from engine.models import ProvisionerLaunchIntent
    from management.models import ServiceCredentialAdmission
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider

    settings.LOCAL_PROVISIONER = None
    settings.ENGINE_TASK_CLUSTER = "synthetic-namespace"
    settings.ENGINE_TASK_DEFINITION = "example.test/synthetic@sha256:" + "1" * 64
    fixture = transferable_range
    policy_rebind_range_workspace(
        fixture.credential,
        configured_authorization_provider(),
        request_id=fixture.request.request_id,
        target_workspace_uuid=fixture.destination.workspace.uuid,
        audit=RequestAudit(),
    )
    fixture.instance.refresh_from_db()
    fixture.instance.expires_at = timezone.now() - timedelta(seconds=1)
    fixture.instance.maximum_expires_at = fixture.instance.expires_at + timedelta(days=1)
    fixture.instance.extension_days = 1
    fixture.instance.save(update_fields=["expires_at", "maximum_expires_at", "extension_days"])
    ServiceCredentialAdmission.objects.filter(uuid=fixture.credential.credential_uuid).update(is_active=False)
    destroy_expired_range(fixture.instance)
    cleanup = ProvisionerLaunchIntent.objects.get()
    assert cleanup.authority_kind == "cleanup"
    assert cleanup.authority_account_uuid == fixture.destination.account.uuid
    authorize_provisioner_payload(cleanup.payload, expected_operation_id=cleanup.operation_id)


@pytest.mark.postgres
def test_transfer_cleanup_proof_cannot_be_retargeted(transferable_range):
    from django.db import IntegrityError, transaction

    from cms.services import policy_rebind_range_workspace
    from engine.models import RangeAuthorityChange
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider

    fixture = transferable_range
    policy_rebind_range_workspace(
        fixture.credential,
        configured_authorization_provider(),
        request_id=fixture.request.request_id,
        target_workspace_uuid=fixture.destination.workspace.uuid,
        audit=RequestAudit(),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        RangeAuthorityChange.objects.update(authority_owner_uuid=uuid4())


def test_expiry_cleanup_retains_custody_after_authorized_owner_change(transferable_range, settings):
    from datetime import timedelta

    from django.utils import timezone

    from cms.services import reassign_range_owner
    from cms.services._range_destroy import destroy_expired_range
    from engine.launch_intents import authorize_provisioner_payload
    from engine.models import ProvisionerLaunchIntent
    from management.models import ServiceCredentialAdmission
    from management.services import create_service_principal
    from workspaces.services import add_account_member

    settings.LOCAL_PROVISIONER = None
    settings.ENGINE_TASK_CLUSTER = "synthetic-namespace"
    settings.ENGINE_TASK_DEFINITION = "example.test/synthetic@sha256:" + "1" * 64
    fixture = transferable_range
    owner = create_service_principal("Synthetic replacement cleanup owner")
    add_account_member(fixture.account.uuid, owner)
    reassign_range_owner(fixture.instance.pk, owner, credential=fixture.credential)
    fixture.instance.refresh_from_db()
    fixture.instance.expires_at = timezone.now() - timedelta(seconds=1)
    fixture.instance.maximum_expires_at = fixture.instance.expires_at + timedelta(days=1)
    fixture.instance.extension_days = 1
    fixture.instance.save(update_fields=["expires_at", "maximum_expires_at", "extension_days"])
    ServiceCredentialAdmission.objects.filter(uuid=fixture.credential.credential_uuid).update(is_active=False)
    destroy_expired_range(fixture.instance)
    cleanup = ProvisionerLaunchIntent.objects.get()
    assert cleanup.authority_kind == "cleanup"
    assert cleanup.authority_owner_uuid == owner.uuid
    authorize_provisioner_payload(cleanup.payload, expected_operation_id=cleanup.operation_id)


@pytest.mark.django_db(transaction=True)
@pytest.mark.postgres
def test_principal_range_can_leave_an_archived_workspace_but_not_enter_one(transferable_range):
    from django.utils import timezone

    from cms.services import policy_rebind_range_workspace
    from shared.audit import RequestAudit
    from shared.authorization import configured_authorization_provider
    from workspaces.models import Workspace
    from workspaces.services import create_account_workspace

    fixture = transferable_range

    def move(workspace_uuid):
        return policy_rebind_range_workspace(
            fixture.credential,
            configured_authorization_provider(),
            request_id=fixture.request.request_id,
            target_workspace_uuid=workspace_uuid,
            audit=RequestAudit(),
        )

    archived = fixture.destination.workspace
    assert move(archived.uuid).changed
    Workspace.objects.filter(pk=archived.id).update(archived_at=timezone.now())
    live = create_account_workspace(
        fixture.destination.account.uuid, fixture.destination.organization.uuid, "Synthetic live workspace"
    )
    WorkspaceMembership.objects.create(workspace_id=live.id, principal_uuid=fixture.owner.uuid, role="")

    assert move(live.uuid).changed

    for row in (fixture.instance, fixture.request, fixture.realized):
        row.refresh_from_db()
        assert row.workspace_id == live.id
    with pytest.raises(CMSError):
        move(archived.uuid)
    fixture.instance.refresh_from_db()
    assert fixture.instance.workspace_id == live.id
