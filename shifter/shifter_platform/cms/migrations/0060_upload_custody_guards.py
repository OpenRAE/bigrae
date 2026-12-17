"""Protect native upload proof and storage identity, including bulk writes."""

from django.db import migrations

from ._upload_custody_guards import install_guard, remove_guard


class Migration(migrations.Migration):
    dependencies = [("cms", "0059_upload_object_identity")]
    operations = [migrations.RunPython(install_guard, remove_guard)]
