"""Drop legacy CTF notification fence triggers, function, and retired tables (#3059).

This migration is intentionally irreversible: dropping ``ctf_notification``,
``ctf_communication_cutover``, and ``ctf_legacy_communication`` removes retired
legacy state and cannot restore deleted rows.
"""

from __future__ import annotations

from django.db import migrations


def drop_legacy_notification_fence(apps, schema_editor) -> None:
    """Remove PostgreSQL triggers and fence function before dropping referenced tables."""
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
        DROP TRIGGER IF EXISTS ctf_notification_writer_fence ON ctf_notification;
        DROP TRIGGER IF EXISTS ctf_notification_task_fence ON ctf_scheduled_task;
        DROP FUNCTION IF EXISTS ctf_reject_retired_notification_write();
        """
    )


class Migration(migrations.Migration):
    dependencies = [
        ("ctf", "0094_ctfevent_submission_history_visible"),
    ]

    operations = [
        migrations.RunPython(drop_legacy_notification_fence, migrations.RunPython.noop),
        migrations.DeleteModel(name="LegacyCommunication"),
        migrations.DeleteModel(name="CommunicationCutover"),
        migrations.DeleteModel(name="CTFNotification"),
    ]
