"""Retain immutable installer versions; unverified historical rows stay closed."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("cms", "0082_experiment_snapshot")]
    operations = [
        migrations.AddField(
            model_name="agentconfig",
            name="object_version",
            field=models.CharField(blank=True, default="", editable=False, max_length=1024),
        ),
    ]
