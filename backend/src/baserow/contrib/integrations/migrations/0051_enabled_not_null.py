from django.db import migrations, models


def normalize_nulls(apps, schema_editor):
    """Normalize legacy NULLs without changing configured values, in short batches."""
    model = apps.get_model("integrations", "LocalBaserowTableServiceFieldMapping")
    manager = model._base_manager.db_manager(schema_editor.connection.alias)
    while ids := list(
        manager.filter(enabled__isnull=True).order_by("pk").values_list("pk", flat=True)[:1000]
    ):
        manager.filter(pk__in=ids, enabled__isnull=True).update(enabled=False)


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("integrations", "0050_googlegmailsendemailservice_googleintegration")]
    operations = [
        # Enforce new writes before backfilling, so a concurrent legacy import
        # cannot introduce NULL between the backfill and the NOT NULL alteration.
        migrations.RunSQL(
            [
                'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" DROP CONSTRAINT IF EXISTS "integrations_enabled_not_null"',
                'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" ADD CONSTRAINT "integrations_enabled_not_null" CHECK ("enabled" IS NOT NULL) NOT VALID',
            ],
            'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" DROP CONSTRAINT IF EXISTS "integrations_enabled_not_null"',
        ),
        migrations.RunPython(normalize_nulls, migrations.RunPython.noop),
        migrations.RunSQL(
            'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" VALIDATE CONSTRAINT "integrations_enabled_not_null"',
            migrations.RunSQL.noop,
        ),
        migrations.AlterField(
            model_name="localbaserowtableservicefieldmapping",
            name="enabled",
            field=models.BooleanField(default=True, help_text="Indicates if the field mapping is enabled. If it is disabled, we will not use the `value` when creating and updating rows."),
        ),
        migrations.RunSQL(
            'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" DROP CONSTRAINT "integrations_enabled_not_null"',
            migrations.RunSQL.noop,
        ),
    ]
