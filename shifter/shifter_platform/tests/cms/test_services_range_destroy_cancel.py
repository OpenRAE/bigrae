"""Cleanup of ranges launched by the operational validation commands."""

import pytest

from cms import services
from cms.exceptions import CMSError
from cms.models import RangeInstance
from engine.models import ProvisionerLaunchIntent
from engine.models import Range as EngineRange
from shared.audit import AuditAction, AuditEntityType
from shared.enums import RangeSource, ResourceStatus
from shared.models import AuditLog
from workspaces.models import WorkspaceMembership

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("initial_status", [ResourceStatus.PROVISIONING, ResourceStatus.FAILED])
def test_validation_cleanup_can_retry_after_a_failed_launch(provision_range, django_user_model, initial_status):
    user = django_user_model.objects.create_user(username="validation-owner")
    instance = provision_range(user)
    instance.range_source = RangeSource.MISSION_CONTROL.value
    instance.status = initial_status.value
    instance.save(update_fields=["range_source", "status"])
    EngineRange.objects.filter(request__request_id=instance.request.request_id).update(status=initial_status.value)

    services.destroy_validation_range(user, instance.request.request_id)

    updated = RangeInstance.all_objects.get(pk=instance.pk)
    assert updated.status == ResourceStatus.DESTROYING.value
    assert updated.deleted_at is not None
    assert ProvisionerLaunchIntent.objects.get().payload["operation"] == "destroy"
    assert AuditLog.objects.filter(entity_type=AuditEntityType.RANGE, action=AuditAction.DEPROVISION).exists()


@pytest.mark.parametrize("denial", ["other-owner", "membership-removed", "destroyed", "ctf"])
def test_validation_cleanup_preserves_custody_and_history(provision_range, django_user_model, denial):
    user = django_user_model.objects.create_user(username="validation-owner")
    instance = provision_range(user)
    instance.range_source = (RangeSource.CTF if denial == "ctf" else RangeSource.MISSION_CONTROL).value
    instance.status = (ResourceStatus.DESTROYED if denial == "destroyed" else ResourceStatus.FAILED).value
    instance.save(update_fields=["range_source", "status"])
    actor = user
    if denial == "other-owner":
        actor = django_user_model.objects.create_user(username="validation-other")
    elif denial == "membership-removed":
        WorkspaceMembership.objects.filter(user=user).delete()

    with pytest.raises(CMSError, match="Range not found"):
        services.destroy_validation_range(actor, instance.request.request_id)

    assert RangeInstance.all_objects.get(pk=instance.pk).status == instance.status


def test_missing_launcher_keeps_validation_range_visible_and_retryable(provision_range, django_user_model, settings):
    user = django_user_model.objects.create_user(username="validation-owner")
    instance = provision_range(user)
    runtime = EngineRange.objects.get(request__request_id=instance.request.request_id)
    settings.ENGINE_TASK_CLUSTER = ""
    settings.ENGINE_ECS_CLUSTER_ARN = ""
    with pytest.raises(CMSError, match="Range cannot be destroyed"):
        services.destroy_validation_range(user, instance.request.request_id)

    updated = RangeInstance.objects.get(pk=instance.pk)
    runtime.refresh_from_db()
    assert updated.status == instance.status
    assert runtime.status == EngineRange.Status.PROVISIONING
    assert not ProvisionerLaunchIntent.objects.exists()
