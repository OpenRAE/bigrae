"""Retire the unwritten RAES participant-runtime record store (ADR-074, #3044)."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("shared", "0033_retire_model_access_scopes"),
    ]

    operations = [
        migrations.DeleteModel(name="RaesParticipantRuntimeRecord"),
    ]
