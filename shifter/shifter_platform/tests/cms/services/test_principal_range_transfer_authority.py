"""Range transfers retain principal authority and roll back revoked admissions."""

from importlib import import_module

import pytest

from cms.exceptions import CMSError
from tests.cms.services.test_principal_range_authority import principal_range as principal_range
from tests.cms.services.test_principal_range_scope import transferable_range as transferable_range

pytestmark = [pytest.mark.django_db]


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


@pytest.mark.parametrize("operation", ["owner", "scope"])
def test_committed_move_splits_open_usage_and_keeps_earlier_attribution(transferable_range, operation):
    from datetime import timedelta

    from django.utils import timezone

    from engine.models import UsageInterval
    from engine.services import (
        commit_range_owner_move,
        commit_range_scope_move,
        prepare_range_owner_move,
        prepare_range_scope_move,
    )
    from engine.services._usage.capture import record_range_usage
    from management.services import create_service_principal
    from workspaces.services import add_account_member, hierarchy_target_scope

    fixture = transferable_range
    opened = timezone.now() - timedelta(hours=1)
    record_range_usage(fixture.realized, opened, cleanup_verified_absent=False)
    if operation == "owner":
        owner = create_service_principal("Synthetic usage move destination")
        add_account_member(fixture.account.uuid, owner)
        assert commit_range_owner_move(prepare_range_owner_move(fixture.credential, fixture.request.request_id, owner))
    else:
        target = hierarchy_target_scope("workspace", fixture.destination.workspace.uuid)
        assert commit_range_scope_move(prepare_range_scope_move(fixture.credential, fixture.request.request_id, target))

    fixture.realized.refresh_from_db()
    compute = list(
        UsageInterval.objects.filter(resource_uuid=fixture.realized.uuid, meter="compute").order_by("started_at")
    )
    assert [item.ended_at is None for item in compute] == [False, True]
    assert compute[0].started_at == opened
    assert compute[0].ended_at == compute[1].started_at
    assert (compute[0].owner_principal_uuid, compute[0].workspace_id) == (fixture.owner.uuid, None)
    assert compute[1].owner_principal_uuid == fixture.realized.owner_principal_uuid
    assert compute[1].workspace_id == fixture.realized.workspace_id
