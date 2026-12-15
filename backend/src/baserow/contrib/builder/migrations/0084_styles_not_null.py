from django.db import migrations, models


def normalize_nulls(apps, schema_editor):
    """Normalize legacy NULLs without changing configured values, in short batches."""
    model = apps.get_model("builder", "CollectionField")
    manager = model._base_manager.db_manager(schema_editor.connection.alias)
    while ids := list(
        manager.filter(styles__isnull=True).order_by("pk").values_list("pk", flat=True)[:1000]
    ):
        manager.filter(pk__in=ids, styles__isnull=True).update(styles={})


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("builder", "0083_durationinputelement")]
    operations = [
        # Enforce new writes before backfilling, so a concurrent legacy import
        # cannot introduce NULL between the backfill and the NOT NULL alteration.
        migrations.RunSQL(
            [
                'ALTER TABLE "builder_collectionfield" DROP CONSTRAINT IF EXISTS "builder_styles_not_null"',
                'ALTER TABLE "builder_collectionfield" ADD CONSTRAINT "builder_styles_not_null" CHECK ("styles" IS NOT NULL) NOT VALID',
            ],
            'ALTER TABLE "builder_collectionfield" DROP CONSTRAINT IF EXISTS "builder_styles_not_null"',
        ),
        migrations.RunPython(normalize_nulls, migrations.RunPython.noop),
        migrations.RunSQL(
            'ALTER TABLE "builder_collectionfield" VALIDATE CONSTRAINT "builder_styles_not_null"',
            migrations.RunSQL.noop,
        ),
        migrations.AlterField(
            model_name="collectionfield",
            name="styles",
            field=models.JSONField(default=dict, help_text="The theme overrides for this field"),
        ),
        migrations.RunSQL(
            'ALTER TABLE "builder_collectionfield" DROP CONSTRAINT "builder_styles_not_null"',
            migrations.RunSQL.noop,
        ),
    ]
