from django.db import migrations, models, transaction

BATCH_SIZE = 1_000


def normalize_nulls(apps, schema_editor):
    """Normalize legacy NULLs in bounded transactions; reruns skip completed rows."""
    model = apps.get_model("builder", "CollectionField")
    db_alias = schema_editor.connection.alias
    manager = model._base_manager.db_manager(db_alias)
    last_id = 0
    updated = 0
    while True:
        with transaction.atomic(using=db_alias):
            ids = list(
                manager.filter(pk__gt=last_id, styles__isnull=True)
                .order_by("pk")
                .values_list("pk", flat=True)[:BATCH_SIZE]
            )
            if not ids:
                break
            updated += manager.filter(pk__in=ids, styles__isnull=True).update(
                styles={}
            )
        last_id = ids[-1]
        print(f"\rNormalized {updated} builder styles values", end="", flush=True)
    print()


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("builder", "0084_google_gmail_send_email")]
    operations = [
        migrations.RunPython(normalize_nulls, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            # 3.0 API/import writers can still send explicit NULL during rollout.
            # TODO ZDM: reconcile NULLs again and enforce physical NOT NULL after
            # this release has retired those writers. New inputs normalize NULL.
            state_operations=[
                migrations.AlterField(
                    model_name="collectionfield",
                    name="styles",
                    field=models.JSONField(default=dict, help_text="The theme overrides for this field"),
                ),
            ],
        ),
    ]
