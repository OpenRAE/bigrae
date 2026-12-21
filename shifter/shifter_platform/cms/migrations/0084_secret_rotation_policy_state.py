"""Add persisted runtime state for portal secret rotation policy (#3032)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("cms", "0083_agent_installer_version")]

    operations = [
        migrations.CreateModel(
            name="SecretRotationPolicyState",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "target",
                    models.CharField(
                        choices=[
                            ("database", "database"),
                            ("cognito", "cognito"),
                            ("django", "django"),
                            ("dc-domain-password", "dc-domain-password"),
                        ],
                        max_length=32,
                        unique=True,
                    ),
                ),
                ("has_override", models.BooleanField(default=False)),
                ("interval_days", models.PositiveIntegerField(blank=True, null=True)),
                ("revision", models.PositiveIntegerField(default=0)),
                ("pending_operation", models.CharField(blank=True, default="", max_length=32)),
                ("pending_interval", models.CharField(blank=True, default="", max_length=16)),
                ("pending_version_id", models.CharField(blank=True, default="", max_length=128)),
                ("previous_version_id", models.CharField(blank=True, default="", max_length=128)),
                ("last_rotated_at", models.DateTimeField(blank=True, null=True)),
                (
                    "last_rotation_status",
                    models.CharField(
                        choices=[
                            ("idle", "Idle"),
                            ("pending", "Pending"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                        ],
                        default="idle",
                        max_length=16,
                    ),
                ),
                ("last_rotation_error_code", models.CharField(blank=True, default="", max_length=64)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "cms_secret_rotation_policy_state",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("interval_days__isnull", True))
                        | models.Q(("interval_days__gte", 1), ("interval_days__lte", 365)),
                        name="cms_secret_rot_interval_bounds",
                    ),
                ],
            },
        ),
    ]
