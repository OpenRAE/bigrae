"""Range ancestry publication and retry behavior against the released policy server."""

from io import StringIO
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from openfga_sdk.client.models import ClientTuple, ClientWriteRequest

from shared.authorization import (
    AuthorizationProviderError,
    AuthorizationRequest,
    HierarchyRelationshipChange,
    PolicyEffect,
    PolicyRelationshipChange,
    RangeParentMove,
    RelationshipSubject,
    TargetRef,
    port,
)
from shared.identity_scope import PrincipalRef, ResourceScope
from tests.cms.services.test_principal_range_authority import principal_range as principal_range
from tests.cms.services.test_principal_range_scope import transferable_range as transferable_range
from tests.integration.authorization.test_openfga_released_server import _all_actions, _write_fixture_tuple
from tests.integration.authorization.test_openfga_released_server import provider as provider

pytestmark = [pytest.mark.openfga, pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_released_model_accepts_event_only_range_ancestry_and_denies_conflicting_parent(provider) -> None:
    account, organization, workspace, event, range_uuid, principal = (uuid4() for _ in range(6))
    for tuple_ in (
        ClientTuple("installation:root", "installation", f"account:{account}"),
        ClientTuple(f"account:{account}", "account", f"organization:{organization}"),
        ClientTuple(f"organization:{organization}", "organization", f"workspace:{workspace}"),
        ClientTuple(f"workspace:{workspace}", "workspace", f"event:{event}"),
        ClientTuple(f"event:{event}", "event", f"range:{range_uuid}"),
    ):
        _write_fixture_tuple(provider, tuple_)
    provider.write_relationships(
        PolicyRelationshipChange(
            RelationshipSubject("principal", principal),
            "range.read",
            TargetRef("range", range_uuid),
            PolicyEffect.GRANT,
        )
    )
    request = AuthorizationRequest(
        PrincipalRef(principal, "service"),
        "range.read",
        TargetRef("range", range_uuid),
        ResourceScope("account", account, organization, workspace),
        _all_actions(),
        parent=TargetRef("event", event),
    )
    assert provider.check(request).allowed
    assert provider.batch_check((request,))[0].allowed
    _write_fixture_tuple(provider, ClientTuple(f"workspace:{uuid4()}", "workspace", f"range:{range_uuid}"))
    assert not provider.check(request).allowed
    assert not provider.batch_check((request,))[0].allowed


@pytest.mark.parametrize("delivery", ["command", "retry_archived", "lost_ack", "never_published", "restored"])
def test_native_scope_move_recovers_with_the_released_openfga_server(
    provider, transferable_range, monkeypatch, delivery
) -> None:
    from cms.exceptions import CMSError, RangeScopeAdminError
    from cms.services import policy_rebind_range_workspace, require_range_action
    from engine.models import RangeParentPublication
    from workspaces.models import Workspace

    fixture = transferable_range
    destination = fixture.destination
    range_uuid = fixture.instance.uuid
    principal = fixture.credential.principal
    old_edge = HierarchyRelationshipChange(f"account:{fixture.account.uuid}", "account", f"range:{range_uuid}")
    for edge in (
        HierarchyRelationshipChange("installation:root", "installation", f"account:{fixture.account.uuid}"),
        HierarchyRelationshipChange("installation:root", "installation", f"account:{destination.account.uuid}"),
        HierarchyRelationshipChange(
            f"account:{destination.account.uuid}", "account", f"organization:{destination.organization.uuid}"
        ),
        HierarchyRelationshipChange(
            f"organization:{destination.organization.uuid}", "organization", f"workspace:{destination.workspace.uuid}"
        ),
    ):
        provider.write_relationships(edge)
    if delivery != "never_published":
        provider.write_relationships(old_edge)
    for action, target in (
        ("account.manage_range_scope", TargetRef("account", fixture.account.uuid)),
        ("workspace.manage_range_scope", TargetRef("workspace", destination.workspace.uuid)),
        ("range.read", TargetRef("range", range_uuid)),
    ):
        provider.write_relationships(
            PolicyRelationshipChange(
                RelationshipSubject("principal", principal.uuid), action, target, PolicyEffect.GRANT
            )
        )

    def read_at(scope):
        return provider.check(
            AuthorizationRequest(principal, "range.read", TargetRef("range", range_uuid), scope, _all_actions())
        )

    before = ResourceScope("account", fixture.account.uuid)
    after = ResourceScope(
        "account", destination.account.uuid, destination.organization.uuid, destination.workspace.uuid
    )
    assert read_at(before).allowed == (delivery != "never_published")
    assert not read_at(after).allowed
    monkeypatch.setattr(port, "_provider_factory", lambda: provider)
    if delivery != "never_published":
        assert require_range_action(fixture.credential, range_uuid, "range.read").uuid == range_uuid
    write = provider.write_range_parent_move

    def fail_write(move):
        assert not connection.in_atomic_block
        if delivery == "lost_ack":
            write(move)
        raise AuthorizationProviderError("synthetic delivery error")

    def transfer():
        return policy_rebind_range_workspace(
            fixture.credential,
            provider,
            request_id=fixture.request.request_id,
            target_workspace_uuid=destination.workspace.uuid,
        )

    with monkeypatch.context() as patch:
        patch.setattr(provider, "write_range_parent_move", fail_write)
        if delivery == "lost_ack":
            assert transfer().changed
        else:
            with pytest.raises(RangeScopeAdminError) as pending:
                transfer()
            assert pending.value.kind is RangeScopeAdminError.Kind.PUBLICATION_PENDING
            assert RangeParentPublication.objects.get().confirmed_at is None
            assert not read_at(after).allowed
            with pytest.raises(CMSError):
                require_range_action(fixture.credential, range_uuid, "range.read")
    fixture.instance.refresh_from_db()
    assert fixture.instance.workspace_id == destination.workspace.id
    if delivery == "retry_archived":
        workspace = Workspace.objects.filter(pk=destination.workspace.id)
        workspace.update(archived_at=timezone.now())
        assert not transfer().changed
        assert RangeParentPublication.objects.get().confirmed_at is not None
        workspace.update(archived_at=None)
    output = StringIO()
    call_command("reconcile_range_authorization", request_id=fixture.request.request_id, stdout=output)
    assert "confirmed" in output.getvalue()
    assert RangeParentPublication.objects.get().confirmed_at is not None
    if delivery == "never_published":
        provider.write_relationships(old_edge)
    assert read_at(after).allowed
    assert not read_at(before).allowed
    assert require_range_action(fixture.credential, range_uuid, "range.read").uuid == range_uuid
    assert not transfer().changed
    if delivery == "restored":
        publication = RangeParentPublication.objects.get()
        confirmed_at = publication.confirmed_at
        marker = provider._range_parent_marker(f"range:{range_uuid}", f"move-{publication.receipt_id}")
        provider._client.write(
            ClientWriteRequest(
                writes=[ClientTuple(old_edge.user, old_edge.relation, old_edge.object)],
                deletes=[
                    ClientTuple(f"workspace:{destination.workspace.uuid}", "workspace", old_edge.object),
                    ClientTuple(marker.user, marker.relation, marker.object),
                ],
            ),
            {"authorization_model_id": provider.model_id},
        )
        with pytest.raises(CMSError):
            require_range_action(fixture.credential, range_uuid, "range.read")
        call_command("reconcile_range_authorization", request_id=fixture.request.request_id, stdout=output)
        publication.refresh_from_db()
        assert publication.confirmed_at == confirmed_at
        assert not read_at(before).allowed
        assert require_range_action(fixture.credential, range_uuid, "range.read").uuid == range_uuid


def test_stale_range_parent_writes_cannot_reapply_after_ancestry_cycles(provider) -> None:
    obj = f"range:{uuid4()}"
    first, second = [HierarchyRelationshipChange(f"workspace:{uuid4()}", "workspace", obj) for _ in range(2)]
    # Seed without a creation marker to cover ranges published before this change.
    _write_fixture_tuple(provider, ClientTuple(first.user, first.relation, obj))
    move = RangeParentMove(uuid4(), first, second)
    provider.write_range_parent_move(move)
    provider.write_relationships(first)
    assert provider.range_parent_move_confirmed(move)
    move_back = RangeParentMove(uuid4(), second, first)
    provider.write_range_parent_move(move_back)
    with pytest.raises(AuthorizationProviderError):
        provider.write_range_parent_move(move)
    assert provider.range_parent_move_confirmed(move_back)
