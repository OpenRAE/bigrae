"""Rotation custody of one range's per-range access credentials (``range-credentials``)."""

from uuid import uuid4

from django.db import models


class RangeCredentialRotation(models.Model):
    """Native custody of the credential rotations of one ready range.

    Each rotation is a ``range-credentials rotate`` operation. Its launch intent
    records a maintenance authority derived from the range's current admission,
    so an ownership change applies to the next rotation. The row never changes
    the range's lifecycle state.
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    generation = models.UUIDField(default=uuid4, editable=False)
    range = models.OneToOneField("Range", on_delete=models.PROTECT, related_name="credential_rotation")
    #: The latest operation ended without a receipt; the credentials stay as they were.
    operation_failed = models.BooleanField(default=False)
    #: When the latest rotation completed.
    rotated_at = models.DateTimeField(null=True, blank=True)
    provisioner_operation_id = models.UUIDField(null=True, blank=True, unique=True)
    provisioner_operation = models.CharField(max_length=16, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Keep the operation vocabulary closed."""

        constraints = [
            models.CheckConstraint(
                condition=models.Q(provisioner_operation__in=("", "rotate")),
                name="range_credential_rotation_operation_closed",
            ),
        ]

    def __str__(self) -> str:
        return f"RangeCredentialRotation({self.pk})"
