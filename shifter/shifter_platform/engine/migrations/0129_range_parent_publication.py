"""Resume parent publication for retained principal range moves."""

import django.db.models.deletion
from django.db import migrations, models


def _retained_source(apps, alias, request, first_move, history):
    """Resolve the pre-move parent from the retained request or authority receipt."""
    before = (
        history.filter(authority_binding_digest=first_move.previous_binding_digest)
        .exclude(authority_parent_type__in=["installation", "event"])
        .values_list("authority_parent_type", "authority_parent_uuid")
        .distinct()
        .order_by()
    )
    parents = list(before[:2])
    if len(parents) == 1:
        return parents[0]
    if request.scope_kind == "account":
        for kind in ("workspace", "organization", "account"):
            native_id = getattr(request, f"{kind}_id")
            if native_id is not None:
                model = apps.get_model("workspaces", kind.title())
                subject = model.objects.using(alias).filter(pk=native_id).values_list("uuid", flat=True).first()
                if subject is not None:
                    return kind, subject
    return None


def backfill_range_parent_moves(apps, schema_editor):
    """Use retained ancestry to repair SQL and stage the last old scope move."""
    alias = schema_editor.connection.alias
    receipt = apps.get_model("engine", "RangeAuthorityChange")
    publication = apps.get_model("engine", "RangeParentPublication")
    workspace = apps.get_model("workspaces", "Workspace")
    moves = receipt.objects.using(alias).filter(operation="scope", authority_action="workspace.manage_range_scope")
    ranges = apps.get_model("engine", "Range").objects.using(alias).filter(pk__in=moves.values("range_id"))
    for row in ranges.select_related("request").iterator(chunk_size=200):
        request = row.request
        if request is None or row.workspace_id is None or request.owner_principal_uuid != row.owner_principal_uuid:
            continue
        history = receipt.objects.using(alias).filter(
            range_id=row.pk,
            request_uuid=request.request_id,
            resource_generation=row.resource_generation,
            authority_resource_uuid=row.cms_range_uuid,
        )
        range_moves = moves.filter(pk__in=history.values("pk")).order_by("accepted_at", "pk")
        first_move, last_move = range_moves.first(), range_moves.last()
        if first_move is None or publication.objects.using(alias).filter(receipt__range_id=row.pk).exists():
            continue
        destination = workspace.objects.using(alias).filter(pk=row.workspace_id).values_list("uuid", flat=True).first()
        if destination is None or last_move.authority_parent_uuid != destination:
            continue
        source = _retained_source(apps, alias, request, first_move, history)
        if source is None or source[1] is None:
            continue
        if source != ("workspace", destination):
            publication.objects.using(alias).create(
                receipt=last_move, previous_parent_type=source[0], previous_parent_uuid=source[1]
            )
        fields = ("scope_kind", "account_id", "organization_id", "workspace_id")
        for field in fields:
            setattr(request, field, getattr(row, field))
        request.save(update_fields=fields)


class Migration(migrations.Migration):
    dependencies = [
        ("engine", "0128_worker_host_identities"),
        ("workspaces", "0026_retire_model_access_actions"),
    ]

    operations = [
        migrations.CreateModel(
            name="RangeParentPublication",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "receipt",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="engine.rangeauthoritychange",
                    ),
                ),
                ("previous_parent_type", models.CharField(max_length=16)),
                ("previous_parent_uuid", models.UUIDField()),
                ("confirmed_at", models.DateTimeField(null=True)),
            ],
        ),
        migrations.RunPython(backfill_range_parent_moves, migrations.RunPython.noop),
    ]
