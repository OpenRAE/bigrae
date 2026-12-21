"""Persisted runtime overrides and operation metadata for secret rotation (#3032).

Stores only logical target names, interval overrides, revisions, and bounded
status metadata. Never stores secret values, ARNs, or provider diagnostics.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q

from shared.contracts.secret_rotation import MAX_ROTATION_DAYS, SECRET_ROTATION_TARGETS


class SecretRotationPolicyState(models.Model):
    """Revisioned runtime rotation policy and last-rotation metadata per target."""

    TARGET_CHOICES = [(target, target) for target in SECRET_ROTATION_TARGETS]
    STATUS_CHOICES = [
        ("idle", "Idle"),
        ("pending", "Pending"),
        ("succeeded", "Succeeded"),
        ("failed", "Failed"),
    ]

    target = models.CharField(max_length=32, unique=True, choices=TARGET_CHOICES)
    has_override = models.BooleanField(default=False)
    # Meaningful when has_override=True; NULL represents explicit "never".
    interval_days = models.PositiveIntegerField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    pending_operation = models.CharField(max_length=32, blank=True, default="")
    pending_interval = models.CharField(max_length=16, blank=True, default="")
    pending_version_id = models.CharField(max_length=128, blank=True, default="")
    previous_version_id = models.CharField(max_length=128, blank=True, default="")
    last_rotated_at = models.DateTimeField(null=True, blank=True)
    last_rotation_status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="idle")
    last_rotation_error_code = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Database table and interval-bound constraint metadata."""

        app_label = "cms"
        db_table = "cms_secret_rotation_policy_state"
        constraints = [
            models.CheckConstraint(
                condition=Q(interval_days__isnull=True)
                | (Q(interval_days__gte=1) & Q(interval_days__lte=MAX_ROTATION_DAYS)),
                name="cms_secret_rot_interval_bounds",
            ),
        ]

    def __str__(self) -> str:
        return f"SecretRotationPolicyState({self.target}, rev={self.revision})"
