"""Usage interval capture at the authoritative operation-result applier (#325).

The applier owns RAES range and NGFW lifecycle transitions. Each applied
transition opens or closes usage intervals in the same transaction, at the
inbox row's stable observation time. These tests drive real inbox rows through
``apply_pending_operation_results``.
"""

from __future__ import annotations

import importlib
from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from engine.models import (
    App,
    Instance,
    OperationResultInbox,
    RaesArtifactSatisfactionBinding,
    Range,
    Request,
    UsageInterval,
)
from engine.services import apply_pending_operation_results
from engine.services._usage.capture import record_ngfw_usage, record_range_usage, split_range_usage
from shared.enums import ResourceStatus
from shared.operation_envelope import build_operation_envelope, canonical_payload_digest
from shared.operation_results import ResultStep, build_result_identity, result_kind_for
from shared.raes.status import RAES_STATE_SUCCEEDED

pytestmark = pytest.mark.django_db

_WORKSPACE_ID = 1


def _binding(range_obj: Range, address: str, disk_size_gb: int | None) -> None:
    RaesArtifactSatisfactionBinding.objects.create(
        range=range_obj,
        target_address=address,
        requirement_id="req",
        artifact_id="artifact",
        artifact_version="1",
        digest="sha256:" + "0" * 64,
        media_type="application/x-image",
        mechanism="exact-artifact",
        acquisition="registry",
        timing="launch",
        image_ref="image",
        disk_size_gb=disk_size_gb,
        binding_version=1,
    )


class _Range:
    """A realized RAES range that owns one live operation generation."""

    def __init__(
        self, *, status: str, disks: tuple[int | None, ...] = (20, 30), members: tuple[int, ...] | None = None
    ):
        """``disks[i]`` sizes node ``node-i``; ``members[i]`` realized instances of it (default one each)."""
        self.request_id = uuid4()
        self.user = get_user_model().objects.create_user(username=f"{self.request_id}@example.com")
        # Legacy workspace scope: a principal owner requires account ancestry.
        self.principal_uuid = None
        self.request = Request.objects.create(request_id=self.request_id, request_type="range", user=self.user)
        counts = members if members is not None else (1,) * len(disks)
        self.range = Range.objects.create(
            workspace_id=_WORKSPACE_ID,
            request=self.request,
            user=self.user,
            status=status,
            # Realized member keys are ``<node address>#<index>`` (RAES planners).
            provisioned_instances=[
                {"uuid": f"node-{node}#{index}"} for node, count in enumerate(counts) for index in range(count)
            ],
        )
        for index, size in enumerate(disks):
            _binding(self.range, f"node-{index}", size)

    def seed(self, operation: str, step: ResultStep, payload: dict, *, resource: str = "raes-range"):
        operation_id = uuid4()
        Range.objects.filter(pk=self.range.pk).update(provisioner_operation_id=operation_id)
        envelope = build_operation_envelope(
            operation_id=operation_id,
            request_id=self.request_id,
            resource=resource,
            operation=operation,
            payload=payload,
        )
        digest = canonical_payload_digest(envelope["payload"])
        return OperationResultInbox.objects.create(
            operation_id=operation_id,
            request_id=self.request_id,
            resource=resource,
            operation=operation,
            contract_version="1",
            result_kind=result_kind_for(resource, operation, step=step),
            result_step=step,
            result_identity=build_result_identity(operation_id=operation_id, step=step, digest=digest),
            payload_digest=digest,
            envelope=envelope,
        )

    def resume(self, **kwargs):
        return self.seed("resume", ResultStep.RANGE_TERMINAL_READY, {"status": ResourceStatus.READY.value}, **kwargs)

    def pause(self, **kwargs):
        return self.seed("pause", ResultStep.RANGE_TERMINAL_PAUSED, {"status": ResourceStatus.PAUSED.value}, **kwargs)

    def destroyed(self, outcome: str | None = "VERIFIED_ABSENT"):
        """Seed a terminal destroy; ``outcome`` None omits the cleanup inventory."""
        payload: dict = {"raes_status": RAES_STATE_SUCCEEDED}
        if outcome is not None:
            payload["cleanup_inventory"] = {
                "outcome": outcome,
                "residual_categories": [] if outcome == "VERIFIED_ABSENT" else [{"category": "disks", "count": 1}],
                "scope": {"project": "proj-x", "categories": ["instances"]},
            }
        return self.seed("destroy", ResultStep.RAES_TERMINAL_DESTROYED, payload)

    def intervals(self, meter: str):
        return list(UsageInterval.objects.filter(resource_uuid=self.range.uuid, meter=meter).order_by("started_at"))


def _apply(row: OperationResultInbox) -> OperationResultInbox:
    apply_pending_operation_results()
    row.refresh_from_db()
    return row


