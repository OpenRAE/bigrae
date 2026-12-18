"""Durable per-owner usage intervals for realized resources (#325).

Each row records one meter for one resource over a half-open interval
``[started_at, ended_at)``. A null ``ended_at`` means the interval is open.
Attribution and scope are copied when the interval opens, so later owner or
scope changes cannot rewrite history. The resource identity is a UUID without a
foreign key, so deleting a range or device keeps its usage.
"""

from __future__ import annotations

from django.db import models


class UsageMeter(models.TextChoices):
    """Closed meter vocabulary. Each meter has one quantity unit."""

    COMPUTE = "compute", "Realized range instances"
    STORAGE = "storage", "Provisioned range disk GB"
    NGFW = "ngfw", "NGFW devices"


class UsageInterval(models.Model):
    """One meter's quantity for one resource over one attribution interval."""

    meter = models.CharField(max_length=16, choices=UsageMeter.choices)
    resource_uuid = models.UUIDField()
    # Null records an unknown quantity; reports keep it separate from zero.
    quantity = models.PositiveIntegerField(null=True, blank=True)
    owner_principal_uuid = models.UUIDField(null=True, blank=True)
    user_id = models.PositiveIntegerField(null=True, blank=True)
    scope_kind = models.CharField(max_length=16, blank=True, default="")
    account_id = models.PositiveBigIntegerField(null=True, blank=True)
    organization_id = models.PositiveBigIntegerField(null=True, blank=True)
    workspace_id = models.PositiveBigIntegerField(null=True, blank=True)
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Ledger invariants and report access paths."""

        db_table = "engine_usage_interval"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(meter__in=UsageMeter.values),
                name="engine_usage_interval_meter_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(ended_at__isnull=True) | models.Q(ended_at__gte=models.F("started_at")),
                name="engine_usage_interval_ordered",
            ),
            models.UniqueConstraint(
                fields=["meter", "resource_uuid"],
                condition=models.Q(ended_at__isnull=True),
                name="engine_usage_interval_one_open",
            ),
        ]
        indexes = [
            models.Index(fields=["started_at"], name="engine_usage_started_idx"),
            models.Index(fields=["ended_at"], name="engine_usage_ended_idx"),
            models.Index(fields=["resource_uuid", "meter"], name="engine_usage_resource_idx"),
        ]

    def __str__(self) -> str:
        return f"UsageInterval({self.meter}, {self.resource_uuid}, {self.started_at} - {self.ended_at})"