class TestRangeCapture:
    def test_ready_opens_compute_and_storage_at_the_observation_time(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        row = _apply(fx.resume())

        [compute] = fx.intervals("compute")
        [storage] = fx.intervals("storage")
        assert compute.quantity == 2
        assert storage.quantity == 50
        assert compute.started_at == storage.started_at == row.created_at
        assert compute.ended_at is None and storage.ended_at is None
        assert compute.owner_principal_uuid == fx.principal_uuid
        assert compute.user_id == fx.user.id
        assert compute.workspace_id == _WORKSPACE_ID

    def test_pause_closes_compute_and_keeps_storage_open(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume())
        Range.objects.filter(pk=fx.range.pk).update(status=ResourceStatus.PAUSING.value)
        paused = _apply(fx.pause())

        [compute] = fx.intervals("compute")
        [storage] = fx.intervals("storage")
        assert compute.ended_at == paused.created_at
        assert storage.ended_at is None

    def test_each_resume_opens_a_new_compute_interval(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume())
        Range.objects.filter(pk=fx.range.pk).update(status=ResourceStatus.PAUSING.value)
        _apply(fx.pause())
        Range.objects.filter(pk=fx.range.pk).update(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume())

        assert [interval.ended_at is None for interval in fx.intervals("compute")] == [False, True]
        assert len(fx.intervals("storage")) == 1

    def test_destroyed_closes_every_open_interval(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume())
        Range.objects.filter(pk=fx.range.pk).update(status=ResourceStatus.DESTROYING.value)
        destroyed = _apply(fx.destroyed())

        assert fx.intervals("compute")[0].ended_at == destroyed.created_at
        assert fx.intervals("storage")[0].ended_at == destroyed.created_at

    @pytest.mark.parametrize("outcome", ["INCOMPLETE", "RESIDUALS_FOUND", None])
    def test_unverified_cleanup_keeps_storage_open_with_unknown_quantity(self, outcome):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume())
        Range.objects.filter(pk=fx.range.pk).update(status=ResourceStatus.DESTROYING.value)
        destroyed = _apply(fx.destroyed(outcome))

        known, residual = fx.intervals("storage")
        assert (known.quantity, known.ended_at) == (50, destroyed.created_at)
        assert (residual.quantity, residual.started_at, residual.ended_at) == (None, destroyed.created_at, None)
        assert fx.intervals("compute")[0].ended_at == destroyed.created_at

    def test_a_later_verified_cleanup_closes_residual_storage(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume())
        Range.objects.filter(pk=fx.range.pk).update(status=ResourceStatus.DESTROYING.value)
        _apply(fx.destroyed("INCOMPLETE"))
        Range.objects.filter(pk=fx.range.pk).update(status=ResourceStatus.DESTROYING.value)
        verified = _apply(fx.destroyed("VERIFIED_ABSENT"))

        assert [interval.ended_at for interval in fx.intervals("storage")][-1] == verified.created_at
        assert not UsageInterval.objects.filter(resource_uuid=fx.range.uuid, ended_at__isnull=True).exists()

    def test_storage_counts_the_disk_of_every_member_of_a_node(self):
        fx = _Range(status=ResourceStatus.RESUMING.value, disks=(20, 30), members=(3, 1))
        _apply(fx.resume())

        assert fx.intervals("storage")[0].quantity == 3 * 20 + 30
        assert fx.intervals("compute")[0].quantity == 4

    def test_a_member_without_a_sized_node_records_unknown_storage(self):
        fx = _Range(status=ResourceStatus.RESUMING.value, disks=(20,), members=(1, 1))
        _apply(fx.resume())

        assert fx.intervals("storage")[0].quantity is None

    def test_an_unknown_disk_size_records_unknown_storage_not_zero(self):
        fx = _Range(status=ResourceStatus.RESUMING.value, disks=(20, None))
        _apply(fx.resume())

        assert fx.intervals("storage")[0].quantity is None

    def test_a_range_without_realized_instances_records_unknown_compute(self):
        fx = _Range(status=ResourceStatus.RESUMING.value, disks=())
        _apply(fx.resume())

        assert fx.intervals("compute")[0].quantity is None
        assert fx.intervals("storage")[0].quantity is None

    def test_a_stale_result_records_no_usage(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        row = fx.resume()
        Range.objects.filter(pk=fx.range.pk).update(provisioner_operation_id=uuid4())
        _apply(row)

        assert not UsageInterval.objects.exists()

    def test_legacy_range_results_are_not_metered(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume(resource="range"))

        fx.range.refresh_from_db()
        assert fx.range.status == ResourceStatus.READY.value
        assert not UsageInterval.objects.exists()

    def test_usage_survives_range_deletion(self):
        fx = _Range(status=ResourceStatus.RESUMING.value)
        _apply(fx.resume())
        fx.range.delete()

        assert UsageInterval.objects.count() == 2


class TestNgfwCapture:
    def _ngfw(self, user, status=ResourceStatus.RESUMING.value) -> tuple[Instance, Request]:
        request = Request.objects.create(request_id=uuid4(), request_type="ngfw", user=user, workspace_id=7)
        ngfw = Instance.objects.create(request=request, role=Instance.Role.NGFW, status=status)
        App.objects.create(request=request, instance=ngfw, app_type=App.AppType.NGFW, status=status)
        return ngfw, request

    def _seed(self, ngfw: Instance, request: Request, operation: str, step: ResultStep, status: str):
        operation_id = uuid4()
        Instance.objects.filter(pk=ngfw.pk).update(provisioner_operation_id=operation_id)
        payload = {"ngfw_instance_uuid": str(ngfw.uuid), "status": status}
        envelope = build_operation_envelope(
            operation_id=operation_id,
            request_id=request.request_id,
            resource="ngfw",
            operation=operation,
            payload=payload,
        )
        digest = canonical_payload_digest(envelope["payload"])
        return OperationResultInbox.objects.create(
            operation_id=operation_id,
            request_id=request.request_id,
            resource="ngfw",
            operation=operation,
            contract_version="1",
            result_kind=result_kind_for("ngfw", operation, step=step),
            result_step=step,
            result_identity=build_result_identity(operation_id=operation_id, step=step, digest=digest),
            payload_digest=digest,
            envelope=envelope,
        )

    def test_start_and_stop_bound_one_ngfw_interval(self):
        user = get_user_model().objects.create_user(username="ngfw@example.com")
        ngfw, request = self._ngfw(user)
        started = _apply(self._seed(ngfw, request, "start", ResultStep.NGFW_TERMINAL_READY, ResourceStatus.READY.value))
        stopped = _apply(
            self._seed(ngfw, request, "stop", ResultStep.NGFW_TERMINAL_PAUSED, ResourceStatus.PAUSED.value)
        )

        [interval] = UsageInterval.objects.filter(meter="ngfw", resource_uuid=ngfw.uuid)
        assert (interval.started_at, interval.ended_at) == (started.created_at, stopped.created_at)
        assert interval.quantity == 1
        assert interval.user_id == user.id
        assert interval.workspace_id == 7

    def test_a_range_cascade_meters_the_shared_ngfw_once(self):
        user = get_user_model().objects.create_user(username="shared@example.com")
        ngfw, _ = self._ngfw(user, status=ResourceStatus.READY.value)
        fx = _Range(status=ResourceStatus.PAUSED.value)
        Range.objects.filter(pk=fx.range.pk).update(ngfw_instance=ngfw, status=ResourceStatus.RESUMING.value)
        Instance.objects.filter(pk=ngfw.pk).update(status=ResourceStatus.RESUMING.value)
        _apply(
            fx.seed(
                "resume",
                ResultStep.RANGE_NGFW_CASCADE_READY,
                {"ngfw_instance_uuid": str(ngfw.uuid), "status": ResourceStatus.READY.value},
            )
        )
        ngfw.refresh_from_db()
        record = UsageInterval.objects.filter(meter="ngfw", resource_uuid=ngfw.uuid)
        assert ngfw.status == ResourceStatus.READY.value
        assert record.count() == 1

    def test_a_non_cascade_range_result_does_not_meter_the_attached_ngfw(self):
        # Only the cascade step locks the attached NGFW, so only it may change the device's interval.
        user = get_user_model().objects.create_user(username="attached@example.com")
        ngfw, _ = self._ngfw(user, status=ResourceStatus.READY.value)
        fx = _Range(status=ResourceStatus.RESUMING.value)
        Range.objects.filter(pk=fx.range.pk).update(ngfw_instance=ngfw)
        _apply(fx.resume())

        assert len(fx.intervals("compute")) == 1
        assert not UsageInterval.objects.filter(meter="ngfw", resource_uuid=ngfw.uuid).exists()

    def test_a_device_without_a_request_is_metered_unattributed(self):
        ngfw = Instance.objects.create(role=Instance.Role.NGFW, status=ResourceStatus.READY.value)
        record_ngfw_usage(ngfw, timezone.now())

        [interval] = UsageInterval.objects.filter(meter="ngfw", resource_uuid=ngfw.uuid)
        assert (interval.user_id, interval.owner_principal_uuid, interval.scope_kind) == (None, None, "")


class TestAttributionSplit:
    def test_an_owner_change_splits_open_intervals_and_keeps_history(self):
        fx = _Range(status=ResourceStatus.READY.value)
        opened = timezone.now() - timedelta(hours=2)
        record_range_usage(fx.range, opened, cleanup_verified_absent=False)
        new_owner = uuid4()
        fx.range.owner_principal_uuid = new_owner
        moved = opened + timedelta(hours=1)

        split_range_usage(fx.range, moved)

        compute = fx.intervals("compute")
        assert [(item.owner_principal_uuid, item.started_at, item.ended_at) for item in compute] == [
            (fx.principal_uuid, opened, moved),
            (new_owner, moved, None),
        ]
        assert [item.quantity for item in compute] == [2, 2]
        assert len(fx.intervals("storage")) == 2

    def test_a_split_without_open_intervals_records_nothing(self):
        fx = _Range(status=ResourceStatus.PAUSED.value)
        split_range_usage(fx.range, timezone.now())

        assert not UsageInterval.objects.exists()


class TestLedgerConstraints:
    def test_only_one_interval_per_meter_and_resource_may_be_open(self):
        resource = uuid4()
        UsageInterval.objects.create(meter="compute", resource_uuid=resource, quantity=1, started_at=timezone.now())
        with pytest.raises(IntegrityError), transaction.atomic():
            UsageInterval.objects.create(meter="compute", resource_uuid=resource, quantity=1, started_at=timezone.now())

    def test_an_interval_cannot_end_before_it_starts(self):
        now = timezone.now()
        with pytest.raises(IntegrityError), transaction.atomic():
            UsageInterval.objects.create(
                meter="compute", resource_uuid=uuid4(), quantity=1, started_at=now, ended_at=now - timedelta(1)
            )

    def test_an_unknown_meter_is_refused(self):
        with pytest.raises(IntegrityError), transaction.atomic():
            UsageInterval.objects.create(meter="gpu", resource_uuid=uuid4(), quantity=1, started_at=timezone.now())


def _open_live_usage() -> None:
    """Run migration 0131's cutover seed against the current schema."""
    from django.apps import apps

    module = importlib.import_module("engine.migrations.0131_usage_interval")
    module.open_live_usage(apps, None)


class TestCutoverSeed:
    def _raes(self, status: str, *, ready: bool = True) -> _Range:
        fx = _Range(status=status)
        Range.objects.filter(pk=fx.range.pk).update(
            range_config={"kind": "raes_provisioning_plan"}, ready_at=timezone.now() if ready else None
        )
        return fx

    def test_a_ready_range_opens_compute_and_storage_at_the_cutover(self):
        fx = self._raes(ResourceStatus.READY.value)
        _open_live_usage()

        [compute] = fx.intervals("compute")
        [storage] = fx.intervals("storage")
        assert (compute.quantity, storage.quantity) == (2, 50)
        assert compute.started_at == storage.started_at
        assert compute.ended_at is None and storage.ended_at is None
        assert storage.user_id == fx.user.id

    def test_a_paused_range_keeps_storage_only(self):
        fx = self._raes(ResourceStatus.PAUSED.value)
        _open_live_usage()

        assert fx.intervals("compute") == []
        assert len(fx.intervals("storage")) == 1

    @pytest.mark.parametrize(
        ("status", "ready", "raes"),
        [
            (ResourceStatus.DESTROYED.value, True, True),
            (ResourceStatus.PROVISIONING.value, False, True),
            (ResourceStatus.READY.value, True, False),
        ],
    )
    def test_destroyed_never_ready_and_legacy_ranges_are_not_seeded(self, status, ready, raes):
        fx = self._raes(status, ready=ready) if raes else _Range(status=status)
        _open_live_usage()

        assert not UsageInterval.objects.filter(resource_uuid=fx.range.uuid).exists()

    def test_a_ready_ngfw_opens_its_device_interval(self):
        user = get_user_model().objects.create_user(username="seed-ngfw@example.com")
        request = Request.objects.create(request_id=uuid4(), request_type="ngfw", user=user, workspace_id=7)
        ngfw = Instance.objects.create(request=request, role=Instance.Role.NGFW, status=ResourceStatus.READY.value)
        orphan = Instance.objects.create(role=Instance.Role.NGFW, status=ResourceStatus.READY.value)
        Instance.objects.create(role=Instance.Role.NGFW, status=ResourceStatus.PAUSED.value)
        _open_live_usage()

        [device] = UsageInterval.objects.filter(meter="ngfw", resource_uuid=ngfw.uuid)
        [unattributed] = UsageInterval.objects.filter(meter="ngfw", resource_uuid=orphan.uuid)
        assert (device.quantity, device.user_id, device.workspace_id) == (1, user.id, 7)
        assert (unattributed.user_id, unattributed.owner_principal_uuid) == (None, None)
        assert UsageInterval.objects.filter(meter="ngfw").count() == 2
